import { PASS, illegalReason, play } from '../../engine/index.js'
import { inspect } from '../environment.js'
import { EndgameTree } from './search.js'

// A cheap tactical test for confirmed placement captures. A player still
// continuing a jump has not given the opponent a turn. A superko-forbidden
// capture must not be treated as a valid reply.
export function exposed(next, threshold=20) {
  if (next.terminal || next.chain) return false
  const take=inspect(next).take
  for (let i=0;i<take.length;i++) {
    if (take[i]>=threshold && !illegalReason(next,i) &&
        play(next,i).last.captured.length>=threshold) return true
  }
  return false
}

export function defensiveMoves(state,ids,threshold=20) {
  if (ids.length<2) return ids
  let ours=0
  for (const p of state.board) ours+=Number(p===state.toPlay)
  if (ours+1<threshold) return ids
  const safe=ids.filter(id=>!exposed(play(state,id),threshold))
  // If every active move looks bad, keep all choices including sacrifices.
  return safe.some(id=>id!==PASS) ? safe : ids
}

// This is a separate, symmetric ablation. It never affects self-play or
// promotion, and the tree below the root is left unchanged.
export class DefensiveTree extends EndgameTree {
  inputs() {
    const planes=super.inputs()
    if (this.pending===this.root && !this.root.proven)
      this.root.ids=defensiveMoves(this.state,this.root.ids)
    return planes
  }
}
