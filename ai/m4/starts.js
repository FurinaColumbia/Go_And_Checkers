// The prefix is real rule history, never a training trajectory with synthetic visits.
import { readFileSync } from 'node:fs'
import { createGame, play, other, score } from '../../engine/index.js'

export function deficit(s) {
  const a=score(s.board)
  return a.total[other(s.toPlay)]-a.total[s.toPlay]
}

export function checkStart(s,start) {
  if (s.chain || s.terminal || s.passStreak || s.turn!==start.turn ||
      s.toPlay!==start.side || deficit(s)!==start.behind ||
      start.behind<5 || start.behind>25) throw new Error('Invalid disadvantage position')
}

export function emptyTrace() {
  return {roots:0,short:0,full:0,deeper:0,peak:0,shortPeak:0}
}

// Count turn changes along the actual PUCT path. Extra hops in the same turn
// do not count as the next player's reply. Tracing never changes selection.
export function traceSearch(tree,trace,priorBudget) {
  const backup=tree.backup
  let short=0,full=0
  tree.backup=function(player,value) {
    full=Math.max(full,this.path.at(-1).state.turn-this.state.turn)
    backup.call(this,player,value)
    if (this.root.visits===priorBudget) short=full
    if (this.root.visits===this.simulations) {
      trace.roots++
      trace.short+=short
      trace.full+=full
      trace.peak=Math.max(trace.peak,full)
      trace.shortPeak=Math.max(trace.shortPeak,short)
      if (full>short) trace.deeper++
    }
  }
}

if (process.argv[2]==='mine') {
  const {records,maxTurns}=JSON.parse(readFileSync(0,'utf8'))
  const candidates=[]
  for (const {id,actions} of records) {
    let s=createGame({maxTurns})
    for (const [i,a] of actions.entries()) {
      if (s.turn>=180) break
      if (s.turn>=100 && !s.chain && !s.passStreak) {
        const behind=deficit(s)
        if (behind>=5 && behind<=25) candidates.push([id,i,s.turn,s.toPlay,behind])
      }
      s=play(s,a)
    }
  }
  console.log(JSON.stringify(candidates))
}
