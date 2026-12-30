// Independent exact tests taken from the previous two paired evaluation sets.
import {readFileSync} from 'node:fs'
import {join} from 'node:path'
import {createGame,play} from '../../engine/index.js'
import {SearchLimit,solve} from './endings.js'
const results=[],skip=[]
for(const set of ['standard','fresh']){
  const file='duel-912-32-20-'+set+'.json'
  const data=JSON.parse(readFileSync(join(process.argv[2],file)))
  for(const g of data.games){
    let s=createGame()
    for(const [i,id] of g.actions.entries()){
      if(!s.chain && (s.turn===297 || s.turn===298)){
        const q={file,game:g.id+1,turn:s.turn+1,color:s.toPlay,kind:'exact',actions:g.actions.slice(0,i)}
        try{
          results.push({...q,...solve(s,60000)})
        }catch(e){
          if(!(e instanceof SearchLimit))throw e
          skip.push({file,game:g.id+1,turn:s.turn+1})
        }
      }
      s=play(s,id)
    }
    if(!s.terminal)throw new Error('Incomplete game')
  }
}
console.log(JSON.stringify({results,skip}))
