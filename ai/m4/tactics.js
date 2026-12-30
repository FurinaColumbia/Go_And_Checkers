// Short, verifiable capture lines for training and independent diagnostics.
// A "forced" reply below means a legal placement capturing at least the
// threshold is available after EVERY full defense, not a forced game win.
import { ACTIONS, NEIGHBORS, PASS, STOP, play, illegalReason, score, other } from '../../engine/index.js'
import { inspect, choices } from '../environment.js'

export function capturePoint(s, minimum=12, info=inspect(s)) {
  if (s.chain || s.terminal) return -1
  for (let p=0;p<121;p++) {
    if (info.take[p]>=minimum && !illegalReason(s,p) &&
        play(s,p).last.captured.length>=minimum) return p
  }
  return -1
}

export function trapped(s, minimum=12, budget=320) {
  if (s.terminal || s.turn+2>s.maxTurns) return false
  function forced(pos) {
    const moves=choices(pos)
    // Account for stop, every possible continuation and superko. Any
    // incomplete proof, including a path budget exhaustion, is discarded.
    for (let i=moves.length-1;i>=0;i--) {
      if (--budget<0) return false
      const reply=play(pos,moves[i])
      if (reply.chain ? !forced(reply) : capturePoint(reply,minimum)<0) return false
    }
    return moves.length>0
  }
  return forced(s)
}

// Screen only legal placements on the two remaining liberties. A found
// attack is a witness. Failure to find one is not a general safety proof.
export function attackPoint(s, minimum=12, info=inspect(s)) {
  if (s.chain || s.terminal || s.turn+3>s.maxTurns) return -1
  const tested=new Set()
  for (let p=0;p<121;p++) {
    const h=info.head[p]
    if (h<0 || s.board[p]===s.toPlay || info.size[h]<minimum || info.libs[h]!==2) continue
    for (const q of NEIGHBORS[p]) {
      if (s.board[q] || tested.has(q)) continue
      tested.add(q)
      if (!illegalReason(s,q) && trapped(play(s,q),minimum)) return q
    }
  }
  return -1
}

export function margin(s,me=s.toPlay) {
  const a=score(s.board)
  return a.total[me]-a.total[other(me)]
}

// Immediate territory can be unstable. Discount it when a group has
// few liberties, and give credit for connecting stones or creating threats.
function pressure(s,info,me) {
  let total=0
  for (let h=0;h<121;h++) {
    if (info.head[h]!==h) continue
    const n=info.size[h],k=info.libs[h]
    const cost=k===1?Math.min(13,.9*n):k===2?Math.min(5,.24*n):k===3?Math.min(1.5,.07*n):0
    total+=s.board[h]===me?-cost:cost
  }
  return total
}

// Recommendations, not hard legality masks. Keep multiple alternatives
// within a small score band instead of labelling one arbitrary coordinate.
export function alternatives(s,ids,{guard=false,minimum=12}={}) {
  const me=s.toPlay, before=margin(s), prior=pressure(s,inspect(s),me)
  const bad=[],safe=[],ranked=[]
  let best=-Infinity
  for (const id of ids) {
    if (id===PASS) continue
    const next=play(s,id)
    // A live hop can have both good and bad completions. It is never
    // marked as a proven mistake just because stopping there would lose.
    const t=next.chain?play(next,STOP):next
    if (t.terminal) continue
    const info=inspect(t)
    if (capturePoint(t,minimum,info)>=0) continue
    if (guard && attackPoint(t,minimum,info)>=0) {
      if (!next.chain) bad.push(id)
      continue
    }
    const to=id===STOP?s.chain.at(-1):ACTIONS[id].to
    const h=info.head[to]
    const gain=margin(t,me)-before
    const attack=pressure(t,info,me)-prior
    const air=info.libs[h]
    const contact=NEIGHBORS[to].some(q=>t.board[q]===t.toPlay)
    const v=Math.max(-10,Math.min(gain,10))+.9*attack+.5*Math.min(t.last.captured.length,8)
      +.16*Math.min(air,6)+.45*Number(contact)-1.6*Number(air===1)
    if (air>=2 || t.last.captured.length || gain>1) safe.push(id)
    if (!next.chain && (gain>0 || attack>=1) && (air>=2 || t.last.captured.length)) {
      ranked.push([id,v])
      best=Math.max(best,v)
    }
  }
  const preferred=ranked.filter(([,v])=>v>=best-.85).map(([id])=>id)
  return {safe,bad,preferred}
}
