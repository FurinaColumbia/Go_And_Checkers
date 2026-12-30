import { SIZE } from './board.js'
import { createGame, play } from './game.js'

export const RECORD_FORMAT = 'chiqi/1'
const freeze = Object.freeze

// Optional match timeline for humans. The training API can skip it entirely.
export function newMatch(options) {
  const state = createGame(options)
  return freeze({ state, frames: freeze([state]), actions: freeze([]), ends: freeze([0]) })
}

export function advance(match, action) {
  const state = play(match.state, action)
  const actions = freeze([...match.actions, action])
  return freeze({
    state, actions,
    frames: state.chain ? match.frames : freeze([...match.frames, state]),
    ends: state.chain ? match.ends : freeze([...match.ends, actions.length])
  })
}

export function undo(match) {
  // During a jump chain, cancel this entire incomplete turn only.
  const turn = match.state.turn - (match.state.chain ? 0 : 1)
  if (turn < 0) return match
  return freeze({
    state: match.frames[turn],
    frames: freeze(match.frames.slice(0, turn + 1)),
    actions: freeze(match.actions.slice(0, match.ends[turn])),
    ends: freeze(match.ends.slice(0, turn + 1))
  })
}

export function serializeMatch(match) {
  return JSON.stringify({ format: RECORD_FORMAT, maxTurns: match.state.maxTurns, actions: match.actions })
}

export function restoreMatch(text) {
  if (typeof text !== 'string' || text.length > 1_000_000) throw new RangeError('BAD_RECORD')
  const data = JSON.parse(text)
  if (data?.format !== RECORD_FORMAT || !Number.isInteger(data.maxTurns) ||
      !Array.isArray(data.actions) || data.actions.length > data.maxTurns * SIZE) {
    throw new RangeError('BAD_RECORD')
  }
  // Never trust imported board snapshots, scores, or history keys.
  let state = createGame({ maxTurns: data.maxTurns })
  const frames = [state]
  const ends = [0]
  for (const [i, id] of data.actions.entries()) {
    state = play(state, id)
    if (!state.chain) {
      ends.push(i + 1)
      frames.push(state)
    }
  }
  return freeze({ state, frames: freeze(frames), ends: freeze(ends), actions: freeze(data.actions) })
}
