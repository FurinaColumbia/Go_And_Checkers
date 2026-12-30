// Exhaustive root scores, using alpha-beta below each root action. A
// multi-hop move belongs to its mover until the rules hand over the turn.
import {readFileSync,existsSync,writeFileSync,renameSync,mkdirSync} from 'node:fs'
import {join} from 'node:path'
import {createGame,play,legalActions,score,other} from '../../engine/index.js'
import {replay} from '../environment.js'
import {auditGame} from '../audit.js'

export function *moves(state,path=[]){
  for(const action of legalActions(state)){
    const next=play(state,action), line=[...path,action]
    if(next.chain) yield* moves(next,line)
    else yield {next,line}
  }
}

export class SearchLimit extends Error {}
// Training may skip expensive examples. No partial score ever leaves solve().
export function solve(root,limit=Infinity){
  if(root.terminal || root.chain || root.maxTurns-root.turn>3) throw new Error('Expected last 1–3 turns')
  const player=root.toPlay
  let leaves=0
  const minimax=(s,lo,hi)=>{
    if(s.terminal){
      leaves++
      const p=score(s.board).total
      return p[player]-p[other(player)]
    }
    const maximize=s.toPlay===player
    let v=maximize?-Infinity:Infinity
    const visited=new Set()
    for(const {next} of moves(s)){
      if(--limit<0) throw new SearchLimit()
      // Sibling paths ending on the same board have identical histories:
      // a jump only commits its last landing. Skip transpositions below root.
      const key=next.history.at(-1)+'/'+next.passStreak
      if(visited.has(key))continue
      visited.add(key)
      const result=minimax(next,lo,hi)
      if(maximize){v=Math.max(v,result);lo=Math.max(v,lo)}
      else{v=Math.min(v,result);hi=Math.min(v,hi)}
      if(lo>=hi)break
    }
    return v
  }
  const cache=new Map()
  const options=Array.from(moves(root),({next,line})=>{
    if(--limit<0) throw new SearchLimit()
    const key=next.history.at(-1)+'/'+next.passStreak
    if(!cache.has(key))cache.set(key,minimax(next,-Infinity,Infinity))
    return {line,margin:cache.get(key)}
  })
  const margins=options.map(x=>x.margin)
  return {options,leaves,best:Math.max(...margins),worst:Math.min(...margins)}
}

function generate(source,output,shard,count){
  const games=[]
  for(const file of ['duel-8989-7135-16-20.json','duel-8989-7135-16-20-fresh.json',
                     'duel-9758-8989-32-20-compare.json','duel-9758-8989-32-20-fresh.json']){
    const match=JSON.parse(readFileSync(join(source,file)))
    if(match.games.length!==40) throw new Error('Incomplete benchmark')
    for(const g of match.games)games.push({...g,file})
  }
  mkdirSync(output,{recursive:true})
  for(let i=shard;i<games.length;i+=count){
    const g=games[i]
    const file=join(output,'end-'+String(i).padStart(3,'0')+'.json')
    if(existsSync(file))continue
    if(!auditGame(g.actions,300)?.fields)throw new Error('Bad source game')
    let state=createGame({maxTurns:300})
    const cases=[]
    for(const [j,id] of g.actions.entries()){
      if(!state.chain && (state.turn===297 || state.turn===298)){
        const solution=solve(state)
        cases.push({game:g.id,file:g.file,turn:state.turn+1,color:state.toPlay,
                    actions:g.actions.slice(0,j),...solution})
      }
      state=play(state,id)
    }
    const tmp=file+'.'+process.pid+'.tmp'
    writeFileSync(tmp,JSON.stringify(cases))
    renameSync(tmp,file)
    if(i%20===0)console.log(i+1,'/',games.length)
  }
}

if(process.argv[2]==='make'){
  const [src,out,shard,count]=process.argv.slice(3)
  generate(src,out,Number(shard),Number(count))
} else if(process.argv[2]==='example'){
  const {actions,maxTurns}=JSON.parse(readFileSync(process.argv[3]))
  const s=replay(actions,maxTurns)
  console.log(JSON.stringify({actions,turn:s.turn+1,color:s.toPlay,...solve(s)}))
}
