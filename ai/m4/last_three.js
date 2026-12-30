// Offline diagnostic only. Solve the last three complete turns of an exported
// limit game, keeping the entire position history and every legal jump path.
import { readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { ACTIONS, POINTS, restoreMatch, play, score, legalActions, other } from '../../engine/index.js'
import { auditGame } from '../audit.js'

const [dir,file,tag]=process.argv.slice(2)
const record=JSON.parse(readFileSync(join(dir,file),'utf8'))
const end=restoreMatch(JSON.stringify(record)).state
if(end.turn!==end.maxTurns || end.turn<3) throw new Error('Expected a full-length game')
const root={format:'chiqi/1',maxTurns:end.maxTurns,actions:[]}
let state=restoreMatch(JSON.stringify(root)).state
while(state.turn<end.turn-3) {
  const action=record.actions[root.actions.length]
  state=play(state,action)
  root.actions.push(action)
}
const side=state.toPlay
let nodes=0,leaves=0
function *moves(s,path=[]) {
  for(const id of legalActions(s)) {
    const t=play(s,id)
    nodes++
    const actions=[...path,id]
    if(t.chain) yield* moves(t,actions)
    else yield {state:t,actions}
  }
}
function solve(s) {
  if(s.terminal) {
    leaves++
    const points=score(s.board).total
    return {margin:points[side]-points[other(side)],line:[]}
  }
  let best=null,count=0
  for(const option of moves(s)) {
    count++
    const child=solve(option.state)
    if(!best || (child.margin-best.margin)*(s.toPlay===side?1:-1)>0)
      best={margin:child.margin,line:[...option.actions,...child.line]}
  }
  return {...best,count}
}
function describe(id) {
  const a=ACTIONS[id]
  return [a.type,POINTS[a.from]?.name,POINTS[a.to]?.name].filter(Boolean).join(' ')
}
const results=[]
for(const g of moves(state)) {
  const result=solve(g.state)
  const actions=[...root.actions,...g.actions,...result.line]
  const checked=auditGame(actions,root.maxTurns)?.fields
  if(!checked || (checked.blackScore-checked.whiteScore)*(side===1?1:-1)!==result.margin)
    throw new Error('Independent terminal score mismatch')
  results.push({actions:g.actions,moves:g.actions.map(describe),margin:result.margin,
                replies:result.count??0,line:result.line})
}
results.sort((a,b)=>b.margin-a.margin)
const actual=results.find(r=>r.actions.every((v,i)=>v===record.actions[root.actions.length+i]))
if(!actual) throw new Error('Could not reconstruct the played turn')
const best=results[0]
const stats={turn:state.turn+1,side,choices:results.length,nodes,leaves,
             winning:results.filter(r=>r.margin>0).length,actual,best}
for(const [name,data] of Object.entries({
  start:root,solution:{...root,actions:[...root.actions,...best.actions,...best.line]},
  analysis:{...stats,results}
})) writeFileSync(join(dir,tag+'-'+name+'.json'),JSON.stringify(data))
console.log(stats)
