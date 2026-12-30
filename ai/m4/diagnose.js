// Replay only. No access from the learner or to training targets.
import { readFileSync, readdirSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { play, createGame, PASS, ACTIONS, POINTS } from '../../engine/index.js'
import { choices, inspect } from '../environment.js'
import { auditGame } from '../audit.js'
import { exposed } from './defense.js'

const path=process.argv[2]
const {status}=JSON.parse(readFileSync(join(path,'summary.json'),'utf8'))
const {maxTurns}=status.config
const stats=[]
let example
function save(name,actions) {
  writeFileSync(join(path,name),JSON.stringify({format:'chiqi/1',maxTurns,actions}))
}
for (const file of readdirSync(path).filter(f=>/^duel-.*\.json$/.test(f)).sort()) {
  const {games,summary}=JSON.parse(readFileSync(join(path,file),'utf8'))
  const r={file,losses:0,lossesWithLargeCapture:0,noPriorAtari:0,alternatives:0,forced:0,
    biggest:0,firstPass:0,voluntaryFirstPassInLosses:0}
  for (const g of games) {
    const result=auditGame(g.actions,maxTurns)?.fields
    const lost=!!result.winner && result.winner!==g.color
    if (lost) r.losses++
    let s=createGame({maxTurns}),prev,found=false
    for (const [i,id] of g.actions.entries()) {
      const next=play(s,id)
      if (id===PASS && !s.passStreak && s.toPlay===g.color) {
        r.firstPass++
        const forced=choices(s).length===1
        if (lost && !forced) r.voluntaryFirstPassInLosses++
        if (lost && i===g.actions.length-2 && forced && !s.board.includes(g.color)) r.forced++
      }
      if (lost && s.toPlay!==g.color && !next.chain && next.last.captured.length>=20) {
        r.biggest=Math.max(r.biggest,next.last.captured.length)
        if (!found) {
          found=true
          r.lossesWithLargeCapture++
          if (prev?.toPlay===g.color) {
            if (!Math.max(...inspect(prev).save)) r.noPriorAtari++
            const better=choices(prev).filter(a=>{
              if (a===PASS) return false
              const t=play(prev,a)
              if (t.chain || t.terminal) return false
              // Check every legal response, including steps and jumps.
              if (exposed(t)) return false
              return !choices(t).some(b=>{
                const u=play(t,b)
                return !u.chain && u.last.captured.length>=20
              })
            })
            if (better.length) r.alternatives++
            if (better.length && !summary.defense && summary.step===status.updates &&
                (!example || next.last.captured.length>example.captured)) {
              const location=a=>POINTS[ACTIONS[a].to]?.name
              const same=better.find(a=>ACTIONS[a].to===ACTIONS[g.actions[i-1]].to)??better[0]
              example={file,game:g.id+1,turn:next.turn,played:location(g.actions[i-1]),
                attack:location(id),captured:next.last.captured.length,alternatives:better.length,
                alternative:{type:ACTIONS[same].type,from:POINTS[ACTIONS[same].from]?.name,to:location(same)}}
              save("risk-before.json",g.actions.slice(0,i-1))
              save("risk-played.json",g.actions.slice(0,i+1))
              save("risk-alternative.json",[...g.actions.slice(0,i-1),same])
            }
          }
        }
      }
      prev=s
      s=next
    }
  }
  stats.push(r)
}
const out=JSON.stringify({stats,example},null,2)
console.log(out)
writeFileSync(join(path,"duel-diagnosis.txt"),out)
