import { createGame, play, legalActions, score, BLACK, WHITE } from '../engine/index.js'

// Reproducible uniform random play, for smoke tests only.
const games = Number(process.argv[2] ?? 5)
let seed = Number(process.argv[3] ?? 42) >>> 0
if (!Number.isSafeInteger(games) || games < 1) throw new RangeError('Invalid game count')
const random = () => (seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0) / 4294967296
for (let game = 1; game <= games; game++) {
  let s = createGame()
  let decisions = 0
  while (!s.terminal) {
    const ids = legalActions(s)
    s = play(s, ids[Math.floor(random() * ids.length)])
    decisions++
  }
  const result = score(s.board)
  console.log(JSON.stringify({
    game, turns: s.turn, decisions, reason: s.terminal,
    black: result.total[BLACK], white: result.total[WHITE], neutral: result.neutral,
    captured: s.captures[BLACK] + s.captures[WHITE]
  }))
}
