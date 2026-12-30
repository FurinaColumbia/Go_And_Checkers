// Held-out positions, exclusively from *pre-training* paired evaluation.
// This program is never called by training.
import { readFileSync, readdirSync } from 'node:fs'
import { join } from 'node:path'
import { PASS, play, createGame, score, other } from '../../engine/index.js'
import { replay, choices } from '../environment.js'
import { gainMove } from './practice.js'
import { alternatives, attackPoint, capturePoint } from './tactics.js'

const [mode,max,dir,step,base]=process.argv.slice(2)
const maxTurns=Number(max)
if (mode==='threat') {
  // Use only earlier league games. Take the decision THREE plies before
  // each actual capture, including the full path when it starts with a hop.
  const cases=[],seen=new Set()
  for (const path of process.argv.slice(4)) {
    for (const file of readdirSync(path).filter(f=>f.startsWith('duel-')&&f.endsWith('.json')).sort()) {
      const {games,summary}=JSON.parse(readFileSync(join(path,file),'utf8'))
      if (summary.inherited || summary.defense) continue
      for (const g of games) {
        let s=createGame({maxTurns})
        const turns=[]
        for (const [i,id] of g.actions.entries()) {
          if (!s.chain) turns.push({s,i})
          const t=play(s,id)
          if (!t.chain && t.last.captured.length>=12 && turns.length>=4) {
            const {s:root,i:start}=turns.at(-4),after=turns.at(-3).s
            const signature=g.actions.slice(0,start).join(',')
            if (!seen.has(signature) && !root.passStreak && capturePoint(after)<0 &&
                attackPoint(after)>=0 && alternatives(root,choices(root),{guard:true}).safe.length) {
              cases.push({file,game:g.id+1,color:root.toPlay,turn:root.turn+1,kind:'threat',
                actions:g.actions.slice(0,start),actual:g.actions.slice(start,turns.at(-3).i),
                lost:t.last.captured.length})
              seen.add(signature)
            }
          }
          s=t
        }
      }
    }
  }
  console.log(JSON.stringify(cases))
} else if (mode==='finish') {
  const cases=[]
  for (const suffix of ['','-fresh']) {
    const file=`duel-${step}-${base}-16-20${suffix}.json`
    const {games}=JSON.parse(readFileSync(join(dir,file),'utf8'))
    for (const g of games) {
      let s=createGame({maxTurns})
      for (const [i,id] of g.actions.entries()) {
        if (s.toPlay===g.color && !s.passStreak && id===PASS && gainMove(s,choices(s))!==-1) {
          const a=score(s.board)
          cases.push({file,game:g.id+1,color:g.color,actions:g.actions.slice(0,i),
            actual:id,turn:s.turn+1,kind:'closing',margin:a.total[g.color]-a.total[other(g.color)]})
        }
        s=play(s,id)
      }
    }
  }
  console.log(JSON.stringify(cases))
} else if (mode==='collect') {
  const cases=[]
  const files=[`duel-${step}-${base}-16-20.json`,
    ...['random','greedy','heuristic','uct','mcts'].map(o=>`arena-${step}-${o}-16-20.json`)]
  for (const file of files) {
    const {games}=JSON.parse(readFileSync(join(dir,file),'utf8'))
    for (const g of games) {
      let s=createGame({maxTurns}),prev,done=false
      const duel=file.startsWith('duel-')
      for (const [i,id] of g.actions.entries()) {
        const next=play(s,id)
        if (duel && g.summary.winner && g.summary.winner!==g.color &&
            s.toPlay!==g.color && !next.chain && next.last.captured.length>=20) {
          if (prev?.toPlay===g.color) cases.push({file,game:g.id+1,color:g.color,
            actions:g.actions.slice(0,i-1),actual:g.actions[i-1],kind:'risk',turn:prev.turn+1})
          break
        }
        if (!duel && !done && s.toPlay===g.color && id===PASS && !s.passStreak &&
            gainMove(s,choices(s))!==-1) {
          cases.push({file,game:g.id+1,color:g.color,actions:g.actions.slice(0,i),
            actual:id,kind:'pass',turn:s.turn+1})
          done=true
          break
        }
        prev=s
        s=next
      }
    }
  }
  console.log(JSON.stringify(cases))
} else if (mode==='inspect') {
  const games=JSON.parse(readFileSync(0,'utf8'))
  const results=games.map(g=>{
    const state=replay(g.actions,maxTurns)
    if (state.chain) return {chain:true}
    let maxTake=0
    if (g.risk) for (const id of choices(state)) {
      const after=play(state,id)
      if (!after.chain) maxTake=Math.max(maxTake,after.last.captured.length)
    }
    const scores=score(state.board)
    const unsafe=g.threat && (capturePoint(state)>=0 || attackPoint(state)>=0)
    return {chain:false,maxTake,unsafe,margin:scores.total[g.color]-scores.total[other(g.color)]}
  })
  console.log(JSON.stringify(results))
} else throw new Error('Unknown operation')
