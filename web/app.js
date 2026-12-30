import {
  BLACK, WHITE, PASS, STOP, DEFAULT_LIMIT, MAX_LIMIT, ACTIONS, moveId, groupAt, score,
  illegalReason, newMatch, advance, undo, restoreMatch, serializeMatch
} from '../engine/index.js'
import { Board, stoneClass, sideName, pathName, pointName, stone } from './board.js'
import { backdrop } from './art.js'
import { initControls, dialog, toast, hideToast, icon, clickSound } from './controls.js'

const $ = id => document.getElementById(id)
const saveKey = 'chiqi.match.v1'
const soundKey = 'chiqi.sound.v1'
const coordsKey = 'chiqi.coords.v1'
const labels = {place:'落子',step:'移动',jump:'跳跃',pass:'停着'}
const errors = {
  OCCUPIED:'这里已有棋子', NO_BRIDGE:'跳跃需要越过一枚相邻棋子', REVISIT:'连跳不能返回已经到过的棋位',
  CHAIN_ONLY:'请继续跳同一枚棋子，或结束连跳', SUICIDE:'落地后己方棋群无气，不能走这一步',
  REPETITION:'这一步会重现历史盘面', UNKNOWN_ACTION:'请选择标记的落点，或再次点击所选棋子取消',
  NOT_YOURS:'只能移动己方棋子'
}
let match = newMatch()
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

function storageMessage() {
  if (storageWarned) return
  storageWarned = true
  toast('浏览器未能自动保存，请在离开前导出棋谱。', 4800)
}
function save() {
  try { localStorage.setItem(saveKey,serializeMatch(match)) }
  catch { storageMessage() }
}
function load() {
  let data
  try {
    sound = localStorage.getItem(soundKey) !== 'off'
    coordinates = localStorage.getItem(coordsKey) === 'on'
    data = localStorage.getItem(saveKey)
  } catch { storageMessage() }
  if (data) {
    try { match = restoreMatch(data) }
    catch { toast('上次的记录无法还原，已显示空棋盘。',4000) }
  }
  selected = match.state.chain?.at(-1) ?? null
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

function apply(id) {
  const error = illegalReason(match.state,id)
  if (error) return toast(errors[error] || '当前不能这样走')
  hideToast()
  match = advance(match,id)
  const state = match.state
  selected = state.chain?.at(-1) ?? null
  const count = state.chain ? 0 : state.last.captured.length
  if (sound && id !== STOP) clickSound(ACTIONS[id].type, count>0)
  save()
  render(id !== STOP && id !== PASS)
  if (state.terminal) showResult()
  else if (count) toast(sideName(state.last.player) + '提取 ' + count + ' 子' + (state.last.type === 'jump' ? '，本手结束' : ''))
}

function selectPoint(i) {
  hideToast()
  const s = visible()
  const color = s.board[i]
  if (reviewing() || s.terminal) {
    if (s.terminal) return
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

function instruction(s, routes, result) {
  if (reviewing()) {
    if (selected !== null) return '<b>' + pointName(selected) + ' · ' + groupAt(s.board,selected).liberties.length + ' 气</b>当前为只读回看，返回对局后可行棋。'
    if (!s.last) return '空盘开局，黑方先行。'
    const last = s.last
    return '<b>' + sideName(last.player) + labels[last.type] + (last.captured.length ? ' · 提 ' + last.captured.length + ' 子' : '') + '</b><span class="review-path">' + (pathName(last.path) || '未改变盘面') + '</span>'
  }
  if (result) return '黑方 ' + result.total[BLACK] + ' 分，白方 ' + result.total[WHITE] + ' 分。<br>方块标记各方空地，圆点为中立空位。'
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

function render(animate = false) {
  const s = visible()
  const result = s.terminal ? score(s.board) : null
  const routes = board.render(s,selected,reviewing(),result,animate)
  const player = reviewing() ? (s.last?.player ?? BLACK) : result ? (result.winner || BLACK) : s.toPlay
  $('current-piece').className = 'stone ' + stoneClass(player)
  $('turn-num').innerHTML = reviewing() ? '棋谱回看' : result ? '共 ' + s.turn + ' 手' :
    '第 ' + (s.turn+1) + ' 手<span> / ' + s.maxTurns + '</span>'
  $('turn-label').textContent = reviewing() ? (review ? '第 ' + review + ' 手' : '初始局面') :
    result ? (result.winner ? sideName(result.winner) + '胜' : '平局') :
      sideName(s.toPlay) + (s.chain ? '连跳' : '行棋')
  $('end-info').hidden = !isLiveEnd()
  $('black-count').textContent = s.captures[BLACK]
  $('white-count').textContent = s.captures[WHITE]
  $('hint').innerHTML = instruction(s,routes,result)
  $('undo').disabled = reviewing() || !match.actions.length
  $('primary').innerHTML = reviewing() ? icon('last') + '返回对局' :
    result ? icon('plus') + '再来一局' :
      s.chain ? icon('check') + '结束连跳' : icon('pass') + (s.passStreak ? '停着结算' : '停一手')
  renderHistory()
}

function renderHistory() {
  const s = match.state
  const at = reviewing() ? review : s.turn
  const list = $('records')
  const changed = lastTimeline !== match.frames
  $('empty-record').hidden = s.turn !== 0
  list.hidden = $('history-controls').hidden = !s.turn
  $('export').disabled = !match.actions.length
  if (changed) {
    const rows = []
    for (let i = 1; i <= s.turn; i++) {
      const item = match.frames[i].last
      const path = pathName(item.path)
      const taking = item.captured.length > 0 ? '提 ' + item.captured.length : ''
      const label = item.type === 'jump' && item.path.length > 2 ? '连跳' : labels[item.type]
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
  hideToast()
  const s = match.state
  if (index === null || index > s.turn) review = null
  else review = Math.max(0,index)
  selected = reviewing() ? null : s.chain?.at(-1) ?? null
  render()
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
  if (reviewing()) navigate(null)
  else if (!match.state.chain) { selected = null; render() }
})
$('primary').onclick = () => {
  if (reviewing()) return navigate(null)
  if (isLiveEnd()) return startNew()
  apply(match.state.chain ? STOP : PASS)
}
function replace(next) {
  match = next
  save()
  navigate(null)
}
$('undo').onclick = () => {
  const s = match.state
  const what = s.chain ? '撤销正在进行的整段连跳' : '撤销' + sideName(s.last.player) + '的第 ' + s.turn + ' 手'
  dialog('申请悔棋','<p>将' + what + '，并恢复行棋前的盘面和提子数。请双方确认。</p>', '双方同意', () => {
    replace(undo(match))
  }, '保留原局')
}

function startNew() {
  const notice = match.actions.length ? '<p>开始后将替换当前棋局。若需保留，请先导出棋谱。</p>' : ''
  dialog('新对局',notice +
    '<label class="field">手数上限<input id="limit" type="number" min="2" max="' + MAX_LIMIT + '" step="1" required value="' + match.state.maxTurns + '"></label>' +
    '<p class="secondary">默认 ' + DEFAULT_LIMIT + ' 手，可设 2 至 ' + MAX_LIMIT + ' 手。黑方先行，连续两次停着或达到上限后结算。</p>',
    '开始对局', () => {
      if (!$('limit').reportValidity()) return false
      replace(newMatch({maxTurns:$('limit').valueAsNumber}))
    })
}
$('new').onclick = startNew

function showResult() {
  const s=match.state, result=score(s.board)
  const title = result.winner ? sideName(result.winner) + '胜 ' + result.margin + ' 分' : '双方平局'
  const summary = s.terminal === 'passes' ? '双方连续停着' : '达到手数上限'
  const cells = [BLACK,WHITE].map(c =>
    '<span>' + stone(c) + sideName(c) + '</span><span>' + result.stones[c] + '</span><span>' + result.territory[c] + '</span><b>' + result.total[c] + '</b>').join('')
  dialog(title,'<p>' + summary + '，共 ' + s.turn + ' 手。</p>' +
    '<div class="score-grid"><span>棋方</span><span>存子</span><span>空地</span><span>总分</span>' + cells + '</div>' +
    '<p class="secondary">中立空位 ' + result.neutral + ' 个。提子不另计分，无贴目。</p>','查看终局')
}
$('end-info').onclick = showResult

$('rules').onclick = () => dialog('吃棋规则',
  '<h4>开局与行动</h4><p>空盘黑先，双方交替。每手可以落一枚新子、移动一枚己子、跳跃或停着。棋子不限量，六个彩色区域只作装饰。</p>' +
  '<h4>走子与连跳</h4><p>点空位落子，点己子选择走法。沿线走到相邻空位，或沿直线跳过一枚相邻的任意颜色棋子，落在它后面的空位。跳过本身不吃子。</p>' +
  '<div class="rules-legend"><span><i class="marker dot"></i>走一步</span><span><i class="marker"></i>跳跃</span></div>' +
  '<p>每次落地都可以改变方向续跳，也可以结束连跳。只能跳同一枚棋子，不能返回起点或本手已到过的点。<strong>一旦吃子立即停跳</strong>，没有合法续跳时自动交手。整段连跳只算一手。</p>' +
  '<h4>共享气与提子</h4><p>沿线相邻的空位是气。内部单子最多六气，凹角五气，边线四气，星尖两气。同色相连共享气，同一空位只算一次。点棋子可查看气数。</p>' +
  '<p>落子、走子和每一跳都先提走所有无气敌群，再检查己方。落地后仍无气，或重现开局和任一已完成手的盘面，均属非法。停着不受重复限制。</p>' +
  '<h4>终局与胜负</h4><p>连续两手停着或达到本局 ' + match.state.maxTurns + ' 手上限时结算。得分为<strong>盘上存子加独占空地</strong>。连通空区只接触一方就归该方，接触双方或都不接触则中立。提子不另加分，不判死子，不贴目，同分平局。</p>' +
  '<h4>操作与保存</h4><p>再次点击选中棋子或按 Esc 取消选择。棋位按从上到下 A 至 Q 行、各行从左到右编号。点击棋谱可回看。浏览器会尝试保存当前对局，导出棋谱可跨设备继续。</p>',
  '知道了', null, null, true)

$('export').onclick = () => {
  const url = URL.createObjectURL(new Blob([serializeMatch(match)],{type:'application/json'}))
  const link = document.createElement('a')
  link.href = url
  link.download = '吃棋-' + new Date().toISOString().slice(0,10) + '-' + match.state.turn + '手.json'
  link.click()
  setTimeout(() => URL.revokeObjectURL(url), 1500)
}
$('import').onclick = () => $('file').click()
$('file').onchange = async () => {
  const file = $('file').files[0]
  $('file').value = ''
  if (!file) return
  let loaded
  try {
    if (file.size > 1_000_000) throw new RangeError()
    loaded = restoreMatch(await file.text())
  } catch {
    return toast('棋谱格式或走法无效，当前棋局已保留。',3000)
  }
  const s = loaded.state
  const stateLabel = s.terminal ? '已结束' : s.chain ? '连跳中' : '未结束'
  dialog('导入棋谱','<p>已验证 ' + s.turn + ' 手，棋局' + stateLabel + '。导入将替换当前对局。</p>',
    '确认导入', () => replace(loaded))
}

load()
updateSound()
updateCoordinates()
render()
