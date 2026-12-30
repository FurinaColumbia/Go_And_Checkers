// The evaluation worker receives only starting actions, never model answers.
import {readFileSync} from 'node:fs'
import {isDeepStrictEqual} from 'node:util'
import {PASS, play, score, legalActions} from '../../engine/index.js'
import {choices, replay} from '../environment.js'
import {auditGame} from '../audit.js'
import {winningPass} from '../m3/endgame.js'
import {gainMove} from '../m4/practice.js'
import {attackPoint, capturePoint, margin} from '../m4/tactics.js'

function insist(ok, message) {
  if (!ok) throw new Error(message)
}
function *moves(s, prefix=[]) {
  for (const action of legalActions(s)) {
    const t=play(s, action), line=prefix.concat(action)
    if (t.chain) yield* moves(t,line)
    else yield line
  }
}
function start(q, exam) {
  const s=replay(q.actions,300)
  insist(!s.terminal && s.turn+Number(exam)===q.turn, 'Invalid start turn')
  if (exam) insist(s.toPlay===q.color, 'Wrong side for exam')
  else insist(!s.chain && margin(s,q.color)===q.start, 'Wrong continuation start')
  return s
}
function bank(data) {
  let exact=0, critical=0
  for (const q of data.exam) {
    const s=start(q,true)
    if (q.options) {
      const expected=q.options.map(a=>a[0].join(',')).sort()
      const actual=Array.from(moves(s), line=>line.join(',')).sort()
      const scores=q.options.map(a=>a[1])
      insist(isDeepStrictEqual(expected,actual) && q.best===Math.max(...scores) &&
        q.worst===Math.min(...scores) && !s.chain && s.turn>=297, 'Invalid endgame options')
      if (q.kind==='exact' && q.best!==q.worst) {
        exact++
        if (q.best>0 && q.worst<=0) critical++
      }
    }
    if (q.kind.endsWith('pass')) {
      insist(s.passStreak===1 && choices(s).includes(PASS) &&
        (q.kind==='winpass')===(score(s.board).winner===s.toPlay), 'Wrong pass label')
    }
    if (q.kind==='emergency') {
      insist(!s.chain && capturePoint(play(s,PASS))>=0 && choices(s).some(id=>{
        if (id===PASS) return false
        const t=play(s,id)
        return !t.chain && !t.terminal && capturePoint(t)<0
      }), 'Unverified emergency')
    }
  }
  for (const q of data.white) {
    const s=start(q,false)
    insist(s.turn===121 && q.color===2 && s.toPlay===2, 'Wrong white start')
  }
  for (const q of data.restart) {
    const s=start(q,false)
    insist(s.turn===120 && q.start>=-30 && q.start<=-5, 'Wrong restart')
  }
  insist(exact===420 && critical===48, 'Archived endgame count mismatch')
  return {exam:data.exam.length,exact,critical,white:data.white.length,restart:data.restart.length}
}

function answer({q,actions}) {
  const s=start(q,true)
  let t=s
  for (const id of actions) {
    insist(t.turn===s.turn, 'Multiple turns in an answer')
    t=play(t,id)
  }
  if (t.chain && t.turn===s.turn) return null
  insist(!t.chain && t.turn===s.turn+1, 'Incomplete answer')
  const out={actions,margin:margin(t,q.color)}
  if (q.kind==='threat'||q.kind==='emergency') {
    const immediate=capturePoint(t)
    const delayed=immediate<0 ? attackPoint(t) : -1
    out.immediate=immediate>=0
    out.delayed=delayed>=0
    out.witness=immediate>=0?immediate:delayed
  } else if (q.kind==='risk') {
    let maxTake=0
    for (const id of choices(t)) {
      const after=play(t,id)
      if (!after.chain) maxTake=Math.max(maxTake,after.last.captured.length)
    }
    out.maxTake=maxTake
  }
  if (q.options) {
    const found=q.options.find(([line])=>isDeepStrictEqual(line,actions))
    insist(found,'Move missing from the exact solution')
    out.guarantee=found[1]
  }
  return out
}

function game({q, actions, summary}) {
  let s=start(q,false), lost=0, mid=null, avoidable=0, first=0
  for (const action of actions) {
    if (!s.chain && s.passStreak && winningPass(s)===PASS) insist(action===PASS,'Declined winning pass')
    if (action===PASS) {
      const ids=choices(s), lead=score(s.board).winner
      insist(!lead || lead===s.toPlay || ids.length===1,'Losing pass')
      if (s.toPlay===q.color && !s.passStreak) {
        first++
        if (gainMove(s,ids)>=0) avoidable++
      }
    }
    const t=play(s,action)
    if (!t.chain && s.toPlay!==q.color && t.last.captured.length>=12) lost++
    if (!t.chain && t.turn===180) mid=margin(t,q.color)
    s=t
  }
  const fields=auditGame(q.actions.concat(actions),300)?.fields??null
  insist(isDeepStrictEqual(fields,summary), 'Independent rules audit failed')
  if (!summary) {
    insist(!s.terminal,'Missing settlement')
    return null
  }
  const area=score(s.board)
  insist(s.terminal===summary.reason && s.turn===summary.turns && area.winner===summary.winner &&
    area.total[1]===summary.blackScore && area.total[2]===summary.whiteScore &&
    s.captures[1]===summary.blackCaptures && s.captures[2]===summary.whiteCaptures, 'Settlement mismatch')
  const final=margin(s,q.color)
  return {actions,summary,mid:mid??final,margin:final,lost,first,avoidable}
}

const input=JSON.parse(readFileSync(0,'utf8'))
const mode=process.argv[2]
insist(['bank','answers','games'].includes(mode),'Unknown diagnostic')
const result=mode==='bank'?bank(input):input.map(mode==='answers'?answer:game)
process.stdout.write(JSON.stringify(result))
