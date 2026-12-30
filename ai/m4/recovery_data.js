// Source is the local training database. Never sample league records.
import { readFileSync, writeFileSync } from 'node:fs'
import { createGame, play, PASS, WHITE, score } from '../../engine/index.js'
import { encode } from '../environment.js'
import { margin, alternatives } from './tactics.js'

const {games,maxTurns,minimum}=JSON.parse(readFileSync(0,'utf8'))
const output=[]
const F=8+14*121, A=1281
for (const g of games) {
  let s=createGame({maxTurns})
  const turns=[],guards=new Set()
  for (const id of g.actions) {
    const t=play(s,id)
    if (!s.chain) turns.push({s,id})
    if (!t.chain) {
      turns.at(-1).last={s,id}
      if (t.last.captured.length>=minimum && turns.length>=4) guards.add(turns.length-4)
    }
    s=t
  }
  if (!s.terminal) throw new Error('Truncated training game')
  const winner=score(s.board).winner
  function add(kind,pos,obs,good,bad,played) {
    if (!good.length || (kind===2 && !bad.length)) return
    const row=new Float32Array(F+3*A)
    row.set([g.id,Number(g.held),kind,pos.turn,pos.toPlay,margin(pos),winner,played])
    for (let j=0;j<14;j++) row.set(obs.planes[j],8+j*121)
    row.set(obs.mask,F)
    for (const a of good) row[F+A+a]=1
    for (const a of bad) row[F+2*A+a]=1
    output.push(Buffer.from(row.buffer))
  }
  let lastWhite=-20,lastBehind=-20
  for (const [i,r] of turns.entries()) {
    if (guards.has(i)) {
      for (const {s:pos,id} of r.s===r.last.s?[r]:[r,r.last]) {
        if (pos.passStreak) continue
        const obs=encode(pos)
        const {safe,bad}=alternatives(pos,obs.legal,{guard:true,minimum})
        add(2,pos,obs,safe,bad,id)
      }
    }
    const pos=r.s
    if (i<60 || i>=260 || pos.passStreak || pos.turn+4>=maxTurns) continue
    const white=pos.toPlay===WHITE && i<180 && i-lastWhite>=15 && (i+g.id*7)%19<3
    const diff=margin(pos)
    const recovering=pos.toPlay===winner && diff<=-5
    const behind=diff<=-5 && diff>=-45 && i-lastBehind>=(recovering?10:23) &&
      (i+g.id*13)%(recovering?7:25)<3
    if (!white && !behind) continue
    const obs=encode(pos)
    const {preferred,safe}=alternatives(pos,obs.legal,{minimum})
    if (white) {
      add(0,pos,obs,preferred,[],r.id)
      lastWhite=i
    }
    if (behind) {
      // Rehearse a real successful continuation only with a concrete local
      // improvement. Never promote passing, even if the side later won.
      if (recovering && r.id!==PASS && safe.includes(r.id) && !preferred.includes(r.id) &&
          margin(play(r.last.s,r.last.id),pos.toPlay)>diff) preferred.push(r.id)
      add(1,pos,obs,preferred,[],r.id)
      lastBehind=i
    }
  }
}
writeFileSync(1,Buffer.concat(output))
