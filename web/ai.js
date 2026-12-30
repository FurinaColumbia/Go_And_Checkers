// Browser adapter. A single request covers exactly one turn, including every hop.
// Both ends replay the complete legal history. No network code lives in the game engine.
import { advance, undo, BLACK, WHITE, SIZE, RECORD_FORMAT, RESCUE_FORMAT } from '../engine/index.js'

export const tiers = ['Luna','Terra','Sol','Astra']
export const levelNames = {fast:'快速',standard:'标准',deep:'深度',extreme:'极限'}
export const modes = {local:'本地双人',play:'人机对战',watch:'AI 观战'}
export const local = Object.freeze({mode:'local', human:null, players:[null,null,null], level:'standard'})
export const hosted = location.protocol === 'http:' || location.protocol === 'https:'
export const activeModel = (game, side) => game.players[side]
export const currentOpponent = game => game.players[BLACK] ?? game.players[WHITE]

export function makeSession(mode, level, human, black, white) {
  if (mode === 'local') return local
  const players = [null,black,white]
  if (mode === 'play') players[human] = null
  return { mode, level, human:mode === 'play' ? human : null, players }
}

export function fromSave(data) {
  if (!hosted || !data || !['play','watch'].includes(data.mode) ||
      typeof data.level !== 'string' || !Object.hasOwn(levelNames,data.level) || !Array.isArray(data.players) ||
      (data.mode === 'play' && ![BLACK,WHITE].includes(data.human))) return local
  const session = makeSession(data.mode,data.level,data.human,data.players[BLACK],data.players[WHITE])
  for (const c of [BLACK,WHITE]) {
    if (c !== session.human && !validModel(session.players[c])) return local
  }
  return session
}

function validModel(m) {
  return tiers.includes(m?.tier) && Number.isSafeInteger(m.step) && m.step >= 0 &&
    typeof m.sha256 === 'string' && /^[a-f0-9]{64}$/i.test(m.sha256) &&
    Number.isSafeInteger(m.parameters) && m.parameters > 0 && typeof m.experimental === 'boolean'
}

export function changed(game, catalog) {
  return game.players.some(m => m && (m.sha256 !== catalog?.models[m.tier]?.sha256 || m.step !== catalog?.models[m.tier]?.step))
}

export function rebind(game, catalog) {
  const pair = game.players.slice(1).map(m => m ? catalog.models[m.tier] : null)
  return makeSession(game.mode,game.level,game.human,...pair)
}

export function beforeHumanMove(match, game) {
  // Undo the declaration itself, even before the first stone. In particular,
  // an AI resignation must not take the human's preceding move back with it.
  if (match.resigned) return undo(match)
  if (!match.actions.length) return null
  let target = undo(match)
  if (game.mode === 'play' && target.state.toPlay !== game.human) {
    if (!target.actions.length) return null // White cannot undo Black's automatic opening.
    target = undo(target)
  }
  return target
}

class ServiceError extends Error {}
async function api(path, options, timeout) {
  const signal = AbortSignal.timeout(timeout)
  if (options.signal) {
    const controller = new AbortController()
    const stop = () => controller.abort()
    signal.addEventListener('abort',stop,{once:true})
    options.signal.addEventListener('abort',stop,{once:true})
    options.signal = controller.signal
  } else options.signal = signal
  try {
    const result = await fetch(path,{...options,cache:'no-store',redirect:'error',mode:'same-origin'})
    if (result.status === 409) throw new ServiceError('模型版本已变化，请重新核对。')
    if (result.status === 429 || result.status === 503) throw new ServiceError('本机 AI 忙碌，请稍后重试。')
    if (result.status === 408 || result.status === 504) throw new ServiceError('思考超时，请重试或选择更快的档位。')
    if (!result.ok) throw new ServiceError('本机 AI 暂时无法处理，请重试。')
    return await result.json()
  } catch (error) {
    if (error instanceof ServiceError) throw error
    throw new ServiceError(signal.aborted ? '请求超时，请重试。' : '连接中断，请启动「吃棋人机.cmd」。')
  }
}

export async function getCatalog(signal) {
  const result = await api('/api/models',{signal},15000)
  if (!Array.isArray(result?.models) || result.models.length !== tiers.length ||
      !result.models.every(validModel) || !tiers.every(t => result.models.some(m => m.tier === t)) ||
      !Object.keys(levelNames).every(k => Number.isSafeInteger(result.levels?.[k]) && result.levels[k] > 0)) {
    throw new ServiceError('本机模型信息不完整，请刷新。')
  }
  const variant = result.kind === 'candidates' ? '候选' : result.kind === 'initial' ? '初始' : ''
  return {models:Object.fromEntries(result.models.map(m => [m.tier,m])), levels:result.levels, variant,
          device:result.device === 'cuda' ? 'GPU' : 'CPU'}
}

// Commit only after checking the entire suffix. Even a legal first hop cannot
// escape into the live game if a later hop or the model identity is wrong.
export function replayTurn(match, result, model, simulations) {
  const input = match.state
  const error = () => new ServiceError('AI 返回的走法未通过校验，棋局已保留。')
  if (result?.tier !== model.tier || result.step !== model.step || result.sha256 !== model.sha256 ||
      result.simulations !== simulations || !Array.isArray(result.actions) ||
      !result.actions.length || result.actions.length > SIZE) throw error()
  let next = match
  for (const id of result.actions) {
    if (next.state.terminal || input.turn !== next.state.turn) throw error()
    try { next = advance(next,id) } catch { throw error() }
  }
  if (next.state.chain || input.turn + 1 !== next.state.turn) throw error()
  return next
}

export async function requestTurn(match, model, level, catalog, signal) {
  const format = match.rules === 'rescue' ? RESCUE_FORMAT : RECORD_FORMAT
  const record = {format,maxTurns:match.state.maxTurns,actions:match.actions}
  const result = await api('/api/move',{
    method:'POST',headers:{'Content-Type':'application/json'}, signal,
    body:JSON.stringify({tier:model.tier,level,record,sha256:model.sha256})
  },55000)
  const next = replayTurn(match,result,model,catalog.levels[level])
  const ms = Number.isFinite(result.elapsedMs) ? Math.max(0,result.elapsedMs) : null
  return { next, actions:result.actions, ms, assessment:result.assessment }
}
