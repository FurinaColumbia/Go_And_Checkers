// Generate legal counterfactuals strictly from earlier self-play. At most
// one extra pass before the position, then settle by the ordinary rules.
import { readFileSync, writeFileSync } from 'node:fs'
import { createGame, PASS, play, reward } from '../../engine/index.js'
import { encode } from '../environment.js'

const {records,maxTurns} = JSON.parse(readFileSync(0,'utf8'))
const out=[]
function emit(s, held) {
  if (s.terminal || s.chain || s.passStreak !== 1) return
  const end = play(s,PASS)
  const value = reward(end,s.toPlay)
  if (!value || end.terminal!=='passes') return
  const obs = encode(s)
  if (obs.legal.length < 2) return
  // [held out, label, 14*121 features, 1281 legal actions]
  const row = new Float32Array(2+14*121+1281)
  row[0]=Number(held)
  row[1]=Number(value>0)
  for (let i=0;i<14;i++) row.set(obs.planes[i],2+i*121)
  row.set(obs.mask,2+14*121)
  out.push(Buffer.from(row.buffer))
}
for (const {actions,id,held} of records) {
  let state = createGame({maxTurns})
  for (const idAction of actions) {
    if (!state.chain && !state.passStreak && state.turn+1<maxTurns &&
        (idAction===PASS || (state.turn+id)%Math.max(2,Math.floor(maxTurns/16))===0)) {
      emit(play(state,PASS),held)
    }
    state=play(state,idAction)
  }
  if (!state.terminal) throw new Error('Unfinished teacher game '+id)
}
writeFileSync(1,Buffer.concat(out))
