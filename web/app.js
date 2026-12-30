import {
  BLACK, WHITE, PASS, STOP, ACTIONS, moveId, groupAt,
  illegalReason, newMatch, advance, restoreMatch, serializeMatch, resign, matchResult, shouldResign
} from '../engine/index.js'
import { Board, drawAdvice, stoneClass, sideName, pathName, pointName, stone } from './board.js'
import { initAnalysis } from './analysis.js'
import { backdrop } from './art.js'
import { initControls, dialog, toast, hideToast, icon, clickSound } from './controls.js'

import {
  levelNames, modes, local, hosted, activeModel, currentOpponent,
  makeSession, fromSave, changed, rebind, beforeHumanMove, getCatalog, requestTurn
} from './ai.js'
import { setup, showInfo, PLAY_LIMIT, scoringNames, autoHelp } from './setup.js'

const $ = id => document.getElementById(id)
const saveKey = 'chiqi.match.v1'
const soundKey = 'chiqi.sound.v1'
const coordsKey = 'chiqi.coords.v1'
const labels = {place:'落子',step:'移动',jump:'跳跃',pass:'停着'}
const moveLabel = item => item.type === 'jump' && item.path.length > 2 ? '连跳' : labels[item.type]
const errors = {
  OCCUPIED:'这里已有棋子', NO_BRIDGE:'跳跃需要越过一枚相邻棋子', REVISIT:'连跳不能返回已经到过的棋位',
  CHAIN_ONLY:'请继续跳同一枚棋子，或结束连跳', SUICIDE:'落地后己方棋群无气，不能走这一步',
  REPETITION:'这一步会重现历史盘面', UNKNOWN_ACTION:'请选择标记的落点，或再次点击所选棋子取消',
  NOT_YOURS:'只能移动己方棋子'
}
let match = newMatch({maxTurns:PLAY_LIMIT,rules:'rescue'})
let sound = true
let coordinates = false
let review = null
let selected = null
let storageWarned = false
let lastTimeline = null
const reviewing = () => review !== null
const visible = () => reviewing() ? match.frames[review] : match.state
const isLiveEnd = () => !reviewing() && !!match.state.terminal

initControls()
backdrop()
const board = new Board(selectPoint)
const updateAnalysis = initAnalysis(board)
// Reuse the immutable match's settlement when inspecting the same final board.
const finalScores = new WeakMap()
function finalResult() {
  if (!finalScores.has(match)) finalScores.set(match,matchResult(match))
  return finalScores.get(match)
}

function storageMessage() {
  if (storageWarned) return
  storageWarned = true
  toast('浏览器未能自动保存，请在离开前导出棋谱。', 4800)
}

// A session pins one model per AI seat. Only the rule-engine timeline is exported.
let game = local
let catalog = null
let starting = hosted
let paused = false
let failure = ''
let failedAction = null
let choosingFile = false
let job = null
let timer = null
let advice = null
let lastTime = null
const isAI = () => !reviewing() && !match.state.terminal && !!activeModel(game,match.state.toPlay)
const needsVersion = () => !starting && game.mode !== 'local' && changed(game,catalog)
const needsRetry = () => failure || needsVersion()

function adoptCatalog(available) {
  catalog = available
  // Promotion and rollback can change the label of the same frozen network.
  // A real change of weights still requires the version confirmation dialog.
  if (game.mode === 'local' || changed(game,catalog)) return
  if (game.players.some(m => m && ['experimental','source','parameters'].some(k => m[k] !== catalog.models[m.tier][k]))) {
    game = rebind(game,catalog)
    save()
  }
}

function save() {
  try {
    const data = JSON.parse(serializeMatch(match))
    if (game.mode !== 'local') Object.assign(data,{session:game,paused})
    localStorage.setItem(saveKey,JSON.stringify(data))
  } catch { storageMessage() }
}
function load() {
  let data
  try {
    sound = localStorage.getItem(soundKey) !== 'off'
    coordinates = localStorage.getItem(coordsKey) === 'on'
    data = localStorage.getItem(saveKey)
  } catch { storageMessage() }
  if (data) {
    try {
      match = restoreMatch(data)
      const saved = JSON.parse(data)
      game = fromSave(saved.session)
      paused = game.mode === 'watch' || (saved.paused === true && isAI())
    } catch { toast('上次的记录无法还原，已显示空棋盘。',4000) }
  }
  selected = match.state.chain?.at(-1) ?? null
  return !!data
}
function updateSound() {
  $('sound').innerHTML = icon(sound ? 'sound' : 'mute')
  $('sound').title = sound ? '关闭音效' : '开启音效'
  $('sound').setAttribute('aria-label',$('sound').title)
}
function updateCoordinates() {
  $('holes').classList.toggle('coordinates',coordinates)
  $('coords').setAttribute('aria-pressed',String(coordinates))
  $('coords').title = coordinates ? '隐藏坐标' : '显示坐标'
}
$('coords').onclick = () => {
  coordinates = !coordinates
  updateCoordinates()
  try { localStorage.setItem(coordsKey,coordinates ? 'on':'off') } catch { storageMessage() }
}
$('sound').onclick = () => {
  sound = !sound
  try { localStorage.setItem(soundKey, sound ? 'on' : 'off') } catch { storageMessage() }
  updateSound()
  if (sound) clickSound('place')
}


// All asynchronous paths use the same cancellation point. Aborting fetch alone
// cannot prevent a reply that has already reached the browser from being applied.
function interrupt() {
  clearTimeout(timer)
  timer = null
  job?.controller.abort()
  job = null
  advice = null
}

function schedule(delay = 100) {
  if (!isAI() || starting || paused || choosingFile || job || timer || needsRetry() || $('popup').open) return
  timer = setTimeout(() => {
    timer = null
    if (!paused) askAI('turn')
  }, delay)
}

async function askAI(kind) {
  const hint = kind === 'hint'
  if (job || reviewing() || starting || choosingFile || $('popup').open || match.state.terminal ||
      needsRetry() || (hint ? game.mode !== 'play' || isAI() : !isAI())) return
  const model = hint ? currentOpponent(game) : activeModel(game,match.state.toPlay)
  interrupt()
  const request = job = {kind, controller:new AbortController()}
  selected = match.state.chain?.at(-1) ?? null
  hideToast()
  render()
  let answer
  try {
    answer = await requestTurn(match,model,game.level,catalog,request.controller.signal)
  } catch (error) {
    if (job !== request) return
    job = null
    failedAction = kind
    failure = error.message || '请求失败，请重试。'
    render()
    return
  }
  if (job !== request) return
  job = null
  if (hint) {
    advice = answer
    render()
  } else {
    lastTime = answer.ms
    // Only an actual, validated search for the current seat may trigger this.
    // Keep its value estimates, but do not record the unplayed move.
    if (match.autoResign && shouldResign(match,answer.assessment)) return finishResignation(answer.assessment)
    commit(answer.next,answer.actions)
  }
}

async function retry() {
  if (job || reviewing() || match.state.terminal) return
  // A failed catalog fetch can also show Retry. Reconnecting a paused game
  // must not consume an entire move unless a requested step actually failed.
  const kind = isAI() ? (paused ? (failedAction === 'step' ? 'step' : null) : 'turn') :
    failedAction === 'hint' ? 'hint' : null
  const request = job = {kind:'connect',controller:new AbortController()}
  failure = ''
  render()
  try {
    const available = await getCatalog(request.controller.signal)
    if (job !== request) return
    job = null
    failedAction = null
    adoptCatalog(available)
  } catch (error) {
    if (job !== request) return
    job = null
    failure = error.message
    render()
    return
  }
  if (needsVersion()) {
    render()
    dialog('本局模型已更新','<p>原版本暂不可用。确认后将保留棋局，改用当前服务提供的同名模型继续。</p>',
      '使用新版本',() => {
        game = rebind(game,catalog)
        save()
        render()
      },'保留原局')
    return
  }
  render()
  if (kind) askAI(kind)
}

$('recommend').onclick = () => {
  if (advice || job?.kind === 'hint') {
    interrupt()
    render()
  } else askAI('hint')
}
$('ai-pause').onclick = () => {
  if (!isAI()) return
  const stop = !!job || !paused
  interrupt()
  paused = stop
  save()
  render()
  schedule(0)
}
$('ai-step').onclick = () => {
  if (paused && game.mode === 'watch') askAI('step')
}
$('ai-retry').onclick = retry

function commit(next, actions) {
  interrupt()
  failure = ''
  failedAction = null
  hideToast()
  match = next
  const s = match.state
  selected = s.chain?.at(-1) ?? null
  const taken = s.chain ? 0 : s.last.captured.length
  if (sound && actions[0] !== STOP) clickSound(ACTIONS[actions[0]].type,taken>0)
  const steps = actions.filter(id => id !== STOP && id !== PASS).length
  save()
  render(steps)
  if (s.terminal) showResult()
  else if (taken) toast(sideName(s.last.player) + '提取 ' + taken + ' 子' + (s.last.type === 'jump' ? '，本手结束' : ''))
  schedule(game.mode === 'watch' ? Math.max(800, Math.min(1350,245*steps+200)) : 140)
}

function apply(id) {
  if (starting || isAI() || reviewing() || match.state.terminal) return
  const error = illegalReason(match.state,id)
  if (error) return toast(errors[error] || '当前不能这样走')
  commit(advance(match,id),[id])
}

function hintText() {
  const line = advice.actions
  const first = ACTIONS[line[0]]
  const captured = advice.next.state.last.captured.length
  let name = labels[first.type]
  if (first.type === 'stop') name = '结束连跳'
  else if (first.type !== 'pass') {
    const path = first.type === 'place' ? [] : [first.from]
    for (const id of line) if (id !== STOP) path.push(ACTIONS[id].to)
    name = (path.length>2?'连跳':name) + ' ' + pathName(path)
    if (line.at(-1) === STOP) name += '，结束连跳'
    if (captured) name += '，提 ' + captured + ' 子'
  }
  return '<b>' + currentOpponent(game).tier + ' 推荐</b><span class="review-path">' + name + '</span>'
}

function machineHint(s) {
  if (starting) return '正在连接本机 AI…'
  if (job?.kind === 'connect') return '正在重新核对模型版本…'
  if (failure) return '<b>棋局已保留</b><span id="fault"></span>'
  if (needsVersion()) return catalog ? '<b>本局模型版本有变化</b>请核对版本或在本局设置中改为双人。' :
    '<b>未连接本机 AI</b>请启动「吃棋人机.cmd」后重试。'
  if (advice) return hintText()
  if (job?.kind === 'hint') return '<b>正在分析可选走法…</b>你可以照常走子，推荐会自动取消。'
  if (isAI()) {
    const who = activeModel(game,s.toPlay).tier
    const status = paused && !job ? (game.mode === 'watch' ? '观战已暂停，可逐手观看或继续自动对弈。' : '点击继续，让 ' + who + ' 走完这一手。') :
      job ? '<span class="thinking">正在思考</span>' : '准备行棋…'
    const path = s.chain ? sideName(s.toPlay)+'连跳中 '+pathName(s.chain) :
      s.last ? sideName(s.last.player) + moveLabel(s.last) + ' ' + pathName(s.last.path) : '黑方先行'
    return '<b class="review-path">' + path + '</b>' + status
  }
  return ''
}

function selectPoint(i) {
  const inspect = isAI() && paused && !job && !match.state.chain
  if ((isAI() && !inspect) || starting) return
  if (advice || job) {
    interrupt()
    render()
  }
  hideToast()
  const s = visible()
  const color = s.board[i]
  if (reviewing() || s.terminal || inspect) {
    selected = color && selected !== i ? i : null
  } else if (s.chain) {
    if (color || moveId(s.chain.at(-1),i) < 0) return toast(errors.CHAIN_ONLY)
    return apply(moveId(s.chain.at(-1),i))
  } else if (color) {
    selected = selected === i ? null : i
  } else if (selected === null) {
    return apply(i)
  } else if (s.board[selected] === s.toPlay) {
    return apply(moveId(selected,i))
  } else {
    selected = null
  }
  render()
}

function evaluationText() {
  const {value,chosen} = match.assessment
  return '网络值 ' + value.toFixed(3) + ' · 搜索值 ' + chosen.toFixed(3)
}

function instruction(s, routes, result) {
  if (s.terminal === 'resign' && match.assessment && selected === null) {
    return '<b>' + sideName(match.resigned) + '认输 · 盘面黑 ' + result.total[BLACK] +
      ' 分，白 ' + result.total[WHITE] + ' 分</b>' + evaluationText() +
      '<span class="secondary">范围 −1 到 1，越低越不利，不代表胜率。</span>'
  }
  if (reviewing()) {
    if (selected !== null) return '<b>' + pointName(selected) + ' · ' + groupAt(s.board,selected).liberties.length + ' 气</b>当前为只读回看，返回对局后可行棋。'
    if (!s.last) return '空盘开局，黑方先行。'
    const last = s.last
    return '<b>' + sideName(last.player) + moveLabel(last) + (last.captured.length ? ' · 提 ' + last.captured.length + ' 子' : '') + '</b><span class="review-path">' + (pathName(last.path) || '未改变盘面') + '</span>'
  }
  if (result) {
    if (selected !== null) {
      const info = groupAt(s.board,selected)
      const removed = result.detail?.remove.includes(selected)
      return '<b>' + pointName(selected) + ' · 原盘 ' + sideName(info.color) + ' ' + info.members.length +
        ' 子，共 ' + info.liberties.length + ' 气</b>' +
        (removed ? '这组棋已在结算时移除。' : '当前为终局，点空位可取消查看。')
    }
    if (match.resigned) return '<b>' + sideName(match.resigned) + '认输，' +
      sideName(result.winner) + '获胜。</b>悔棋可撤销认输，继续本局。'
    const note = result.detail?.remove.length ? '红叉标出结算时移除的死子。' :
      result.detail?.contested ? '双方都有必死棋群，全部保留。' : '方块标记各方空地，圆点为中立空位。'
    return '黑方 ' + result.total[BLACK] + ' 分，白方 ' + result.total[WHITE] + ' 分。<br>' + note
  }
  if (selected !== null && paused && isAI() && !s.chain && !needsRetry()) {
    const g = groupAt(s.board,selected)
    return '<b>' + pointName(selected) + ' · ' + sideName(g.color) + ' ' + g.members.length + ' 子，共 ' +
      g.liberties.length + ' 气</b>已暂停，点空位取消查看。'
  }
  const hint = machineHint(s)
  if (hint) return hint
  if (s.chain) return '<b>已跳 ' + (s.chain.length - 1) + ' 次 · ' + pointName(selected) + '</b>选择空心圈续跳，或结束连跳。'
  if (selected !== null) {
    const info = groupAt(s.board,selected)
    const header = '<b>' + pointName(selected) + ' · ' + sideName(info.color) + ' ' + info.members.length + ' 子，共 ' + info.liberties.length + ' 气</b>'
    if (info.color !== s.toPlay) return header + '亮点为这组棋的气，点空位取消查看。'
    if (!routes.size) return header + '此子暂无合法走法，再点一次取消。'
    return header + '实心点走一步，空心圈跳跃。再点己子取消。'
  }
  if (s.passStreak) return '<b>对方已停着</b>本手也停着将立即按盘面计分。'
  if (s.turn === s.maxTurns - 1) return '<b>最后一手</b>行棋结束后将按盘面计分。'
  return '点击空位落子，点己方棋子走一步或跳跃。<br>点任意棋子可查看棋群的气数。'
}

function renderMachine() {
  const on = game.mode !== 'local'
  const live = on && !reviewing() && !match.state.terminal
  const ai = isAI()
  const waiting = job?.kind === 'connect' || starting
  document.title = '吃棋 · ' + modes[game.mode]
  $('mode-label').innerHTML = icon(on ? game.mode==='watch'?'eye':'chip' : 'users') + modes[game.mode]
  document.body.dataset.mode = game.mode
  for (const [side,name] of [[BLACK,'black'],[WHITE,'white']]) {
    const model = activeModel(game,side)
    const label = model?.tier ?? '你'
    const node = $(name+'-seat')
    node.textContent = on ? label : sideName(side) + '提子'
    node.parentElement.title = sideName(side) + (on ? ' ' + label : '') + '提子数'
    $(name+'-count').setAttribute('aria-label',node.parentElement.title+' '+visible().captures[side])
  }
  $('ai-controls').hidden = !on
  $('primary').hidden = ai
  $('primary').disabled = starting
  $('resign').hidden = game.mode === 'watch' || ai || reviewing() || !!match.state.terminal
  $('resign').disabled = starting || !!match.state.chain
  $('resign').title = match.state.chain ? '请先结束本手连跳' : sideName(match.state.toPlay) + '认输'
  $('ai-pause').hidden = !ai || Boolean(needsRetry()) || waiting
  if (ai) {
    const stop = !paused || !!job
    $('ai-pause').innerHTML = stop ? icon('pause') + (job?.kind === 'step' ? '取消' : '暂停') : icon('play') + '继续'
  }
  $('ai-retry').hidden = !live || !needsRetry() || waiting
  $('ai-retry').textContent = !failure && catalog && needsVersion() ? '核对版本' : '重试'
  $('ai-step').hidden = !ai || game.mode !== 'watch' || !paused || Boolean(needsRetry()) || waiting
  $('ai-step').disabled = !!job
  $('recommend').hidden = !live || ai || Boolean(needsRetry()) || waiting
  $('recommend').innerHTML = advice ? icon('x') + '收起推荐' : job?.kind === 'hint' ?
    icon('x') + '取消推荐' : icon('sparkle') + 'AI 推荐'
  $('new').disabled = starting
  $('import').disabled = starting
  if (on) {
    const budget = catalog ? ' · ' + catalog.levels[game.level] + ' 次' : ''
    const prefix = catalog?.variant ? catalog.variant + ' · ' : icon('chip')
    $('ai-info').innerHTML = prefix + levelNames[game.level] + budget + icon('info')
    $('ai-info').title = '本局模型与思考档位' + (lastTime != null ? ' · 上次用时 ' + (lastTime/1000).toFixed(2)+' 秒' : '')
  }
  drawAdvice(advice?.actions)
}

function render(animate = false) {
  const s = visible()
  const result = s.terminal ? finalResult() : null
  const readOnly = reviewing() || isAI() || starting || !!s.terminal
  const routes = board.render(s,selected,readOnly,match.resigned ? null : result,animate)
  updateAnalysis(s,match)
  const player = reviewing() ? (s.last?.player ?? BLACK) : result ? (result.winner || BLACK) : s.toPlay
  $('current-piece').className = 'stone ' + stoneClass(player)
  const progress = reviewing() ? '棋谱回看' : result ? '共 ' + s.turn + ' 手' :
    '第 ' + (s.turn+1) + ' 手<span> / ' + s.maxTurns + '</span>'
  $('turn-num').innerHTML = progress + '<span class="rule-name">' + scoringNames[match.rules] + '</span>'
  $('turn-label').textContent = reviewing() ? (review ? '第 ' + review + ' 手' : '初始局面') :
    result ? (result.winner ? sideName(result.winner) + '胜' : '平局') :
      isAI() ? activeModel(game,s.toPlay).tier + ' 执' + (s.toPlay === BLACK ? '黑' : '白') :
      sideName(s.toPlay) + (s.chain ? '连跳' : '行棋')
  $('end-info').hidden = !s.terminal
  $('end-info').textContent = match.resigned ? '终局详情' : '计分详情'
  $('black-count').textContent = s.captures[BLACK]
  $('white-count').textContent = s.captures[WHITE]
  $('hint').innerHTML = instruction(s,routes,result)
  if ($('fault')) $('fault').textContent = failure
  $('undo').disabled = starting || reviewing() || !beforeHumanMove(match,game)
  $('undo').title = match.resigned ? '撤销认输' : '悔棋'
  $('primary').innerHTML = reviewing() ? icon('last') + '返回对局' :
    result ? icon('plus') + '再来一局' :
      s.chain ? icon('check') + '结束连跳' : icon('pass') + (s.passStreak ? '停着结算' : '停一手')
  renderMachine()
  renderHistory()
}

function renderHistory() {
  const s = match.state
  const at = reviewing() ? review : s.turn
  const list = $('records')
  const changed = lastTimeline !== match.frames
  $('empty-record').hidden = s.turn !== 0
  $('empty-note').textContent = match.resigned ? '本局未行棋' : '等待第一手'
  $('resign-label').hidden = !match.resigned
  $('resign-label').textContent = match.resigned ? sideName(match.resigned) + '认输' : ''
  list.hidden = $('history-controls').hidden = !s.turn
  $('export').disabled = !match.actions.length && !match.resigned
  if (changed) {
    const rows = []
    for (let i = 1; i <= s.turn; i++) {
      const item = match.frames[i].last
      const path = pathName(item.path)
      const taking = item.captured.length > 0 ? '提 ' + item.captured.length : ''
      const label = moveLabel(item)
      const name = '第 ' + i + ' 手 ' + sideName(item.player) + label + ' ' + path + ' ' + taking
      rows.push('<button class="record-row" data-turn="' + i + '" title="' + name + '" aria-label="' + name + '"><span class="number">' + i + '</span>' + stone(item.player) +
        '<span>' + label + '</span><span class="path">' + (path || '—') + '</span><span class="take">' + taking + '</span></button>')
    }
    list.innerHTML = rows.join('')
    lastTimeline = match.frames
  }
  const old = list.querySelector('.active')
  const active = list.children[at-1]
  if (changed || old !== (active ?? null)) {
    old?.classList.remove('active')
    active?.classList.add('active')
    scrollToActive()
  }
  $('position').textContent = at + ' / ' + s.turn
  $('first').disabled = $('prev').disabled = at === 0
  $('next').disabled = !reviewing() || at === s.turn
  $('live').disabled = !reviewing()
}

function scrollToActive() {
  const list = $('records')
  const active = list.querySelector('.active')
  if (!active) { list.scrollTop = 0; return }
  const box=list.getBoundingClientRect(), row=active.getBoundingClientRect()
  if (row.bottom > box.bottom) list.scrollTop += Math.ceil(row.bottom-box.bottom)
  if (row.top < box.top) list.scrollTop -= Math.ceil(box.top-row.top)
}
new ResizeObserver(scrollToActive).observe($('records'))


function navigate(index) {
  interrupt()
  hideToast()
  const s = match.state
  if (index === null || index > s.turn) review = null
  else review = Math.max(0,index)
  selected = reviewing() ? null : s.chain?.at(-1) ?? null
  render()
  schedule(180)
}
$('records').onclick = e => {
  const row = e.target.closest('[data-turn]')
  if (row) navigate(Number(row.dataset.turn))
}
$('first').onclick = () => navigate(0)
$('prev').onclick = () => navigate(reviewing() ? review-1 : match.state.turn - (match.state.chain ? 0 : 1))
$('next').onclick = () => navigate((review ?? match.state.turn)+1)
$('live').onclick = () => navigate(null)
document.addEventListener('keydown', e => {
  if ($('popup').open || e.key !== 'Escape') return
  if (advice || job?.kind === 'hint') { interrupt(); render() }
  else if (reviewing()) navigate(null)
  else if (!match.state.chain) { selected = null; render() }
})
$('primary').onclick = () => {
  if (reviewing()) return navigate(null)
  if (isLiveEnd()) return startNew()
  apply(match.state.chain ? STOP : PASS)
}
// Any modal freezes the current position. Dismissing it resumes only the
// current session, never the running request that preceded the dialog.
function freeze() {
  interrupt()
  render()
}
$('popup').addEventListener('close',() => schedule(160))
function replace(next,session,hold=false) {
  interrupt()
  game = session
  match = next
  lastTime = null
  paused = hold
  failure = ''
  failedAction = null
  save()
  navigate(null)
}
function finishResignation(assessment = null) {
  const end = resign(match,assessment)
  replace(end,game)
  // For a manual resignation, let the confirmation dialog finish closing.
  queueMicrotask(() => { if (match === end) showResult() })
}
$('resign').onclick = () => {
  const s = match.state
  if (starting || game.mode === 'watch' || isAI() || reviewing() || s.terminal || s.chain) return
  const original = match
  freeze()
  const loser = sideName(s.toPlay)
  const victor = sideName(s.toPlay === BLACK ? WHITE : BLACK)
  dialog(loser + '认输？','<p>确认后' + victor + '直接获胜。认输不计手数，棋谱保留至当前局面。</p>',
    '确认认输',() => { if (match === original) finishResignation() },'继续对局')
  $('dialog-buttons').querySelector('.outline').focus()
}
$('undo').onclick = () => {
  const next = beforeHumanMove(match,game)
  if (!next || reviewing()) return
  freeze()
  const s = match.state
  const localMatch = game.mode === 'local'
  if (match.resigned) {
    const hold = !!activeModel(game,s.toPlay)
    const more = (!localMatch && match.autoResign ? '本局将关闭 AI 自动认输。' : '') +
      (hold ? '点击「继续」可让 AI 行棋。' : localMatch ? '请双方确认。' : '')
    const resume = s.turn ? '保留全部 ' + s.turn + ' 手棋谱，仍由' + sideName(s.toPlay) + '行棋。' : '恢复空盘，黑方先行。'
    dialog('撤销认输','<p>' + resume + more + '</p>',
      localMatch ? '双方同意' : '撤销认输',() => replace(next,game,hold),'保留结果')
    return
  }
  const what = s.chain ? '撤销正在进行的整段连跳' : '撤销' + sideName(s.last.player) + '的第 ' + s.turn + ' 手'
  const prompt = game.mode === 'play' ? '将回到你第 ' + (next.state.turn+1) + ' 手行棋前，恢复当时的盘面和提子数。' :
    '将' + what + '，并恢复行棋前的盘面和提子数。' + (localMatch ? '请双方确认。' : '观战将暂停。')
  dialog(localMatch ? '申请悔棋' : '悔棋','<p>' + prompt + '</p>',localMatch ? '双方同意' : '确认悔棋',
    () => replace(next,game,game.mode === 'watch'),'保留原局')
}
$('ai-info').onclick = () => {
  freeze()
  showInfo(game,catalog,match,() => replace(match,local))
}

function startNew(importing=null) {
  freeze()
  const view = {catalog,game,match,importing,
    confirm(session,options) {
      const next = importing ?? newMatch(options)
      replace(next,session,!!importing && session.mode === 'watch')
    },
    async onRetry() {
      const button = $('connect')
      button.disabled = true
      button.textContent = '连接中…'
      try {
        const available = await getCatalog()
        if (!button.isConnected || !$('popup').open) return
        adoptCatalog(available)
        setup({...view,catalog,game,draftLimit:$('limit')?.value,
          draftRules:$('popup').querySelector('input[name="rules"]:checked')?.value})
      } catch {
        button.disabled = false
        button.textContent = '重试连接'
      }
    }
  }
  setup(view)
}
$('new').onclick = () => startNew()

function settlementNotes(detail) {
  if (!detail) return '<p class="secondary">经典计分保留盘上全部棋子。</p>'
  const {groups,contested,remove} = detail
  if (!groups.length) return '<p class="secondary">盘上没有只剩一口气的棋群，按原盘计分。</p>'
  const note = contested ? '双方同时有必死棋群，全部保留，按原盘计分。' :
    remove.length ? '结算时移除 ' + sideName(groups.find(g=>g.status==='forced').color) +
      ' ' + remove.length + ' 子，按剩余棋子重新划分空地。红叉标出移除的棋子。' : '没有确认必死的棋群，按原盘计分。'
  const rows = groups.map(g=>{
    const header = sideName(g.color) + ' ' + pointName(g.members[0]) + ' · ' + g.members.length + ' 子'
    const status = g.status === 'unknown' ? '尚未查清，保留' :
      g.status === 'saved' ? '可救，保留' : contested ? '双方均有必死群，保留' : '必死，移除'
    const path = g.save ? '可救走法为' + moveLabel(g.save) + ' ' + pathName(g.save.path) : ''
    return '<li><b>' + header + '</b>　' + status + '<div class="secondary">仅余 ' +
      pointName(g.liberties[0]) + ' 一口气，已检查 ' + g.checked + ' 种局面。' + path + '</div></li>'
  })
  return '<p id="settlement-note">' + note + '</p><details class="settlement"><summary>查看 ' +
    groups.length + ' 个单气棋群的判定</summary><ul>' + rows.join('') + '</ul></details>'
}

function showResult() {
  const s=match.state, result=finalResult()
  if (match.resigned) {
    const player = activeModel(game,match.resigned)
    const who = sideName(match.resigned) + (match.assessment ? ' ' + (player?.tier ?? 'AI') + ' ' : '')
    const reason = match.assessment ?
      '<div class="assessment"><p>认输时盘面　黑方 ' + result.total[BLACK] + ' 分，白方 ' +
      result.total[WHITE] + ' 分</p><p><strong>' + evaluationText() + '</strong></p>' +
      '<p class="secondary">两项评估分别来自认输方的网络和本手所选走法的搜索。范围 −1 到 1，越低越不利，不能直接当作胜率。</p></div>' : ''
    dialog(sideName(result.winner) + '胜','<p><strong>' + who + '认输</strong>，共 ' + s.turn +
      ' 手。本局不按分数判胜负。</p>' + reason + '<p class="secondary">可以回看棋谱，或通过悔棋撤销认输并继续对局。</p>','查看终局')
    return
  }
  const title = result.winner ? sideName(result.winner) + '胜 ' + result.margin + ' 分' : '双方平局'
  const summary = s.terminal === 'passes' ? '双方连续停着' : '达到手数上限'
  const before = result.detail?.before
  const cells = [BLACK,WHITE].map(c =>
    '<span>' + stone(c) + sideName(c) + '</span>' + (before ? '<span>' + before.total[c] + '</span>' : '') +
    '<span>' + result.stones[c] + '</span><span>' + result.territory[c] + '</span><b>' + result.total[c] + '</b>').join('')
  dialog(title,'<p>' + summary + '，共 ' + s.turn + ' 手。' + scoringNames[match.rules] + '。</p>' +
    '<div class="score-grid' + (before ? ' adjusted' : '') + '"><span>棋方</span>' +
    (before ? '<span>原分</span>' : '') + '<span>存子</span><span>空地</span><span>总分</span>' + cells + '</div>' +
    settlementNotes(result.detail) + '<p class="secondary">中立空位 ' + result.neutral +
    ' 个。提子不另计分，无贴目。</p>','查看终局')
}
$('end-info').onclick = showResult

$('rules').onclick = () => {
  freeze()
  dialog('吃棋规则',
  '<h4>开局与行动</h4><p>空盘黑先，双方交替。每手可以落一枚新子、移动一枚己子、跳跃或停着。棋子不限量，六个彩色区域只作装饰。</p>' +
  '<h4>走子与连跳</h4><p>点空位落子，点己子选择走法。沿线走到相邻空位，或沿直线跳过一枚相邻的任意颜色棋子，落在它后面的空位。跳过本身不吃子。</p>' +
  '<div class="rules-legend"><span><i class="marker dot"></i>走一步</span><span><i class="marker"></i>跳跃</span></div>' +
  '<p>每次落地都可以改变方向续跳，也可以结束连跳。只能跳同一枚棋子，不能返回起点或本手已到过的点。<strong>一旦吃子立即停跳</strong>，没有合法续跳时自动交手。整段连跳只算一手。</p>' +
  '<h4>共享气与提子</h4><p>沿线相邻的空位是气。内部单子最多六气，凹角五气，边线四气，星尖两气。同色相连共享气，同一空位只算一次。点棋子可查看气数。</p>' +
  '<p>落子、走子和每一跳都先提走所有无气敌群，再检查己方。落地后仍无气，或重现开局和任一已完成手的盘面，均属非法。停着不受重复限制。</p>' +
  '<h4>看气与点目</h4><p>「看气」显示每组气数，红色表示只剩一口气。「点目」标出独占空地和中立空位。局中试算只看当前盘面，终局再按本局规则结算。</p>' +
  '<h4>终局与胜负 · 本局' + scoringNames[match.rules] + '</h4><p>连续两手停着或达到本局 ' +
  match.state.maxTurns + ' 手上限时结算。得分为<strong>盘上存子加独占空地</strong>。连通空区只接触一方就归该方，接触双方或都不接触则中立。提子不另加分，不贴目，同分平局。</p>' +
  '<p><strong>判死计分</strong>只检查剩一口气的棋群。让守方先走完整一手，包括连跳。若所有走法之后对手都能在下一手提走整组，结算时移除该组再划分空地。未能查清的棋群保留。双方同时有必死群时都保留。</p>' +
  '<p><strong>经典计分</strong>保留所有盘上棋子。导入棋谱沿用原规则和手数上限。</p>' +
  '<h4>认输</h4><p>轮到自己时可以认输，连跳中不能认输。认输方直接判负，不增加手数。悔棋可撤销认输。</p>' +
  '<p>判死计分可在新对局中允许 AI 认输。' + autoHelp + '经典局的 AI 不会主动认输。</p>' +
  '<h4>操作与保存</h4><p>再次点击选中棋子或按 Esc 取消选择。棋位按从上到下 A 至 Q 行、各行从左到右编号。点击棋谱可回看。浏览器会尝试保存当前对局，导出棋谱可跨设备继续。</p>',
  '知道了', null, null, true)
}

$('export').onclick = () => {
  const url = URL.createObjectURL(new Blob([serializeMatch(match)],{type:'application/json'}))
  const link = document.createElement('a')
  link.href = url
  link.download = '吃棋-' + new Date().toISOString().slice(0,10) + '-' + match.state.turn + '手.json'
  link.click()
  setTimeout(() => URL.revokeObjectURL(url), 1500)
}
$('import').onclick = () => {
  choosingFile = true
  freeze()
  $('file').click()
}
$('file').oncancel = () => {
  choosingFile = false
  schedule()
}
$('file').onchange = async () => {
  const file = $('file').files[0]
  $('file').value = ''
  const origin = match, session = game
  try {
    if (!file) return
    if (file.size > 1_000_000) throw new RangeError()
    const loaded = restoreMatch(await file.text())
    if (match !== origin || game !== session || $('popup').open) return toast('棋局已变化，请重新选择棋谱。')
    startNew(loaded)
  } catch {
    toast('棋谱格式或走法无效，当前棋局已保留。',3000)
  } finally {
    choosingFile = false
    schedule()
  }
}

async function init() {
  const restored = load()
  updateSound()
  updateCoordinates()
  render()
  if (!hosted) return
  try {
    adoptCatalog(await getCatalog())
    if (!restored && !match.actions.length) {
      game = makeSession('play','standard',BLACK,null,catalog.models.Luna)
      match = newMatch({maxTurns:PLAY_LIMIT,rules:'rescue',autoResign:true})
      save()
    }
  } catch (error) {
    if (game.mode === 'local') toast('未连接本机 AI，暂用本地双人。可在新对局中重试。',5000)
    else failure = error.message
  }
  starting = false
  render()
  schedule()
}
init()
