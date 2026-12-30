// Training records only. Keep full prefixes so superko and jump stops are reproducible.
import {readFileSync} from 'node:fs'
import {createGame,play,PASS,STOP} from '../../engine/index.js'
import {choices,inspect} from '../environment.js'
import {capturePoint,margin} from '../m4/tactics.js'
import {signature} from './lessons.js'

// "Bad" requires a legal 12+ placement for the opponent after every
// completion. One escape suffices for "good". Unknown is never a negative.
export function immediate(s,limit=512) {
  if(s.terminal || s.passStreak || s.turn+2>s.maxTurns)return
  const good=[],bad=[],witness=[]
  const cache=new Map()
  function probe(t,budget){
    if(--budget.left<0 || t.terminal)return -2
    if(!t.chain){
      const key=t.history.at(-1)
      if(!cache.has(key))cache.set(key,capturePoint(t,12))
      return cache.get(key)
    }
    let first,unknown=false
    for(const id of choices(t).reverse()){
      const v=probe(play(t,id),budget)
      if(v===-1)return -1
      if(v===-2)unknown=true
      if(id===STOP)first=v
      if(budget.left<0)return -2
    }
    return unknown?-2:first
  }
  for(const id of choices(s)){
    const v=probe(play(s,id),{left:limit})
    if(v>=0){bad.push(id);witness.push(v)}
    if(v===-1 && id!==PASS)good.push(id)
  }
  if(good.length && bad.length)return {good,bad,witness}
}

function mine(g){
  let s=createGame({maxTurns:300})
  const trace=[],events=[],urgent=[],weak=[],out=[],starts=[]
  for(const [n,id] of g.actions.entries()){
    if(!s.chain)trace.push({s,n,black:margin(s,1)})
    trace.at(-1).last={s,n}
    const t=play(s,id)
    if(!t.chain && t.last.captured.length>=12 && trace.length>=2)events.push(trace.length-2)
    s=t
  }
  if(!s.terminal)throw new Error('Incomplete source')
  const final=margin(s,1)
  const mids=[],behind=[]
  for(const [i,r] of trace.entries()){
    const {s,n,black}=r
    if(n<g.offset || s.turn<60 || s.turn>298 || s.passStreak)continue
    const info=inspect(s)
    if(info.save.some(v=>v>=12))urgent.push(i)
    else if(s.board.some((v,j)=>v===s.toPlay && info.size[j]>=11 && info.libs[j]===2))weak.push(i)
    const sign=s.toPlay===1?1:-1,diff=sign*black
    if(n>=g.offset+6 && s.turn>=100 && s.turn<180 && diff<=-5 && diff>=-25)
      starts.push({n,turn:s.turn,side:s.toPlay,behind:-diff})
    if(sign*final<=0 || s.turn>=250 || g.actions[n]===PASS || !trace[i+16])continue
    const later=trace[i+16].black*sign
    const delta=later-diff
    if(delta<3 || capturePoint(trace[i+1].s,12)>=0)continue
    const q={s,n,delta,diff,later,win:sign*final}
    if(s.toPlay===2 && s.turn<180)mids.push(q)
    if(diff<=-5 && diff>=-30 && delta>=6 && later>=0)behind.push(q)
  }
  function add(s,n,row){out.push({n,turn:s.turn,side:s.toPlay,key:signature(s),actual:g.actions[n],...row})}
  let count=0
  for(const i of new Set([...events,...urgent.slice(0,8),...weak.slice(0,6)])){
    const r=trace[i]
    if(count>=5)break
    if(r.n<g.offset || r.s.passStreak || r.s.turn>298)continue
    for(const {s,n} of (r.last.n===r.n?[r]:[r,r.last])){
      const pair=immediate(s)
      if(pair){
        add(s,n,{...pair,kind:'save',urgent:urgent.includes(i),event:events.includes(i)})
        count++
      }
    }
  }
  for(const [kind,list] of [['rally',behind],['white',mids]]){
    const taken=[]
    for(const {s,n,...stats} of list.sort((a,b)=>b.delta-a.delta)){
      if(taken.length===6)break
      if(taken.some(k=>Math.abs(k-s.turn)<6))continue
      taken.push(s.turn)
      add(s,n,{kind,...stats})
    }
  }
  // One candidate per deficit bin per colour. Selection never uses the result.
  const bins=new Set(),pool=[]
  for(const r of starts.sort((a,b)=>Math.abs(a.turn-130)-Math.abs(b.turn-130))){
    const id=r.side*10+Number(r.behind>=10)+Number(r.behind>=17)
    if(bins.has(id))continue
    bins.add(id)
    pool.push({...r,key:signature(trace[r.turn].s)})
  }
  return {game:g.game,source:g.source,out,starts:pool}
}
if(process.argv[2]==='focus53'){
  process.stdout.write(JSON.stringify(JSON.parse(readFileSync(0,'utf8')).map(mine)))
}
