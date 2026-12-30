import { PASS, STOP, play, score, other } from '../../engine/index.js'
import { EndgameTree, endgame } from './search.js'
import { exposed } from './defense.js'
import { biasClosing, closingTargets } from './closing.js'
import { attackPoint, capturePoint } from './tactics.js'
import { inspect, randomStream } from '../environment.js'

export function seats(cfg, id) {
  const offset=id-cfg.practice.start
  if (offset<0) throw new Error('Bad practice game ID')
  if (offset%(cfg.closing?8:4)<2) return {teacher:0,student:0}
  const plan=cfg.practice.schedule
  return {teacher:plan[Math.floor(offset/cfg.actors)%plan.length],student:1+offset%2}
}

function margin(board, side) {
  const {total}=score(board)
  return total[side]-total[other(side)]
}

// A first pass is suspect only if there is a specific, safe placement
// increasing the current player's area margin. Do not change the rules.
export function gainMove(s, ids, threshold=20) {
  if (s.terminal || s.chain || s.passStreak || s.turn+1>=s.maxTurns || !ids.includes(PASS)) return -1
  if (endgame(s,ids).proven) return -1
  const before=margin(s.board,s.toPlay)
  for (const a of ids) {
    if (a>=121) continue
    const next=play(s,a)
    if (margin(next.board,s.toPlay)>before && !exposed(next,threshold)) return a
  }
  return -1
}

// Distinguish a jump in progress from a committed move. A partial hop
// counts as a known safe alternative only if stopping there is safe.
export function classify(s, ids, threshold=20) {
  const risky=[],safe=[],unresolved=[]
  let ours=0
  for (const c of s.board) ours+=Number(c===s.toPlay)
  const gain=gainMove(s,ids,threshold)
  for (const id of ids) {
    if (id===PASS) continue
    if (ours+1<threshold) { safe.push(id); continue }
    const next=play(s,id)
    if (next.chain) {
      if (exposed(play(next,STOP),threshold)) unresolved.push(id)
      else safe.push(id)
    } else if (exposed(next,threshold)) risky.push(id)
    else safe.push(id)
  }
  return {safe,risky,unresolved,gain}
}

export class PracticeTree extends EndgameTree {
  constructor(state,config,...args) {
    super(state,config,...args)
    this.closing=Boolean(config.closing)
    this.recovery=config.recovery
    if (this.recovery && seats(config,args[0]).teacher && state.turn>=this.recovery.opening) {
      // Historical players act greedily throughout. Keep random openings
      // and occasional exploratory turns, but collect more competitive games.
      this.evaluation=randomStream(config.seed,args[0],state.turn)()>=this.recovery.explore
    }
  }
  inputs() {
    const planes=super.inputs()
    const n=this.pending
    if (n!==this.root || n.proven || n.ids.length<2) return planes
    if (this.closing) n.closing=closingTargets(n.state,n.ids)
    const {safe,risky,unresolved,gain}=classify(n.state,n.ids)
    // Keep the full set if all alternatives are unsafe or unresolved.
    // A jump may still escape via another hop, so don't forbid it.
    if (safe.length && (risky.length || gain!==-1)) {
      const keep=new Set([...safe,...unresolved])
      n.ids=n.ids.filter(id=>keep.has(id) || (id===PASS && gain===-1))
    }
    return planes
  }
  expand(logits,value) {
    const n=this.pending
    let policy=biasClosing(logits,n.closing)
    if (this.recovery && n===this.root && !n.proven && n.ids.length>1 && n.state.turn>=60) {
      const limit=this.recovery.minimum
      const top=n.ids.slice().sort((a,b)=>policy[b]-policy[a]).slice(0,6)
      for (const id of top) {
        if (id===PASS) continue
        const t=play(n.state,id)
        if (t.chain || t.terminal) continue
        const info=inspect(t)
        if (capturePoint(t,limit,info)>=0 || attackPoint(t,limit,info)>=0) {
          if (policy===logits) policy=policy.slice()
          policy[id]-=3
        }
      }
    }
    super.expand(policy,value)
  }
}
