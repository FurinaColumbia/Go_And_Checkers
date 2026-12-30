// Export the same historical decision, its actual pass and the replacement
// chosen without training filters. A local gain is not a game result.
import { readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { PASS, POINTS, score, other, play, restoreMatch } from '../../engine/index.js'
import { replay, choices } from '../environment.js'
import { gainMove } from './practice.js'

const folder=process.argv[2]
const read=file=>JSON.parse(readFileSync(join(folder,file),'utf8'))
const {cases,tests}=read('positions.json')
const {status:{config:{maxTurns,practice}}}=read('summary.json')
const old=tests.find(t=>t.step===practice.step)
const current=process.argv[3]?tests.find(t=>t.step===Number(process.argv[3])):tests.at(-1)
let best
for (const [i,c] of cases.entries()) {
  if (c.kind!=='closing' || c.margin<4 || old.answers[i].actions[0]!==PASS) continue
  const answer=current.answers[i],id=answer.actions[0]
  if (id>=121 || answer.actions.length!==1 || answer.margin<=c.margin) continue
  const s=replay(c.actions,maxTurns)
  if (s.toPlay!==c.color || c.turn!==s.turn+1 || gainMove(s,choices(s))===-1)
    throw new Error('Invalid source position')
  const t=play(s,id),a=score(t.board)
  if (a.total[c.color]-a.total[other(c.color)]!==answer.margin) throw new Error('Margin mismatch')
  let reply=0
  for (const move of choices(t)) {
    const u=play(t,move)
    if (!u.chain) reply=Math.max(reply,u.last.captured.length)
  }
  if (reply>=20) continue
  const gain=answer.margin-c.margin
  if (!best || gain>best.gain) best={c,id,gain,reply,captured:t.last.captured.length}
}
if (!best) throw new Error('No qualifying example')
const {c,id,gain,reply,captured}=best
const original=read(c.file).games[c.game-1].actions
if (original[c.actions.length]!==PASS || c.actions.some((a,i)=>a!==original[i]))
  throw new Error('Source game mismatch')
for (const [name,extra] of [['before',[]],['pass',[PASS]],['step'+current.step,[id]]]) {
  const json=JSON.stringify({format:'chiqi/1',maxTurns,actions:[...c.actions,...extra]})
  const {state}=restoreMatch(json)
  if (state.turn!==c.turn-1+extra.length || state.chain) throw new Error('Replay mismatch')
  writeFileSync(join(folder,'closing-'+name+'.json'),json)
}
console.log(JSON.stringify({source:c.file,game:c.game,turn:c.turn,color:c.color,margin:c.margin,
  step:current.step,point:POINTS[id].name,gain,captured,largestImmediateReply:reply}))
