// Enumerate replies to placements that tighten a large two-liberty group.
// Unknown (proof budget exceeded) never counts as a rescue or a mistake.
import {readFileSync} from 'node:fs'
import {createGame,play,NEIGHBORS,PASS,illegalReason} from '../../engine/index.js'
import {choices,inspect} from '../environment.js'
import {capturePoint,attackPoint} from '../m4/tactics.js'
import {signature} from './lessons.js'

export function escapes(s,budget=320){
  function check(pos){
    const ids=choices(pos)
    for(let i=ids.length-1;i>=0;i--){
      if(--budget<0)return null
      const next=play(pos,ids[i])
      const works=next.chain?check(next):capturePoint(next)<0
      if(works===null || works)return works
    }
    return false
  }
  return check(s)
}

export function probe(s){
  const info=inspect(s)
  if(capturePoint(s,12,info)!==-1)return -2
  const seen=new Set()
  let incomplete=false
  for(let p=0;p<121;p++){
    const h=info.head[p]
    if(h<0 || s.board[p]===s.toPlay || info.size[h]<12 || info.libs[h]!==2)continue
    for(const q of NEIGHBORS[p]){
      if(s.board[q] || seen.has(q))continue
      seen.add(q)
      if(illegalReason(s,q))continue
      const reply=escapes(play(s,q))
      if(reply===false)return q
      if(reply===null)incomplete=true
    }
  }
  return incomplete?-2:-1
}

export function pair(s){
  if(s.terminal || s.passStreak || s.turn+4>s.maxTurns)return
  const memo=new Map(),good=[],bad=[],witness=[]
  for(const a of choices(s)){
    if(a===PASS)continue
    const n=play(s,a)
    if(n.chain || n.terminal)continue
    const key=n.history.at(-1)
    if(!memo.has(key))memo.set(key,probe(n))
    const result=memo.get(key)
    if(result===-1)good.push(a)
    if(result>=0){bad.push(a);witness.push(result)}
  }
  if(good.length && bad.length)return {good,bad,witness}
}

function mine(g){
  let s=createGame()
  const events=new Set(),trace=[],suspect=[]
  for(const [n,id] of g.actions.entries()){
    if(!s.chain)trace.push({s,n})
    trace.at(-1).last={s,n}
    const t=play(s,id)
    if(!t.chain && t.last.captured.length>=12 && trace.length>=4)events.add(trace.length-4)
    if(!s.chain && n>=g.offset && s.turn>=60 && s.turn<=296 && !s.passStreak){
      const info=inspect(s)
      if(s.board.some((v,i)=>v===s.toPlay&&info.size[i]>=12&&info.libs[i]===2)
         && attackPoint(play(s,PASS))!==-1)suspect.push(trace.length-1)
    }
    s=t
  }
  if(!s.terminal)throw new Error('Truncated training record')
  const out=[]
  for(const i of new Set([...events,...suspect.slice(0,3)])){
    const r=trace[i]
    if(r.n<g.offset || r.s.turn+4>300 || r.s.passStreak)continue
    for(const {s,n} of r.s===r.last.s?[r]:[r,r.last]){
      const labels=pair(s)
      if(labels)out.push({n,turn:s.turn,side:s.toPlay,key:signature(s),...labels,actual:g.actions[n],
                          event:events.has(i),full:true})
    }
  }
  return {source:g.source,game:g.game,out}
}
if(process.argv[2]==='pairs'){
  console.log(JSON.stringify(JSON.parse(readFileSync(0,'utf8')).map(mine)))
}
