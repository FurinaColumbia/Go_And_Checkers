// Independent decision-level minimax. Never group a jump with the other player's reply.
import {readFileSync} from 'node:fs'
import {play,legalActions,score,other} from '../../engine/index.js'
import {replay,choices} from '../environment.js'
import {capturePoint} from '../m4/tactics.js'
import {probe} from './traps.js'
import {signature} from './lessons.js'

const totals={exact:0,guards:0,proven:0,defenses:0,rescues:0,leaves:0,chain:0}
function exact(s,player,alpha,beta){
  if(s.terminal){
    totals.leaves++
    const p=score(s.board).total
    return p[player]-p[other(player)]
  }
  let best=s.toPlay===player?-122:122
  for(const a of choices(s)){
    const child=exact(play(s,a),player,alpha,beta)
    if(s.toPlay===player){
      best=Math.max(best,child)
      alpha=Math.max(alpha,best)
    }else{
      best=Math.min(best,child)
      beta=Math.min(beta,best)
    }
    if(alpha>=beta)break
  }
  return best
}
function defend(s){
  for(const id of legalActions(s)){
    const n=play(s,id)
    if(n.chain)defend(n)
    else{
      const take=capturePoint(n)
      if(take<0 || play(n,take).last.captured.length<12)throw new Error('Defense refutes witness')
      totals.defenses++
    }
  }
}
for(const q of JSON.parse(readFileSync(0,'utf8'))){
  const s=replay(q.actions,300)
  if(s.toPlay!==q.side || s.turn!==q.turn || signature(s)!==q.key || s.terminal)throw new Error('Question mismatch')
  if(s.chain)totals.chain++
  if(q.scores){
    if(s.turn<297 || s.turn>299)throw new Error('Horizon')
    const expected=new Map(q.scores)
    const ids=legalActions(s)
    if(expected.size!==ids.length || q.best!==Math.max(...expected.values()))throw new Error('Missing actions')
    for(const a of ids){
      if(exact(play(s,a),s.toPlay,-122,122)!==expected.get(a))throw new Error('Bad minimax target')
    }
    totals.exact++
  }else{
    for(const [j,id] of q.bad.entries()){
      const t=play(s,id)
      if(t.chain || t.terminal || capturePoint(t)>=0)throw new Error('Not a delayed threat')
      const strike=play(t,q.witness[j])
      if(strike.chain || strike.terminal || q.witness[j]>=121)throw new Error('Invalid threat')
      defend(strike)
      totals.proven++
    }
    for(const a of q.good){
      const next=play(s,a)
      if(next.chain || next.terminal || probe(next)!==-1)throw new Error('Unverified escape')
      totals.rescues++
    }
    totals.guards++
  }
}
console.log(JSON.stringify(totals))
