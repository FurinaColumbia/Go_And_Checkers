import { PASS, play, reward, score, other } from '../../engine/index.js'
import { choices } from '../environment.js'
import { Tree } from '../m3/search.js'

// Narrow the search, never the legal action mask stored for training.
// If we pass while behind the opponent can simply pass and collect the win.
export function endgame(state, ids) {
  if (state.chain || state.terminal || ids.length === 1) return {ids}
  const player = state.toPlay
  const winner = score(state.board).winner
  if (winner === player) {
    if (state.passStreak || state.turn + 1 === state.maxTurns) {
      const end = play(state, PASS)
      if (end.terminal && reward(end, player) === 1)
        return {ids:[PASS], proven:true, reason:state.passStreak ? 'reply' : 'limit'}
    } else if (!state.board.includes(other(player))) {
      // A first pass is safe here only when the reply is forced. A bare
      // board with just one colour can otherwise still be invaded.
      const next = play(state, PASS)
      if (choices(next).length === 1 && reward(play(next, PASS), player) === 1)
        return {ids:[PASS], proven:true, reason:'forced'}
    }
  }
  if (winner && winner !== player) return {ids:ids.filter(id => id !== PASS)}
  return {ids}
}

// A certified completion is worth +1 even at a leaf. Reuse normal PUCT
// selection/backup so visit targets and jump-turn signs remain consistent.
export class EndgameTree extends Tree {
  inputs() {
    const input = super.inputs()
    const node = this.pending
    Object.assign(node, endgame(node.state, node.ids))
    return input
  }
  expand(logits, value) {
    super.expand(logits, this.pending.proven ? 1 : value)
  }
}
