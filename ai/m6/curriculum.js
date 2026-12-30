// Select starts without consulting game outcomes. Labels come only from the
// recorded post-prefix decisions of training games, never from a league match.
import {readFileSync} from 'node:fs'
import {createGame, play, PASS, STOP} from '../../engine/index.js'
import {choices, inspect} from '../environment.js'
import {capturePoint, margin} from '../m4/tactics.js'
import {signature} from '../m5/lessons.js'

function classify(s){
  const good=[],bad=[],witness=[]
  for(const id of choices(s)){
    const next=play(s,id)
    if(next.terminal)continue
    const t=next.chain?play(next,STOP):next
    const a=capturePoint(t,6)
    if(a>=0){
      // An unfinished jump can still escape, so an unsafe stop does
      // not count against the jump itself.
      if(!next.chain){bad.push(id);witness.push(a)}
    }else if(id!==PASS)good.push(id)
  }
  if(bad.length && good.length)return {good,bad,witness}
}

function extract(g){
  const trace=[],risks=[],thin=[],drills=[],starts=[]
  let s=createGame({maxTurns:300})
  for(const [n,id] of g.actions.entries()){
    if(!s.chain)trace.push({s,n})
    const t=play(s,id)
    if(!t.chain && t.last.captured.length>=6 && t.last.captured.length<12)risks.push(s.turn-1)
    s=t
  }
  if(!s.terminal)throw new Error('Incomplete training game')
  for(const [i,{s,n}] of trace.entries()){
    if(s.turn<72 || s.turn>=226 || n<g.offset || s.passStreak)continue
    const info=inspect(s)
    if(info.save.some(k=>k>=6 && k<12))thin.push(i)
    if(n>=g.offset+5 && s.turn>=96 && s.turn<180){
      const diff=margin(s)
      if(Math.abs(diff)<=25)starts.push({n,turn:s.turn,side:s.toPlay,diff,group:diff>=5?'lead':diff<=-5?'trail':'even'})
    }
  }
  const selected=new Map()
  for(const q of starts.sort((a,b)=>Math.abs(a.turn-131)-Math.abs(b.turn-131))){
    const key=q.side+q.group
    if(!selected.has(key))selected.set(key,{...q,key:signature(trace[q.turn].s)})
  }
  for(const i of new Set([...risks,...thin])){
    const item=trace[i]
    if(!item || item.s.turn<60 || item.s.turn>250 || item.n<g.offset || item.s.passStreak)continue
    const {s,n}=item
    const v=classify(s)
    if(!v)continue
    drills.push({...v,n,side:s.toPlay,turn:s.turn,diff:margin(s),event:risks.includes(i),key:signature(s)})
    if(drills.length===4)break
  }
  return {starts:[...selected.values()],drills}
}
const games=JSON.parse(readFileSync(0,'utf8'))
process.stdout.write(JSON.stringify(games.map(extract)))
