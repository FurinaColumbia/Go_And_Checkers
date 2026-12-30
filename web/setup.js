import { BLACK, WHITE, DEFAULT_LIMIT, MATCH_LIMIT, MAX_LIMIT } from '../engine/index.js'
import { dialog, icon } from './controls.js'
import { stone, sideName } from './board.js'
import { tiers, levelNames, modes, makeSession, local, hosted, currentOpponent } from './ai.js'

// The historical training/evaluation protocol stays at its original 300
// turns. Browser matches always send their explicit limit with the record.
export const PLAY_LIMIT = MATCH_LIMIT
export const scoringNames = {rescue:'判死计分',classic:'经典计分'}
export const autoHelp = '持续大幅落后、未发现明显反击时，AI 可主动认输。撤销认输后，本局关闭自动认输。'
const $ = id => document.getElementById(id)
const checked = name => $('popup').querySelector('input[name="' + name + '"]:checked').value
function radios(name,title,choices,selected) {
  return '<fieldset class="choices options-' + name + '"><legend>' + title + '</legend><div>' +
    choices.map(([value,label]) => '<label><input type="radio" name="' + name + '" value="' + value +
      '"' + (String(selected) === value ? ' checked' : '') + '><span>' + label + '</span></label>').join('') +
    '</div></fieldset>'
}
function picker(id,label,selected,catalog) {
  return '<label class="choose-model">' + label + '<select id="' + id + '">' +
    tiers.map(tier => '<option value="' + tier + '"' + (tier === selected ? ' selected' : '') + '>' +
      tier + (catalog.models[tier].experimental ? ' · 实验' : '') + '</option>').join('') + '</select></label>'
}

function settings(game,catalog) {
  const mode = radios('mode','对局方式',Object.entries(modes),game.mode)
  const human = radios('human','我方执色',[['1',stone(BLACK)+'黑方'],['2',stone(WHITE)+'白方'],['random','随机']],game.human ?? BLACK)
  const opponent = currentOpponent(game)?.tier ?? 'Luna'
  const models = '<div id="play-options">' + human +
    picker('ai-tier','对手模型',opponent,catalog) + '</div><div id="watch-options" class="watch-pair">' +
    picker('black-tier',stone(BLACK)+'黑方',game.players[BLACK]?.tier ?? 'Luna',catalog) +
    picker('white-tier',stone(WHITE)+'白方',game.players[WHITE]?.tier ?? 'Terra',catalog) + '</div>'
  const level = radios('level','思考档位',Object.entries(levelNames).map(([v,k])=>[v,k +
    '<small>' + catalog.levels[v] + ' 次</small>']),game.level)
  return '<div id="settings">' + mode + '<div id="machine-options">' + models + level +
    '<div class="machine-meta secondary">' + icon('chip') + '<span id="cpu-info"></span></div></div></div>'
}

function selectedGame(catalog) {
  if (!catalog) return local
  const mode = checked('mode')
  if (mode === 'local') return local
  const choice = checked('human')
  const human = choice === 'random' ? (Math.random() < .5 ? BLACK : WHITE) : Number(choice)
  const model = id => catalog.models[$(id).value]
  const [b,w] = mode === 'watch' ? [model('black-tier'),model('white-tier')] : [model('ai-tier'),model('ai-tier')]
  return makeSession(mode,checked('level'),human,b,w)
}

function updateSetup(catalog) {
  const mode = checked('mode')
  $('play-options').hidden = mode !== 'play'
  $('watch-options').hidden = mode !== 'watch'
  $('machine-options').hidden = mode === 'local'
  if (mode === 'local') return
  const ids = mode === 'play' ? ['ai-tier'] : ['black-tier','white-tier']
  const selected = [...new Set(ids.map(id => catalog.models[$(id).value]))]
  const expanded = selected.filter(m => m.step === 0 && (m.tier === 'Sol' || m.tier === 'Astra'))
  const text = expanded.length ? expanded.map(m => m.tier).join('、') + ' 由 Terra 扩容，尚未独立训练。' :
    selected.some(m => m.experimental) ? '含实验权重，棋力以实战为准。' : '每次行动和续跳分别搜索。'
  const variant = catalog.variant ? catalog.variant + '模型 · ' : ''
  $('cpu-info').textContent = variant + '本机 ' + catalog.device + ' 推理。' + text
}

function scoringOptions(initial,canChoose) {
  const toggle = canChoose ? '<label id="auto-toggle" class="auto-toggle" title="' + autoHelp + '">' +
    '<input type="checkbox" id="auto-resign" aria-describedby="auto-note">允许 AI 认输</label>' +
    '<span id="auto-note" hidden>' + autoHelp + '</span>' : ''
  return '<div id="match-options"><div class="scoring-line">' +
    radios('rules','终局规则',Object.entries(scoringNames),initial) + toggle + '</div>' +
    '<p id="scoring-note" class="secondary"></p></div>'
}

function bindScoring(canChoose) {
  const toggle = $('auto-resign')
  let enabled = true
  if (toggle) toggle.onchange = () => { enabled = toggle.checked }
  function update() {
    const rescue = checked('rules') === 'rescue'
    const ai = canChoose && checked('mode') !== 'local'
    if (toggle) {
      $('auto-toggle').hidden = !ai
      toggle.disabled = !ai || !rescue
      toggle.checked = !toggle.disabled && enabled
    }
    $('scoring-note').textContent = rescue ?
      '终局仅移除先走一手仍必被整组提走的单气棋群。双方同时有必死群时都保留。' :
      '按盘上存子与独占空地直接计分。' + (ai ? '经典局的 AI 不会主动认输。' : '')
  }
  $('match-options').onchange = update
  update()
  return update
}

// Use the same setup to start a new game or take over an imported record.
export function setup({catalog,game,match,importing,confirm,onRetry,draftLimit,draftRules='rescue'}) {
  const s = (importing ?? match).state
  const canChoose = hosted && catalog && (!importing || !s.terminal)
  const offline = hosted && !catalog && (!importing || !s.terminal) ?
    '<div class="machine-meta secondary"><span>未连接本机 AI，可先下双人棋。</span><button id="connect" class="small outline">重试连接</button></div>' :
    !hosted && !importing ? '<p class="secondary">当前为离线双人。人机对战和 AI 观战请从「吃棋人机.cmd」启动。</p>' : ''
  const notice = importing ? '<p>已验证 ' + s.turn + ' 手，上限 ' + s.maxTurns + ' 手，' +
    (importing.resigned ? sideName(importing.resigned) + '认输' : s.terminal ? '棋局已结束' :
      sideName(s.toPlay)+(s.chain?'连跳中':'行棋')) + '。导入将替换当前对局。</p>' +
    '<p class="secondary">保留棋谱的<strong>' + scoringNames[importing.rules] + '</strong>规则。' +
    (canChoose && importing.rules==='rescue' ? 'AI 自动认输' + (importing.autoResign ? '已开启。' : '已关闭。') : '') + '</p>' :
    match.actions.length || match.resigned ? '<p class="secondary">新对局将替换当前棋局。若需保留，请先导出棋谱。</p>' : ''
  const limit = '<div class="field limit-field"><label for="limit">手数上限</label><div class="limits">' +
    [PLAY_LIMIT, 200, DEFAULT_LIMIT].map(n=>'<button type="button" class="small outline" id="limit-'+n+
      '" data-turns="'+n+'">'+n+' 手</button>').join('') +
    '<input id="limit" type="number" min="2" max="' + MAX_LIMIT + '" step="1" required value="'+PLAY_LIMIT+'"></div></div>'
  const how = '<p class="secondary">可设 2 至 ' + MAX_LIMIT + ' 手。连续两次停着或达到上限即结算。</p>'
  const options = importing ? '' : scoringOptions(draftRules,canChoose) + limit + how
  dialog(importing ? '导入棋谱' : '新对局',notice + (canChoose ? settings(game,catalog) : offline) + options,
    importing ? '确认导入' : '开始对局', () => {
      if (!importing && !$('limit').reportValidity()) return false
      const session = selectedGame(canChoose ? catalog : null)
      confirm(session, importing ? null : {
        maxTurns:$('limit').valueAsNumber, rules:checked('rules'),
        autoResign:session.mode !== 'local' && $('auto-resign').checked
      })
    }, '取消',Boolean(canChoose))
  const updateScoring = importing ? null : bindScoring(canChoose)
  if (!importing) {
    const input = $('limit')
    if (draftLimit !== undefined) input.value = draftLimit
    const presets = $('popup').querySelectorAll('[data-turns]')
    const mark = () => presets.forEach(b=>b.setAttribute('aria-pressed',Number(b.dataset.turns) === input.valueAsNumber))
    for (const b of presets) b.onclick = () => { input.value = b.dataset.turns; mark() }
    input.oninput = mark
    mark()
  }
  if (canChoose) {
    $('settings').onchange = () => { updateSetup(catalog); updateScoring?.() }
    updateSetup(catalog)
  } else if ($('connect')) {
    $('connect').onclick = onRetry
  }
}

export function showInfo(game,catalog,match,makeLocal) {
  const lines = [BLACK,WHITE].map(c=>{
    const m = game.players[c]
    return '<div class="model-line">' + stone(c) + '<div><b>' + sideName(c) + ' · ' + (m ? m.tier : '你') +
      '</b>' + (m ? '<span class="secondary">' + m.parameters.toLocaleString('zh-CN') + ' 参数 · 第 ' + m.step +
      ' 步' + (m.experimental ? ' · 实验' : '') + '</span><span class="source" id="source-' + c + '"></span>' +
        '<span class="fingerprint">SHA-256 · ' + m.sha256.slice(0,16) + '…</span>' : '') + '</div></div>'
  }).join('')
  const variant = catalog?.variant ? catalog.variant + '模型 · ' : ''
  const level = variant + levelNames[game.level] + (catalog ? ' · 每次决策搜索 ' + catalog.levels[game.level] + ' 次' : '')
  dialog('本局设置',lines + '<p class="machine-meta">' + icon('chip') + level + '</p>' +
    '<p class="secondary">' + scoringNames[match.rules] + ' · ' + match.state.maxTurns + ' 手上限 · AI 自动认输' +
      (match.autoResign ? '已开启' : '已关闭') + '</p>' +
    '<p class="secondary">本局使用固定的模型版本。' + (game.mode === 'play' ? '推荐由同一对手模型给出，需你自行走子。' :
      '暂停观战后可逐手播放。') + '切换为本地双人将保留棋盘和棋谱。</p>',
    '改为双人',makeLocal,'返回对局')
  for (const side of [BLACK,WHITE]) {
    const source = game.players[side]?.source
    if (typeof source === 'string') $('source-'+side).textContent = source
  }
}
