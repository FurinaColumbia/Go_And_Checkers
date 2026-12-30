// Headless adapter. The game's play() is the only state transition, including
// inside tree search. Fast move enumeration avoids building 100+ unused boards.
import {
  ACTIONS, ACTION_COUNT, SIZE, PASS, STOP, STEPS, JUMPS, NEIGHBORS,
  BLACK, WHITE, other, moveId, illegalReason, play, createGame, score
} from '../engine/index.js'

// Build a group index once per position. Heads and member indices fit in a byte.
export function inspect(s) {
  const b = s.board
  const head = new Int16Array(SIZE).fill(-1)
  const size = new Uint8Array(SIZE)
  const libs = new Uint8Array(SIZE)
  const last = new Int16Array(SIZE).fill(-1)
  const empty = new Uint8Array(SIZE)
  const take = new Uint8Array(SIZE)
  const save = new Uint8Array(SIZE)
  const queue = new Uint8Array(SIZE)
  const touched = new Int16Array(SIZE).fill(-1)
  for (let i = 0; i < SIZE; i++) {
    const color = b[i]
    if (!color) {
      for (const n of NEIGHBORS[i]) if (!b[n]) empty[i]++
      continue
    }
    if (head[i] >= 0) continue
    queue[0] = head[i] = i
    let length = 1
    for (let k = 0; k < length; k++) {
      for (const n of NEIGHBORS[queue[k]]) {
        if (b[n] === color && head[n] < 0) {
          head[n] = i
          queue[length++] = n
        } else if (!b[n] && touched[n] !== i) {
          touched[n] = i
          libs[i]++
          last[i] = n
        }
      }
    }
    size[i] = length
    if (libs[i] === 1) {
      const points = color === s.toPlay ? save : take
      points[last[i]] += length
    }
  }
  return {head, size, libs, last, empty, take, save}
}

// A non-capturing action changes exactly one empty point to our color, and
// optionally vacates one of our stones. Most prior boards differ much earlier.
function repeatedMoves(s) {
  const forbidden = new Set()
  const key = s.board.join('')
  const ours = 48 + s.toPlay
  outer: for (const prior of s.history) {
    if (prior === key) continue
    let from = -1, to = -1
    for (let k=0; k<SIZE; k++) {
      const a = key.charCodeAt(k), b = prior.charCodeAt(k)
      if (a === b) continue
      if (a === 48 && b === ours && to < 0) to = k
      else if (a === ours && b === 48 && from < 0) from = k
      else continue outer
    }
    if (to >= 0) forbidden.add(from < 0 ? to : moveId(from, to))
  }
  return forbidden
}

export function choices(s, info) {
  if (s.terminal) return []
  if (s.chain) {
    const options = JUMPS[s.chain.at(-1)].filter(id => !illegalReason(s,id))
    options.push(STOP)
    return options
  }
  info ??= inspect(s)
  const repeat = repeatedMoves(s)
  const ids = []
  const add = (id,to) => {
    // An already empty neighbor guarantees a liberty. Departing a stone
    // can only add liberties to enemies. Delegate every possible capture
    // and every surrounded landing to the reference rules.
    if (info.take[to] || !info.empty[to]) {
      if (!illegalReason(s,id)) ids.push(id)
    } else if (!repeat.has(id)) ids.push(id)
  }
  for (let k=0; k<SIZE; k++) {
    if (!s.board[k]) add(k,k)
    else if (s.board[k] === s.toPlay) {
      for (const id of STEPS[k]) {
        const {to} = ACTIONS[id]
        if (!s.board[to]) add(id,to)
      }
      for (const id of JUMPS[k]) {
        const {to,via} = ACTIONS[id]
        if (!s.board[to] && s.board[via]) add(id,to)
      }
    }
  }
  ids.push(PASS)
  return ids
}

export function replay(actions, maxTurns) {
  let s = createGame({maxTurns})
  for (const id of actions) s = play(s,id)
  return s
}

// Each decision has its own random stream. Rescheduling workers or redoing
// an interrupted search never alters the randomness of later decisions.
export function randomStream(seed, index = 0, decision = 0) {
  let x = ((seed >>> 0) ^ Math.imul(index+1,0x85ebca6b) ^ Math.imul(decision+1,0xc2b2ae35)) >>> 0
  return () => {
    x = (x + 0x6d2b79f5) | 0
    let t = Math.imul(x ^ (x >>> 15), x | 1)
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61)
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296
  }
}

export const CHANNELS = Object.freeze([
  'self','opponent','empty','selfLiberties','opponentLiberties','selfSize','opponentSize',
  'legalPlacement','lastFrom','lastTo','jumpFrom','visited','remaining','previousPass'
])

export function encode(s) {
  const info = inspect(s)
  const legal = choices(s,info)
  const mask = new Uint8Array(ACTION_COUNT)
  for (const id of legal) mask[id] = 1
  const planes = CHANNELS.map(() => new Float32Array(SIZE))
  for (let i=0; i<SIZE; i++) {
    const color = s.board[i]
    const side = color === s.toPlay ? 0 : 1
    planes[color ? side : 2][i] = 1
    if (color) {
      planes[3+side][i] = Math.min(info.libs[info.head[i]],12)/12
      planes[5+side][i] = info.size[info.head[i]]/SIZE
    }
    planes[7][i] = mask[i]
  }
  if (s.last?.path.length) {
    if (s.last.path.length > 1) planes[8][s.last.path[0]] = 1
    planes[9][s.last.path.at(-1)] = 1
  }
  if (s.chain) {
    planes[10][s.chain.at(-1)] = 1
    for (const i of s.chain) planes[11][i] = 1
  }
  planes[12].fill((s.maxTurns-s.turn)/s.maxTurns)
  planes[13].fill(Number(s.passStreak>0))
  return { planes, mask, legal, toPlay:s.toPlay, turn:s.turn, maxTurns:s.maxTurns, terminal:s.terminal }
}

export function targets(final, player) {
  if (!final.terminal) throw new RangeError('NOT_TERMINAL')
  if (player !== BLACK && player !== WHITE) throw new RangeError('BAD_PLAYER')
  const result = score(final.board)
  const sign = c => !c ? 0 : c === player ? 1 : -1
  return {
    value:sign(result.winner),
    margin:result.total[player]-result.total[other(player)],
    ownership:Int8Array.from(result.owner,(owner,i)=>sign(final.board[i] || owner))
  }
}
