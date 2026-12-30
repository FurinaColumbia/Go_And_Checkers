// Independent outcome checks and reproducible paired openings for evaluation.
import { createInterface } from 'node:readline'
import { createHash } from 'node:crypto'
import { createGame, play, BLACK, ACTIONS, PASS, restoreMatch, score, other } from '../../engine/index.js'
import { readFileSync, readdirSync } from 'node:fs'
import { join } from 'node:path'
import { auditGame } from '../audit.js'
import { choices, encode, targets } from '../environment.js'
import { configuration, schedule } from '../games.js'
import { winningPass } from './endgame.js'
import { gainMove } from '../m4/practice.js'
import { checkStart } from '../m4/starts.js'

function tally() {
  return {turns:0,first:0,forced:0,avoidable:0,bigTakes:0,largest:0}
}

function review(stats,s,id,next) {
  if (!next.chain) stats.turns++
  if (!s.passStreak && id===PASS) {
    stats.first++
    const ids=choices(s)
    if (ids.length===1) stats.forced++
    if (gainMove(s,ids)!==-1) stats.avoidable++
  }
  if (!next.chain && next.last.captured.length>=20) {
    stats.bigTakes++
    stats.largest=Math.max(stats.largest,next.last.captured.length)
  }
}

if (process.argv[2]==='pass') {
  console.log(JSON.stringify(winningPass(restoreMatch(readFileSync(0,'utf8')).state)))
} else if (process.argv[2]==='arena') {
  const dir=process.argv[3], maxTurns=Number(process.argv[4])
  const results=[]
  for (const file of readdirSync(dir).filter(f=>/^(arena|duel)-.*\.json$/.test(f))) {
    const {games,summary:z}=JSON.parse(readFileSync(join(dir,file),'utf8'))
    const duel=file.startsWith('duel-')
    const cfg=configuration({mode:'arena',players:['random','heuristic'],seed:z.seed,
      pairs:z.pairs+Number(duel),maxTurns,opening:Math.min(4,maxTurns-1)})
    const moves={place:0,step:0,jump:0,pass:0,stop:0}
    let wins=0,draws=0,black=0,decisions=0,margin=0,ended=0
    let taken=0, losingPasses=0, forcedLosses=0, turnedDown=0
    const student=tally(),opponent=tally()
    let gamesWithBigLoss=0,turns=0,passGames=0,repeatPass=0,lateLead=0,converted=0,earlyWins=0
    const opportunities=[]
    const phases=Array.from({length:5},(_,i)=>({turn:Math.floor(maxTurns*(i+1)/5),
      black:{margin:0,ahead:0},white:{margin:0,ahead:0}}))
    let forcedEndings=0
    let loss12=0,behind=0,reversed=0,behind180=0,reversed180=0
    for (const [i,g] of games.entries()) {
      const {opening}=schedule(cfg,i+(duel?2:0))
      const result=auditGame(g.actions,maxTurns)?.fields
      if (!result || g.id!==i || g.color!==1+i%2 ||
          opening.some((id,j)=>id!==g.actions[j]) ||
          Object.keys(result).some(k=>result[k]!==g.summary[k])) throw new Error(file+' game '+i)
      let s=createGame({maxTurns}), checked=false
      const losses=opponent.bigTakes
      const oldPass=student.avoidable
      let repeated=false,leading=false,phase=0,largeLoss=false
      const recordArea=()=>{
        const area=score(s.board)
        const diff=area.total[g.color]-area.total[other(g.color)]
        const side=phases[phase++][g.color===BLACK?'black':'white']
        side.margin+=diff
        side.ahead+=Number(diff>0)
        return diff
      }
      for (const [j,id] of g.actions.entries()) {
        while (!s.chain && s.turn===phases[phase]?.turn) {
          const margin=recordArea()
          if (margin<=-5 && margin>=-30) {
            if (phase===2) {
              behind++
              reversed+=Number(result.winner===g.color)
            } else if (phase===3) {
              behind180++
              reversed180+=Number(result.winner===g.color)
            }
          }
          if (phase===4) leading=margin>=10
        }
        if (result.reason==='passes' && result.winner && j>=g.actions.length-2 &&
            s.toPlay!==result.winner && choices(s).length===1) {
          forcedEndings++
        }
        if (duel && j>=opening.length && s.toPlay!==g.color && s.passStreak) {
          if (id!==PASS && winningPass(s)===PASS) throw new Error('Incumbent missed a win '+file)
          if (id===PASS && result.winner===g.color && choices(s).length>1)
            throw new Error('Incumbent volunteered a loss '+file)
        }
        if (j>=opening.length && s.toPlay===g.color) {
          moves[ACTIONS[id].type]++
          const win=winningPass(s)===PASS
          if (win && id===PASS) taken++
          if (win && id!==PASS) turnedDown++
          if (id===PASS && s.passStreak && result.winner && result.winner!==g.color) {
            if (choices(s).length===1) forcedLosses++
            else losingPasses++
          }
          if (!checked && id!==PASS && win) {
            // Identical prefix up to the first replacement. The replacement
            // terminates immediately, so no later opponent response is assumed.
            checked=true
            const candidate=auditGame([...g.actions.slice(0,j),PASS],maxTurns)?.fields
            if (candidate?.winner!==g.color || candidate.reason!=='passes') {
              throw new Error('Counterfactual pass did not win')
            }
            opportunities.push({game:i+1,decision:j+1,turn:s.turn+1,side:g.color,
              black:candidate.blackScore,white:candidate.whiteScore,actual:result.winner})
          }
        }
        const next=play(s,id)
        if (j>=opening.length) {
          const own=s.toPlay===g.color
          if (!own && !next.chain && next.last.captured.length>=12) largeLoss=true
          const prior=student.avoidable
          review(own?student:opponent,s,id,next)
          if (own && !next.chain) {
            const current=student.avoidable>prior
            if (repeated && current) repeatPass++
            repeated=current
          }
        }
        s=next
      }
      // Keep the same games in every colour average, including early finishes.
      while (phase<phases.length) recordArea()
      if (opponent.bigTakes>losses) gamesWithBigLoss++
      if (largeLoss) loss12++
      if (student.avoidable>oldPass) passGames++
      turns+=s.turn
      if (leading) {
        lateLead++
        if (result.winner===g.color) converted++
      }
      if (result.winner===g.color && s.terminal==='passes' && s.turn<maxTurns) earlyWins++
      if (result.winner===g.color) { wins++; if (g.color===BLACK) black++ }
      if (!result.winner) draws++
      if (s.terminal==='passes') ended++
      margin+=(g.color===BLACK?1:-1)*(result.blackScore-result.whiteScore)
      decisions+=g.actions.length
    }
    if (games.length!==2*z.pairs || wins!==z.wins || draws!==z.draws ||
        games.length-wins-draws!==z.losses || black!==z.blackWins || wins-black!==z.whiteWins ||
        (wins+.5*draws)/games.length!==z.score || (z.ended!=null && z.ended!==ended))
      throw new Error('Arena summary '+file)
    if ((duel || z.mode==='guarded') && (turnedDown || losingPasses))
      throw new Error('Endgame invariant '+file)
    const missedLosses=opportunities.filter(x=>x.actual && x.actual!==x.side).length
    const missedDraws=opportunities.filter(x=>!x.actual).length
    results.push({file,duel,games:games.length,decisions,wins,draws,ended,meanMargin:margin/games.length,moves,
      taken,turnedDown,losingPasses,forcedLosses,missedLosses,missedDraws,opportunities,
      student,opponent,gamesWithBigLoss,turns,passGames,repeatPass,lateLead,converted,earlyWins,phases,forcedEndings,
      loss12,behind,reversed,behind180,reversed180})
  }
  console.log(JSON.stringify(results))
} else if (process.argv[2]==='openings') {
  const pairs=Number(process.argv[3]), seed=Number(process.argv[4]), maxTurns=Number(process.argv[5])
  const config=configuration({mode:'arena',players:['random','heuristic'],seed,
    pairs,maxTurns,opening:Math.min(4,maxTurns-1)})
  console.log(JSON.stringify(Array.from({length:pairs},(_,i)=>schedule(config,2*i).opening)))
} else {
  const lines=createInterface({input:process.stdin,crlfDelay:Infinity})
  const maxTurns=Number(process.argv[2])
  const startM4=Number(process.argv[3]??Infinity)
  const mix=JSON.parse(process.argv[4]??'null')
  const partners={}
  const previous=tally()
  const endgame={games:0,replies:0,won:0,forcedLosses:0,draws:0,limits:0}
  let n=0, decisions=0, longest=0, examined=0, seeded=0, prefixDecisions=0, newExamined=0
  for await (const line of lines) {
    const row=JSON.parse(line)
    const result=auditGame(row.actions,maxTurns)
    if (!result || Object.keys(result.fields).some(k=>result.fields[k]!==row.summary[k])) {
      throw new Error('Independent settlement mismatch in game '+row.id)
    }
    let state=createGame({maxTurns})
    let seats
    if (mix && row.id>=mix.start) {
      const k=row.id-mix.start
      const expected=k%(mix.cycle??4)<2?0:mix.schedule[Math.floor(k/mix.actors)%mix.schedule.length]
      if (row.teacher!==expected || row.student!==(expected?1+k%2:0))
        throw new Error('Historical partner mismatch '+row.id)
      seats=partners[expected]??={games:0,black:0,white:0,student:tally(),teacher:tally(),wins:0,draws:0,losses:0}
      seats.games++
      if (expected) {
        seats[row.student===1?'black':'white']++
        seats[!result.fields.winner?'draws':result.fields.winner===row.student?'wins':'losses']++
      }
    }
    if (row.id>=startM4) {
      endgame.games++
      endgame.limits+=Number(row.summary.reason==='limit')
    }
    const hash=createHash('sha256')
    const offset=row.start?.offset??0
    if (row.start) {
      if (row.teacher && row.student!==row.start.side) throw new Error('Student not behind '+row.id)
      seeded++
      prefixDecisions+=offset
    }
    for (const [i,id] of row.actions.entries()) {
      if (i<offset) {
        state=play(state,id)
        continue
      }
      if (i===offset && row.start) checkStart(state,row.start)
      if (row.id>=startM4 && state.passStreak) {
        endgame.replies++
        if (winningPass(state)===PASS && id!==PASS) throw new Error('Missed forced win '+row.id)
        if (id===PASS) {
          if (row.summary.winner===state.toPlay) endgame.won++
          else if (!row.summary.winner) endgame.draws++
          else if (choices(state).length===1) endgame.forcedLosses++
          else throw new Error('Voluntary losing pass '+row.id)
        }
      }
      hash.update(Uint8Array.of(state.toPlay))
      if (row.trace || (i-offset)%32===0) {
        if (row.trace) newExamined++
        const obs=encode(state)
        for (const p of obs.planes) hash.update(p)
        hash.update(obs.mask)
        examined++
      }
      const next=play(state,id)
      if (seats) {
        const mine=!row.teacher || state.toPlay===row.student
        review(mine?seats.student:seats.teacher,state,id,next)
      } else if (mix && row.id>=Math.max(startM4,mix.start-192) && row.id<mix.start) {
        review(previous,state,id,next)
      }
      state=next
      if (state.last?.type==='jump') longest=Math.max(longest,state.last.path.length-1)
    }
    if (hash.digest('hex')!==row.sampleHash) throw new Error('Sample mismatch in game '+row.id)
    const label=targets(state,BLACK)
    if (row.value!==label.value || row.margin!==label.margin ||
        !label.ownership.every((x,i)=>x===row.ownership[i])) {
      throw new Error('Target mismatch in game '+row.id)
    }
    n++
    decisions+=row.actions.length-offset
  }
  for (const group of Object.values(partners)) {
    if (group.student.avoidable) throw new Error('Unproductive student pass with a safe gain')
  }
  console.log(JSON.stringify({games:n,decisions,longest,examined,endgame,partners,previous,seeded,prefixDecisions,newExamined}))
}
