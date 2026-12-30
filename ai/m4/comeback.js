// Locked selection: one position per game, using only the prefix and colour.
// These paired league games never enter the training pipeline.
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { createGame, play, PASS, score, other } from '../../engine/index.js'
import { auditGame } from '../audit.js'
import { choices } from '../environment.js'
import { gainMove } from './practice.js'
import { winningPass } from '../m3/endgame.js'
import { margin } from './tactics.js'

const [dir,step,reference,max]=process.argv.slice(2)
const maxTurns=Number(max), cut=120
const original=[],selected=[]
for (const suffix of ['','-fresh']) {
  const file='duel-'+step+'-'+reference+'-16-20'+suffix+'.json'
  const {summary,games}=JSON.parse(readFileSync(join(dir,file),'utf8'))
  if (summary.step!==+step || summary.incumbent!==+reference || summary.defense ||
      summary.simulations!==16 || summary.pairs!==20 || games.length!==40)
    throw new Error('Unexpected source match')
  for (const g of games) {
    let s=createGame({maxTurns}),k=0
    while (s.turn<cut && !s.terminal) s=play(s,g.actions[k++])
    const d=margin(s,g.color)
    if (s.terminal || d > -5 || d < -30) continue
    const id=selected.length
    selected.push({file,id,color:g.color,sourceId:g.id,sourceSeed:summary.seed,
      actions:g.actions.slice(0,k),startMargin:d})
    original.push({...g,id})
  }
}
if (!selected.length) throw new Error('No eligible positions')
const input=JSON.parse(readFileSync(0,'utf8'))
const rows=input.games??original
if (rows.length!==selected.length) throw new Error('Missing game')
let wins=0,draws=0,whiteWins=0,white=0,avoidedLoss=0,lostWin=0,turn180=0,final=0,initial=0,
    avoidable=0,largeLoss=0
for (const [i,g] of rows.entries()) {
  const p=selected[i]
  const check=auditGame(g.actions,maxTurns)?.fields
  if (i!==g.id || g.color!==p.color || !check || p.actions.some((a,j)=>a!==g.actions[j]) ||
      Object.keys(check).some(k=>g.summary[k]!==check[k])) throw new Error('Restart mismatch '+i)
  let s=createGame({maxTurns}),loss=false,d
  for (const [j,id] of g.actions.entries()) {
    const t=play(s,id)
    if (j>=p.actions.length) {
      if (winningPass(s)===PASS && id!==PASS) throw new Error('Missed forced win')
      if (id===PASS && s.passStreak && score(s.board).winner===other(s.toPlay) &&
          choices(s).length>1) throw new Error('Voluntary losing pass')
      if (s.toPlay===g.color && id===PASS && gainMove(s,choices(s))!==-1) avoidable++
      if (!t.chain && s.toPlay!==g.color && t.last.captured.length>=12) loss=true
      if (t.turn===180 && !t.chain) d=margin(t,g.color)
    }
    s=t
  }
  const win=check.winner===g.color,was=original[i].summary.winner===g.color
  wins+=Number(win)
  draws+=Number(!check.winner)
  whiteWins+=Number(win && g.color===2)
  white+=Number(g.color===2)
  avoidedLoss+=Number(win && !was)
  lostWin+=Number(!win && was)
  initial+=p.startMargin
  turn180+=d??margin(s,g.color)
  final+=margin(s,g.color)
  largeLoss+=Number(loss)
}
console.log(JSON.stringify({selected,games:rows,summary:{step:input.step,reference:+reference,
  cut,simulations:input.simulations??16,games:rows.length,white,whiteWins,wins,draws,losses:rows.length-wins-draws,
  avoidedLoss,lostWin,avoidable,largeLoss,initial:initial/rows.length,turn180:turn180/rows.length,
  final:final/rows.length}}))
