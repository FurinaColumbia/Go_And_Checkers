import {performance} from 'node:perf_hooks'
import assert from 'node:assert/strict'
import {createGame,play,legalActions} from '../engine/index.js'
import {choices,randomStream} from '../ai/environment.js'

// Compare identical positions, with warm-up and alternating method order.
const states=[]
for (let n=0;n<2;n++) {
  let s=createGame()
  const rng=randomStream(20261229,n)
  while (!s.terminal) {
    const ids=legalActions(s)
    assert.deepEqual(choices(s),ids)
    states.push(s)
    s=play(s,ids[Math.floor(rng()*ids.length)])
  }
}
const times=new Map([[legalActions,[]],[choices,[]]])
for (let n=0;n<6;n++) {
  for (const fn of (n%2 ? [choices,legalActions] : [legalActions,choices])) {
    const start=performance.now()
    for (const s of states) fn(s)
    if (n!==0) times.get(fn).push(performance.now()-start)
  }
}
const rate=fn=>Math.round(states.length*1000/times.get(fn).sort((a,b)=>a-b)[2])
console.log(JSON.stringify({
  states:states.length,medianOf:5,unit:'legal sets per second, single thread',
  reference:rate(legalActions),optimized:rate(choices),ratio:Math.round(100*rate(choices)/rate(legalActions))/100
},null,2))
