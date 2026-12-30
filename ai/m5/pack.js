import {readFileSync} from 'node:fs'
import {replay,encode} from '../environment.js'
import {pair} from './traps.js'
import {signature,contrast} from './lessons.js'
const output=[]
for(const q of JSON.parse(readFileSync(0,'utf8'))){
  const s=replay(q.actions,300)
  if(signature(s)!==q.key || s.toPlay!==q.side || s.turn!==q.turn)throw new Error('Position changed')
  const obs=encode(s)
  if(q.scores){
    if(q.scores.length!==obs.legal.length || obs.legal.some(id=>!q.scores.some(([a])=>a===id)) ||
      Math.max(...q.scores.map(a=>a[1]))!==q.best)throw new Error('Incomplete score set')
  }else if(JSON.stringify((q.full?pair:contrast)(s))!==JSON.stringify({good:q.good,bad:q.bad,witness:q.witness})){
    throw new Error('Unreproducible counterexample')
  }
  const x=Float32Array.from(obs.planes.flatMap(p=>Array.from(p)))
  output.push(Buffer.from(x.buffer),Buffer.from(obs.mask))
}
process.stdout.write(Buffer.concat(output))
