// Fixed, external regression positions from the parent's standard league.
// Never read by the trainer or the promotion gate.
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { createGame, play, PASS, score } from '../../engine/index.js'
import { choices, encode } from '../environment.js'
import { auditGame } from '../audit.js'
import { winningPass } from '../m3/endgame.js'

const [dir,step,max]=process.argv.slice(2)
const maxTurns=Number(max)
const cases=[]
for (const opponent of ['random','greedy','heuristic','uct','mcts']) {
  const {games,summary}=JSON.parse(readFileSync(join(dir,`arena-${step}-${opponent}-16-20.json`)))
  if (games.length!==40 || summary.step!==Number(step) || summary.mode==='guarded')
    throw new Error('Unexpected test set')
  for (const g of games) {
    let s=createGame({maxTurns}), win=false, loss=false
    function add(state,actions,positive) {
      const result=auditGame([...actions,PASS],maxTurns)?.fields
      if (!result?.winner || result.reason!=='passes' || (result.winner===state.toPlay)!==positive)
        throw new Error('Unconfirmed test position')
      const {planes,legal}=encode(state)
      cases.push({opponent,game:g.id+1,actions,color:state.toPlay,positive,legal,
        planes:planes.map(p=>Array.from(p))})
    }
    for (const [i,id] of g.actions.entries()) {
      if (!win && s.toPlay===g.color && winningPass(s)===PASS) {
        add(s,g.actions.slice(0,i),true)
        win=true
      }
      if (!loss && !s.chain && !s.passStreak && s.turn>=Math.floor(maxTurns/3) &&
          s.turn+1<maxTurns && score(s.board).winner===s.toPlay) {
        const t=play(s,PASS)
        if (choices(t).length>1) {
          add(t,[...g.actions.slice(0,i),PASS],false)
          loss=true
        }
      }
      if (loss && win) break
      s=play(s,id)
    }
  }
}
console.log(JSON.stringify(cases))
