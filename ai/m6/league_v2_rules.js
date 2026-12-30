// Shared by the neural workers and the rule-only replay. No clock, model
// evaluation or resignation can change the settlement of the same record.
import {play,review,SIZE} from '../../engine/index.js'
import {FinalTurn} from './live_search.js'

const lastChain=s=>s.chain && s.turn+1===s.maxTurns

export function finalTurn(s,budget,saved){
  const plan=new FinalTurn()
  if(budget!==plan.remaining)throw Error('Unexpected final-turn budget')
  plan.deadline=Infinity
  if(!lastChain(s)){
    if(saved!==undefined)throw Error('Unexpected continuation plan')
    return plan
  }
  if(!saved || !Array.isArray(saved.line) || saved.line.length>SIZE ||
      !Number.isInteger(saved.remaining) || saved.remaining<0 || saved.remaining>budget)
    throw Error('Missing or invalid final-turn continuation')
  if(saved.line.length){
    const end=saved.line.reduce(play,s)
    if(!end.terminal)throw Error('Incomplete final-turn continuation')
    const winner=review(end).after.winner
    if(winner && winner!==s.toPlay)throw Error('Losing final-turn continuation')
  }
  plan.line=saved.line.slice()
  plan.remaining=saved.remaining
  return plan
}

export function continuation(s,plan){
  if(lastChain(s))return {line:plan.line,remaining:Math.max(0,plan.remaining)}
}

export function settle(s,raw){
  const v=review(s),a=v.after,b=v.before
  if(!s.terminal || !raw || s.turn!==raw.turns || s.terminal!==raw.reason ||
      s.captures[1]!==raw.blackCaptures || s.captures[2]!==raw.whiteCaptures ||
      b.winner!==raw.winner || b.total[1]!==raw.blackScore || b.total[2]!==raw.whiteScore ||
      b.neutral!==raw.neutral || a.total[1]+a.total[2]+a.neutral!==SIZE)
    throw Error('Independent result mismatch')
  const summary={...raw,winner:a.winner,blackScore:a.total[1],whiteScore:a.total[2],neutral:a.neutral}
  const settlement={removed:v.remove,contested:v.contested,before:b.total.slice(1),
    unknown:v.groups.filter(g=>g.status==='unknown').length}
  return {summary,settlement}
}
