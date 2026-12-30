// Freeze non-empty openings, then independently check the collected records.
import {fileURLToPath} from 'node:url'
import {readFileSync} from 'node:fs'
import {isDeepStrictEqual} from 'node:util'
import {createGame,play,PASS,score} from '../../engine/index.js'
import {configuration,schedule} from '../games.js'
import {choices,replay} from '../environment.js'
import {SYMMETRIES} from '../symmetry.js'
import {auditGame} from '../audit.js'
import {winningPass} from '../m3/endgame.js'
import {gainMove} from '../m4/practice.js'

function signature(actions){
  const s=replay(actions,300)
  return SYMMETRIES.map(({points})=>points.map(i=>s.board[i]).join('')).sort()[0]
}
function openings({seeds,pairs,excluded}){
  const seen=new Set(excluded.map(signature)), before=seen.size
  const groups=seeds.map(seed=>{
    const cfg=configuration({mode:'arena',players:['random','heuristic'],pairs:10000,maxTurns:300,opening:4,seed})
    const positions=[]
    for(let index=1;index<cfg.pairs && positions.length<pairs;index++){
      const actions=schedule(cfg,index*2).opening
      const key=signature(actions)
      if(seen.has(key))continue
      seen.add(key)
      positions.push({actions,index})
    }
    if(positions.length!==pairs)throw new Error('No independent openings left')
    return {seed,positions}
  })
  return {groups,excluded:before}
}

function audit({rows,maxTurns}){
  return rows.map(g=>{
    const result=auditGame(g.actions,maxTurns)
    const fields=result?.fields??null
    if(!isDeepStrictEqual(fields,g.summary))throw new Error('Result mismatch '+g.id)
    let s=createGame({maxTurns}),loss=[0,0,0],passes=[0,0,0],avoidable=[0,0,0]
    let white120=null,white180=null,longest=0
    for(const [i,id] of g.actions.entries()){
      if(i>=4){
        if(s.passStreak && winningPass(s)===PASS && id!==PASS)
          throw new Error('Declined a winning pass '+g.id)
        if(id===PASS){
          const ids=choices(s),leader=score(s.board).winner
          if(leader!==0 && leader!==s.toPlay && ids.length>1)
            throw new Error('Voluntary losing pass '+g.id)
          if(!s.passStreak){
            passes[s.toPlay]++
            if(gainMove(s,ids)!==-1)avoidable[s.toPlay]++
          }
        }
      }
      s=play(s,id)
      if(s.chain)continue
      if(s.last.captured.length>=12)loss[s.toPlay]++
      if(s.last.type==='jump')longest=Math.max(longest,s.last.path.length-1)
      if(s.turn===120 || s.turn===180 || s.terminal){
        const a=score(s.board).total,diff=a[2]-a[1]
        if(s.turn===120 || s.terminal)white120??=diff
        if(s.turn===180 || s.terminal)white180??=diff
      }
    }
    if(fields){
      const total=score(s.board)
      if(s.turn!==fields.turns || s.terminal!==fields.reason || total.total[1]!==fields.blackScore ||
        total.total[2]!==fields.whiteScore || total.winner!==fields.winner ||
        s.captures[1]!==fields.blackCaptures || s.captures[2]!==fields.whiteCaptures ||
        fields.blackScore+fields.whiteScore+fields.neutral!==121)throw new Error('Engine mismatch '+g.id)
    }else if(s.terminal)throw new Error('Missing result '+g.id)
    return {id:g.id,loss,passes,avoidable,white120,white180,longest,
      maxTake:result?.maxTake??0,maxTakeTurn:result?.maxTakeTurn??0}
  })
}

if(process.argv[2]==='bundle'){
  const {build}=await import('esbuild')
  const result=await build({entryPoints:[new URL('../../engine/index.js',import.meta.url)].map(p=>fileURLToPath(p)),
    write:false,format:'iife',globalName:'Rules',platform:'browser',bundle:true,minify:true,legalComments:'none'})
  process.stdout.write(result.outputFiles[0].text)
}else{
  const input=JSON.parse(readFileSync(0,'utf8'))
  const op=process.argv[2]
  if(!['audit','openings'].includes(op))throw new Error('No such audit')
  process.stdout.write(JSON.stringify(op==='audit'?audit(input):openings(input)))
}
