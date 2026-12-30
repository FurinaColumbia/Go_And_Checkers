// Replay from the source games with the actual game engine. A bad jump must
// still lose after every continuation, even when simply stopping is legal.
import {readFileSync} from 'node:fs'
import {play,legalActions,STOP,PASS} from '../../engine/index.js'
import {replay,encode,inspect} from '../environment.js'
import {capturePoint,margin} from '../m4/tactics.js'
import {signature} from './lessons.js'
import {checkStart} from '../m4/starts.js'
import {createHash} from 'node:crypto'
const batch=JSON.parse(readFileSync(0,'utf8'))
const stats={save:0,white:0,rally:0,good:0,bad:0,completions:0,starts:0,labels:0}
function canRescue(t){
  if(t.terminal)throw new Error('No reply')
  if(!t.chain)return capturePoint(t)<0
  return legalActions(t).reverse().some(a=>canRescue(play(t,a)))
}
function proveLoss(t){
  if(t.chain){
    for(const a of legalActions(t))proveLoss(play(t,a))
    return
  }
  if(t.terminal || capturePoint(t)<0)throw new Error('Counterexample refuted')
  stats.completions++
}
const h=createHash('sha256')
for(const {game,rows,start} of batch){
  if(start){
    if(start.offset<game.offset+6 || start.offset!==start.actions.length ||
       start.actions.some((a,i)=>game.actions[i]!==a))throw new Error('Start mismatch')
    checkStart(replay(start.actions,300),start)
    stats.starts++
  }
  if(!rows.length)continue
  const end=replay(game.actions,300)
  if(!end.terminal)throw new Error('Source truncated')
  for(const q of rows){
    if(q.n!==q.actions.length || q.n<game.offset || q.actual!==game.actions[q.n] ||
       q.actions.some((a,i)=>game.actions[i]!==a))throw new Error('Record mismatch')
    const s=replay(q.actions,300)
    if(signature(s)!==q.key || s.toPlay!==q.side || s.turn!==q.turn)throw new Error('Wrong position')
    const obs=encode(s)
    h.update(Buffer.from(Float32Array.from(obs.planes.flatMap(p=>Array.from(p))).buffer))
    h.update(Buffer.from(obs.mask))
    if(q.kind==='save'){
      if(!q.bad.length || !q.good.length || q.bad.length!==q.witness.length)throw new Error('Empty group')
      for(const id of q.good){
        if(id===PASS || !canRescue(play(s,id)))throw new Error('No rescue')
        stats.good++
      }
      for(const [i,id] of q.bad.entries()){
        const n=play(s,id)
        const t=n.chain?play(n,STOP):n
        if(q.witness[i]>=121 || play(t,q.witness[i]).last.captured.length<12)throw new Error('Wrong capture')
        proveLoss(n)
        stats.bad++
      }
    }else{
      if(s.chain || s.passStreak || s.turn<60 || q.actual===PASS || q.win!==margin(end,q.side) || q.win<=0 ||
         margin(s)!==q.diff)throw new Error('Not a winning example')
      let t=s
      for(let j=q.n;t.turn<s.turn+16;j++){
        t=play(t,game.actions[j])
        if(!t.chain && t.turn===s.turn+1 && capturePoint(t)>=0)throw new Error('Unsafe exit')
      }
      if(q.later!==margin(t,q.side) || q.later-q.diff!==q.delta)throw new Error('Incorrect margin')
      if(q.kind==='white' && (q.side!==2 || q.turn>=180 || q.delta<3))throw new Error('Invalid white case')
      if(q.kind==='rally' && (q.diff>-5 || q.diff< -30 || q.turn>=250 || q.delta<6 || q.later<0))
        throw new Error('Invalid comeback')
    }
    stats[q.kind]++
    stats.labels++
  }
}
console.log(JSON.stringify({stats,hash:h.digest('hex')}))
