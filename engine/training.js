import { ACTION_COUNT, SIZE } from './board.js'
import { legalActions, score } from './game.js'

export function legalMask(state) {
  const mask = new Uint8Array(ACTION_COUNT)
  for (const id of legalActions(state)) mask[id] = 1
  return mask
}

// Int8 planes in point order. Keep the full state for branching and superko.
export function observe(state) {
  const cells = Int8Array.from(state.board, c => c === 0 ? 0 : c === state.toPlay ? 1 : -1)
  const visited = new Uint8Array(SIZE)
  if (state.chain) for (const p of state.chain) visited[p] = 1
  return {
    cells, visited, jumpFrom: state.chain?.at(-1) ?? -1, toPlay: state.toPlay,
    passStreak: state.passStreak, turnsLeft: state.maxTurns - state.turn,
    mask: legalMask(state), terminal: state.terminal !== null
  }
}

// Rewards are from the requested player's perspective, including during
// a chain where the same player makes multiple consecutive decisions.
export function reward(state, player) {
  if (player !== 1 && player !== 2) throw new RangeError('BAD_PLAYER')
  if (!state.terminal) return 0
  const { winner } = score(state.board)
  return winner === 0 ? 0 : winner === player ? 1 : -1
}
