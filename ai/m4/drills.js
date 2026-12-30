// Derive paired good/bad action masks from complete self-play games only.
import { readFileSync,writeFileSync } from 'node:fs'
import { PASS, createGame, play } from '../../engine/index.js'
import { encode } from '../environment.js'
import { classify } from './practice.js'
import { endgame } from './search.js'
import { exposed } from './defense.js'

const {records,maxTurns}=JSON.parse(readFileSync(0,'utf8'))
const chunks=[]
for (const g of records) {
  let s=createGame({maxTurns}),passRows=0,defenseRows=0
  for (const a of g.actions) {
    const t=play(s,a)
    const inspectRisk=defenseRows<12 && (exposed(t) || (s.turn+g.id)%11===0)
    const inspectPass=passRows<10 && !s.passStreak && !s.chain &&
        (a===PASS || (s.turn+g.id)%29===0)
    if ((inspectPass || inspectRisk) && !s.passStreak && !t.terminal) {
      const {planes,legal}=encode(s)
      const {ids,proven}=endgame(s,legal)
      if (!proven && ids.length>=2) {
        const {safe,risky,gain}=classify(s,ids)
        const add=(kind,bad)=>{
          const row=new Float32Array(2+14*121+2*1281)
          row[0]=g.held?1:0
          row[1]=kind
          for (let i=0;i<14;i++) row.set(planes[i],2+i*121)
          for (const a of safe) row[2+14*121+a]=1
          for (const a of bad) row[2+14*121+1281+a]=1
          chunks.push(Buffer.from(row.buffer))
        }
        if (safe.length && risky.length && defenseRows<12) {
          add(0,risky)
          defenseRows++
        }
        if (safe.length && inspectPass && gain!==-1) {
          add(1,[PASS])
          passRows++
        }
      }
    }
    s=t
  }
  if (!s.terminal) throw new Error('Truncated practice source')
}
writeFileSync(1,Buffer.concat(chunks))
