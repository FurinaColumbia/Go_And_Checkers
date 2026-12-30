// Exact fork in each matched continuation and the largest subsequent
// one-turn decline. Scores are from the candidate's perspective.
import {readFileSync} from 'node:fs'
import {play} from '../../engine/index.js'
import {replay} from '../environment.js'
import {margin} from '../m4/tactics.js'
const entries=JSON.parse(readFileSync(0,'utf8'))
const result=entries.map(({prefix,side,old,latest})=>{
  const first=old.findIndex((id,i)=>id!==latest[i])
  if(first<0)return null
  if(first<prefix.length)throw new Error('Different starting positions')
  let s=replay(prefix,300)
  let mark=prefix.length,branch=null,drop=null,before=margin(s,side)
  for(let i=prefix.length;i<latest.length;i++){
    if(!s.chain){mark=i;before=margin(s,side)}
    if(i===first)branch={turn:s.turn+1,player:s.toPlay,old:old[i],next:latest[i],index:i}
    const t=play(s,latest[i])
    if(i>=first && !t.chain){
      const after=margin(t,side)
      if(before>after && (!drop || before-after>drop.before-drop.after)){
        drop={turn:t.turn,player:s.toPlay,before,after,take:t.last.captured.length,
              line:latest.slice(mark,i+1),index:mark,end:i+1}
      }
    }
    s=t
  }
  if(!s.terminal || !branch)throw new Error('Divergence unavailable')
  if(drop)drop.board=replay(latest.slice(0,drop.index),300).board.join('')
  return {branch,drop}
})
console.log(JSON.stringify(result))
