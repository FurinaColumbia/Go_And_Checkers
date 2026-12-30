import { readFileSync, writeFileSync } from 'node:fs'
import { createGame, play, PASS } from '../../engine/index.js'
import { encode } from '../environment.js'
import { closingTargets } from './closing.js'

// Earlier training is the sole source. In particular, do not load paired
// evaluation games. Keep the entire game on one side of the split.
const {games,maxTurns}=JSON.parse(readFileSync(0,'utf8'))
const out=[]
for (const {id,held,actions} of games) {
  let s=createGame({maxTurns}),last=-20
  for (const action of actions) {
    if (!s.chain && !s.passStreak && s.turn*2>=maxTurns && s.turn-last>=5 &&
        (action===PASS || (s.turn+id)%9<2)) {
      const obs=encode(s),target=closingTargets(s,obs.legal)
      if (target) {
        const f=4+14*121
        const row=new Float32Array(f+1281+121+121)
        row.set([id,Number(held),target.margin,s.turn])
        for (let j=0;j<14;j++) row.set(obs.planes[j],4+121*j)
        row.set(obs.mask,f)
        for (const a of target.safe) row[f+1281+a]=1
        for (const a of target.preferred) row[f+1281+121+a]=1
        out.push(Buffer.from(row.buffer))
        last=s.turn
      }
    }
    s=play(s,action)
  }
  if (!s.terminal) throw new Error('Incomplete training source')
}
writeFileSync(1,Buffer.concat(out))
