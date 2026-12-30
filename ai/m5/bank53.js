// Prospective tests from archived matches. Selection is independent of their outcomes.
import {readFileSync} from 'node:fs'
import {createGame,play,PASS} from '../../engine/index.js'
import {inspect,choices,replay} from '../environment.js'
import {margin,capturePoint} from '../m4/tactics.js'
import {auditGame} from '../audit.js'
import {signature} from './lessons.js'

function urgent(s){
  if(s.chain || s.terminal || s.passStreak || s.turn<60 || s.turn>290)return false
  if(!inspect(s).save.some(k=>k>=12) || capturePoint(play(s,PASS),12)<0)return false
  // Require at least one legal rescue without relying on a search recommendation.
  return choices(s).some(id=>{
    if(id===PASS)return false
    const t=play(s,id)
    return !t.chain && !t.terminal && capturePoint(t,12)<0
  })
}
function select({games,blocked}){
  const seen=new Set(blocked),white=[],emergency=[]
  for(const {actions,color,file,id,ref} of games){
    let s=createGame({maxTurns:300}),mid=false
    const used=new Set()
    for(const [i,a] of actions.entries()){
      if(!s.chain && !s.passStreak){
        const testMid=ref==='Terra' && color===2 && s.toPlay===2 && s.turn>=121 && s.turn<150 && !mid
        const testDanger=!used.has(s.toPlay) && urgent(s)
        if(testMid || testDanger){
          const key=signature(s)
          if(!seen.has(key)){
            seen.add(key)
            const q={file,sourceId:id,turn:s.turn,key,color:s.toPlay,actions:actions.slice(0,i),diff:margin(s)}
            if(testMid){white.push({...q,id:white.length});mid=true}
            else{emergency.push({...q,kind:'threat'});used.add(s.toPlay)}
          }
        }
      }
      s=play(s,a)
    }
    if(!s.terminal)throw new Error('Truncated source')
  }
  return {white,emergency}
}
function check({tests,games}){
  if(games.length!==tests.length)throw new Error('Wrong game count')
  return games.map((g,i)=>{
    const q=tests[i]
    const summary=auditGame(g.actions,300)?.fields
    if(!summary || q.id!==i || g.id!==i || g.color!==2 || g.color!==q.color ||
      q.actions.some((a,j)=>g.actions[j]!==a) || Object.keys(summary).some(k=>summary[k]!==g.summary[k]))
      throw new Error('Invalid game')
    let s=replay(q.actions,300)
    if(s.turn!==q.turn || s.toPlay!==2 || s.chain || margin(s)!==q.diff || signature(s)!==q.key)
      throw new Error('Changed prefix')
    let loss=0,mid=null
    for(const a of g.actions.slice(q.actions.length)){
      const t=play(s,a)
      if(!t.chain && s.toPlay===1 && t.last.captured.length>=12)loss++
      if(t.turn===180 && !t.chain && mid===null)mid=margin(t,2)
      s=t
    }
    if(!s.terminal)throw new Error('Unfinished')
    return {start:q.diff,mid:mid??margin(s,2),margin:margin(s,2),loss}
  })
}
const input=JSON.parse(readFileSync(0,'utf8'))
console.log(JSON.stringify(process.argv[2]==='select53'?select(input):check(input)))
