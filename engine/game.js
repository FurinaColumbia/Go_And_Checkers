import { SIZE, NEIGHBORS, STEPS, JUMPS, ACTIONS, PASS, STOP, isPoint } from './board.js'

export const EMPTY = 0
export const BLACK = 1
export const WHITE = 2
export const DEFAULT_LIMIT = 300
export const MAX_LIMIT = 1000
export const other = color => 3 - color
const freeze = Object.freeze

// Each search visits one connected component. Multiple contacts with the
// same empty point count once, including in triangular formations.
function flood(board, start, seen) {
  const color = board[start]
  const members = [start]
  const boundary = new Set()
  seen[start] = 1
  for (let pos = 0; pos < members.length; pos++) {
    for (const n of NEIGHBORS[members[pos]]) {
      if (board[n] !== color) boundary.add(n)
      else if (!seen[n]) {
        seen[n] = 1
        members.push(n)
      }
    }
  }
  return { members, boundary }
}

export function groupAt(board, start) {
  if (!isPoint(start) || !board[start]) return null
  const { members, boundary } = flood(board, start, new Uint8Array(SIZE))
  return { color: board[start], members, liberties: [...boundary].filter(i => board[i] === EMPTY) }
}

// Fast path for the many obviously live groups during legal-action searches.
// A failed search has visited the entire group. Only those groups are removed.
function hasLiberty(board, start, seen, members) {
  const color = board[start]
  members.push(start)
  seen[start] = 1
  for (let i = 0; i < members.length; i++) {
    for (const n of NEIGHBORS[members[i]]) {
      if (board[n] === EMPTY) return true
      if (board[n] === color && !seen[n]) {
        seen[n] = 1
        members.push(n)
      }
    }
  }
  return false
}

export function createGame({ maxTurns = DEFAULT_LIMIT } = {}) {
  return createPosition(Array(SIZE).fill(EMPTY), { maxTurns })
}

// Entry point for isolated rule tests and training scenarios.
// A custom setup starts its own history and is not a saved match.
export function createPosition(cells, { toPlay = BLACK, maxTurns = DEFAULT_LIMIT } = {}) {
  if (!Number.isInteger(maxTurns) || maxTurns < 2 || maxTurns > MAX_LIMIT) throw new RangeError('BAD_LIMIT')
  if (toPlay !== BLACK && toPlay !== WHITE) throw new RangeError('BAD_PLAYER')
  const board = Array.from(cells)
  if (board.length !== SIZE || board.some(c => c !== EMPTY && c !== BLACK && c !== WHITE)) {
    throw new RangeError('BAD_BOARD')
  }
  const seen = new Uint8Array(SIZE)
  for (let i = 0; i < SIZE; i++) {
    if (board[i] && !seen[i]) {
      const group = flood(board, i, seen)
      if (![...group.boundary].some(n => board[n] === EMPTY)) throw new RangeError('DEAD_GROUP')
    }
  }
  return freeze({
    board: freeze(board), toPlay, maxTurns, turn: 0, passStreak: 0,
    captures: freeze([0, 0, 0]), history: freeze([board.join('')]),
    chain: null, last: null, terminal: null
  })
}

// All legality checks, both in search and in interactive play, go through here.
// Returns an error code or an object containing the fully settled board.
function assess(s, id) {
  if (s.terminal) return 'GAME_OVER'
  const a = Number.isInteger(id) && ACTIONS[id]
  if (!a) return 'UNKNOWN_ACTION'
  if (id === STOP) return s.chain ? {} : 'NO_CHAIN'
  if (s.chain && (a.type !== 'jump' || a.from !== s.chain.at(-1))) return 'CHAIN_ONLY'
  if (id === PASS) return {}
  if (a.from >= 0 && s.board[a.from] !== s.toPlay) return 'NOT_YOURS'
  if (s.board[a.to]) return 'OCCUPIED'
  if (a.type === 'jump') {
    if (!s.board[a.via]) return 'NO_BRIDGE'
    if (s.chain?.includes(a.to)) return 'REVISIT'
  }
  const board = s.board.slice()
  if (a.from >= 0) board[a.from] = EMPTY
  board[a.to] = s.toPlay
  const opponent = other(s.toPlay)
  const captured = []
  // The departure point is already empty, so any component split off there
  // has a liberty. Only groups touching the arrival point can lose a liberty.
  for (const n of NEIGHBORS[a.to]) {
    if (board[n] !== opponent || captured.includes(n)) continue
    const members = []
    if (!hasLiberty(board, n, new Uint8Array(SIZE), members)) captured.push(...members)
  }
  for (const n of captured) board[n] = EMPTY
  if (!captured.length && !NEIGHBORS[a.to].some(i => !board[i]) &&
      !hasLiberty(board, a.to, new Uint8Array(SIZE), [])) return 'SUICIDE'
  const key = board.join('')
  if (s.history.includes(key)) return 'REPETITION'
  return { board, captured, key }
}

export function illegalReason(state, id) {
  const result = assess(state, id)
  return typeof result === 'string' ? result : null
}

export function legalActions(state) {
  if (state.terminal) return []
  if (state.chain) {
    const options = JUMPS[state.chain.at(-1)].filter(i => !illegalReason(state, i))
    options.push(STOP)
    return options
  }
  const options = []
  for (let i = 0; i < SIZE; i++) {
    if (state.board[i] === EMPTY) {
      if (!illegalReason(state, i)) options.push(i)
    } else if (state.board[i] === state.toPlay) {
      for (const id of STEPS[i]) if (!illegalReason(state, id)) options.push(id)
      for (const id of JUMPS[i]) if (!illegalReason(state, id)) options.push(id)
    }
  }
  options.push(PASS)
  return options
}

function finish(s, type, path, captured, board, key) {
  const turn = s.turn + 1
  const passStreak = type === 'pass' ? s.passStreak + 1 : 0
  const captures = s.captures.slice()
  captures[s.toPlay] += captured.length
  return freeze({
    board: freeze(board), toPlay: other(s.toPlay), maxTurns: s.maxTurns, turn, passStreak,
    captures: freeze(captures), history: freeze([...s.history, key]), chain: null,
    last: freeze({ number: turn, player: s.toPlay, type, path: freeze(path), captured: freeze(captured) }),
    terminal: passStreak === 2 ? 'passes' : turn >= s.maxTurns ? 'limit' : null
  })
}

export function play(state, id) {
  const result = assess(state, id)
  if (typeof result === 'string') throw new RangeError(result)
  if (id === PASS) return finish(state, 'pass', [], [], state.board, state.history.at(-1))
  if (id === STOP) return finish(state, 'jump', state.chain, [], state.board, state.board.join(''))
  const { board, captured, key } = result
  const a = ACTIONS[id]
  const path = a.type === 'place' ? [a.to] : [...(state.chain ?? [a.from]), a.to]
  if (a.type === 'jump' && captured.length === 0) {
    const mid = freeze({ ...state, board: freeze(board), chain: freeze(path), passStreak: 0 })
    if (JUMPS[a.to].some(next => !illegalReason(mid, next))) return mid
  }
  return finish(state, a.type, path, captured, board, key)
}

export function score(board) {
  const stones = [0, 0, 0]
  const territory = [0, 0, 0]
  const owner = Array(SIZE).fill(EMPTY)
  const seen = new Uint8Array(SIZE)
  for (let i = 0; i < SIZE; i++) {
    if (board[i]) {
      stones[board[i]]++
      continue
    }
    if (seen[i]) continue
    const { members, boundary } = flood(board, i, seen)
    const colors = new Set([...boundary].map(n => board[n]))
    const color = colors.size === 1 ? colors.values().next().value : EMPTY
    territory[color] += members.length
    for (const n of members) owner[n] = color
  }
  const total = [0, stones[BLACK] + territory[BLACK], stones[WHITE] + territory[WHITE]]
  const margin = Math.abs(total[BLACK] - total[WHITE])
  const winner = margin === 0 ? EMPTY : total[BLACK] > total[WHITE] ? BLACK : WHITE
  return { stones, territory, owner, total, neutral: territory[EMPTY], margin, winner }
}
