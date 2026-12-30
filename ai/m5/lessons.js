// Label only new decisions from local training games, never arena games.
import {readFileSync} from 'node:fs'
import {createGame,play,other,PASS,STOP} from '../../engine/index.js'
import {encode,inspect,choices,replay} from '../environment.js'
import {SYMMETRIES} from '../symmetry.js'
import {attackPoint,capturePoint} from '../m4/tactics.js'
import {solve,SearchLimit} from './endings.js'

export function signature(s){
  // Player-relative canonical board. Even different histories of an exam
  // board and its rotations/reflections are excluded from label training.
  const board=s.board.map(c=>c===s.toPlay?1:c?2:0)
  return SYMMETRIES.map(({points})=>points.map(p=>board[p]).join('')).sort()[0]
}

export function targets(s,options,path=[],rows=[]){
  // Equal best *decisions*, not a popularity vote over equivalent paths.
  const groups=new Map()
  for(const o of options){
    const a=o.line[path.length]
    if(!groups.has(a))groups.set(a,[])
    groups.get(a).push(o)
  }
  const scores=[...groups.entries()].map(([a,lines])=>[a,Math.max(...lines.map(v=>v.margin))])
  const best=Math.max(...scores.map(a=>a[1]))
  if(scores.some(v=>v[1]!==best)){
    rows.push({s,path,scores,best})
  }
  // Teach when to stop as well as how to start an optimal jump.
  for(const [a,value] of scores){
    if(value!==best)continue
    const n=play(s,a)
    if(n.chain)targets(n,groups.get(a),[...path,a],rows)
  }
  return rows
}
function thin(s,info,color,libs){
  return s.board.some((v,i)=>v===color && info.size[i]>=12 && info.libs[i]<=libs)
}

export function contrast(s){
  if(s.passStreak || s.turn+4>s.maxTurns || s.terminal)return
  const good=[],bad=[],witness=[]
  const cache=new Map()
  for(const id of choices(s)){
    if(id===PASS)continue
    const t=play(s,id)
    // If a jump can continue, teach the decision at landing instead.
    if(t.chain || t.terminal)continue
    const key=t.history.at(-1)
    let v=cache.get(key)
    if(!v){
      const info=inspect(t)
      const hit=capturePoint(t,12,info)
      const attack=hit===-1 ? attackPoint(t,12,info) : -1
      // Only use positive alternatives that leave no big group below
      // three liberties. This is a local comparison, not a game result.
      v={attack,relieves:hit===-1 && !thin(t,info,s.toPlay,2)}
      cache.set(key,v)
    }
    if(v.attack!==-1){bad.push(id);witness.push(v.attack)}
    if(v.relieves)good.push(id)
  }
  if(good.length && bad.length)return {good,bad,witness}
}
function label(g){
  const trace=[],risks=[],out=[]
  let s=createGame({maxTurns:300}),skipped=0,solved=0
  for(const [n,id] of g.actions.entries()){
    if(!s.chain)trace.push({s,n})
    trace.at(-1).last={s,n}
    const t=play(s,id)
    if(!t.chain && t.last.captured.length>=12 && trace.length>=4)risks.push(trace.length-4)
    s=t
  }
  if(!s.terminal)throw new Error('Training record truncated')
  function add(pos,n,extra){
    out.push({n,turn:pos.turn,side:pos.toPlay,key:signature(pos),...extra})
  }
  for(const {s,n} of trace.slice(-3)){
    if(s.turn<297 || n<g.offset)continue
    try{
      const result=solve(s,14000)
      solved++
      for(const t of targets(s,result.options).slice(0,12)){
        add(t.s,n,{path:t.path,scores:t.scores,best:t.best})
      }
    }catch(e){
      if(!(e instanceof SearchLimit))throw e
      skipped++
    }
  }
  // Prefer actual losses, then counterfactual blunders in endangered groups.
  const candidates=[]
  for(const [i,{s,n}] of trace.entries()){
    if(n<g.offset || s.turn<55 || s.turn>296 || s.passStreak)continue
    const info=inspect(s)
    if(thin(s,info,s.toPlay,2))candidates.push(i)
  }
  let found=0,attempts=0
  for(const i of new Set([...risks,...candidates.reverse()])){
    const root=trace[i]
    if(root.n<g.offset || root.s.passStreak || root.s.turn>296)continue
    if(found>=4 || ++attempts>10)break
    for(const {s,n} of root.s===root.last.s?[root]:[root,root.last]){
      const pair=contrast(s)
      if(pair){
        add(s,n,{...pair,actual:g.actions[n],event:risks.includes(i)})
        found++
      }
    }
  }
  return {source:g.source,game:g.game,solved,skipped,out}
}
if(process.argv[2]==='extract'){
  const games=JSON.parse(readFileSync(0,'utf8'))
  console.log(JSON.stringify(games.map(label)))
}else if(process.argv[2]==='exclude'){
  const rows=JSON.parse(readFileSync(0,'utf8'))
  console.log(JSON.stringify(rows.map(actions=>signature(replay(actions,300)))))
}else if(process.argv[2]==='encode'){
  const rows=JSON.parse(readFileSync(0,'utf8'))
  const output=[]
  for(const q of rows){
    const s=replay(q.actions,300)
    if(signature(s)!==q.key || s.toPlay!==q.side || s.turn!==q.turn)throw new Error('Position changed')
    const obs=encode(s)
    if(q.scores){
      if(q.scores.length!==obs.legal.length || obs.legal.some(id=>!q.scores.some(([a])=>a===id)))throw new Error('Incomplete score set')
    }else if(JSON.stringify(contrast(s))!==JSON.stringify({good:q.good,bad:q.bad,witness:q.witness})){
      throw new Error('Unreproducible counterexample')
    }
    const x=Float32Array.from(obs.planes.flatMap(p=>Array.from(p)))
    output.push(Buffer.from(x.buffer),Buffer.from(obs.mask))
  }
  process.stdout.write(Buffer.concat(output))
}
