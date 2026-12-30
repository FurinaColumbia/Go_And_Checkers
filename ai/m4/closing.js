// Training-only labels for converting a lead. Never override a certified
// finish, an opponent pass, a terminal turn or a jump in progress.
import { PASS, play, score, other, NEIGHBORS } from '../../engine/index.js'
import { choices } from '../environment.js'
import { exposed } from './defense.js'
import { endgame } from './search.js'

export function closingTargets(s, ids) {
  if (s.terminal || s.chain || s.passStreak || s.turn*2<s.maxTurns ||
      s.turn+1>=s.maxTurns || !ids.includes(PASS) || endgame(s,ids).proven) return null
  const me=s.toPlay,them=other(me),area=score(s.board)
  const margin=area.total[me]-area.total[them]
  if (margin<4) return null
  const preferred=[],safe=[],forced=[]
  let best=-Infinity
  for (const a of ids) {
    if (a>=121) continue
    const t=play(s,a)
    if (exposed(t)) continue
    const after=score(t.board)
    const gain=after.total[me]-after.total[them]-margin
    // If the board is already all ours, reduce invasion space only
    // where the opponent could still land. Never take the last eye.
    if (gain<0 || (!gain && (area.stones[them] || !NEIGHBORS[a].some(p=>!s.board[p])))) continue
    if (!after.stones[them] && choices(t).length===1) forced.push(a)
    const contact=NEIGHBORS[a].some(p=>s.board[p]===them)
    const rank=Math.min(12,gain)+Number(contact)+Math.min(5,t.last.captured.length)
    safe.push(a)
    if (rank>best) { preferred.length=0; best=rank }
    if (rank===best) preferred.push(a)
  }
  if (!safe.length) return null
  return {margin,safe,preferred:forced.length?forced:preferred,forced:forced.length>0}
}

// A small training prior. Do not exclude other legal tactical choices.
export function biasClosing(logits, targets) {
  if (!targets) return logits
  const revised=logits.slice()
  for (const a of targets.safe) revised[a]+=.45
  for (const a of targets.preferred) revised[a]+=targets.forced?6:.65
  revised[PASS]-=3
  return revised
}
