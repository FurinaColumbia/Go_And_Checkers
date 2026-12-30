// Keep one attacking witness per mistake to make the comparison replayable.
import {readFileSync} from 'node:fs'
import {play} from '../../engine/index.js'
import {replay} from '../environment.js'
import {capturePoint,attackPoint} from '../m4/tactics.js'
const rows=JSON.parse(readFileSync(0,'utf8'))
const checks=rows.map(({prefix,lines})=>{
  const s=replay(prefix,300)
  return lines.map(line=>{
    const next=line.reduce(play,s)
    if(next.chain || next.turn!==s.turn+1)throw new Error('Expected complete candidate turn')
    const direct=capturePoint(next)
    if(direct>=0)return {id:direct,immediate:true,count:play(next,direct).last.captured.length}
    const threat=attackPoint(next)
    return threat<0?null:{id:threat,immediate:false}
  })
})
console.log(JSON.stringify(checks))
