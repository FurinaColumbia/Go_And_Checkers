import {
  ACTIONS, PASS, STOP, SIZE, NEIGHBORS, play, score, reward, illegalReason
} from '../engine/index.js'
import { choices, inspect, randomStream } from './environment.js'

export const AGENTS = Object.freeze(['random','greedy','heuristic','uct','mcts'])
const sample = (list, rng) => list[Math.floor(rng()*list.length)]

// In rollouts only: rejection sampling is uniform over valid action IDs,
// even when the number of legal placements and jumps is very different.
function randomAction(s, rng) {
  if (!s.chain) {
    for (let tries=0; tries<32; tries++) {
      const id = Math.floor(rng()*ACTIONS.length)
      if (!illegalReason(s,id)) return id
    }
  }
  return sample(choices(s), rng)
}

// A static leaf evaluation, always relative to the player about to act.
// The exact area rule is used only at terminal nodes. On a near-empty
// board one isolated stone could otherwise claim all 121 points.
export function estimate(s, info) {
  if (s.terminal) return reward(s, s.toPlay)
  info ??= inspect(s)
  let balance = 0
  const b = s.board
  for (let i=0; i<SIZE; i++) {
    if (b[i]) {
      if (info.head[i] !== i) continue
      const n = info.size[i], air = info.libs[i]
      const strength = n * (air === 1 ? .18 : air === 2 ? .72 : 1) + .035*Math.min(air,8)
      balance += b[i] === s.toPlay ? strength : -strength
    } else {
      let colors = 0
      for (const j of NEIGHBORS[i]) colors |= b[j]
      if (colors === 1 || colors === 2) {
        balance += (colors === s.toPlay ? 1 : -1) * (info.empty[i] ? .105 : .72)
      }
    }
  }
  return Math.tanh(balance / 12)
}

// Priors steer exploration only. Neither captures nor liberties change the
// final reward. On movement, departure may save the group we hoped to take.
function priority(s, info, id, greedy) {
  if (id === STOP) return greedy ? 0 : .15
  if (id === PASS) {
    if (s.passStreak || s.turn+1 === s.maxTurns) {
      const w = score(s.board).winner
      if (w === s.toPlay) return 100
      if (w) return -100
    }
    return -5
  }
  const {from,to} = ACTIONS[id]
  const c=s.toPlay, b=s.board
  let taken = info.take[to]
  if (taken && from>=0) {
    const child = play(s,id)
    taken = child.captures[c]-s.captures[c]
  }
  const src = from < 0 ? -1 : info.head[from]
  const saves = Math.max(info.save[to],src>=0 && info.libs[src]===1 ? 1 : 0)
  if (greedy) return taken*1000 + saves*2 + (from < 0 ? 1 : 0)
  let friendly = 0, enemy = 0, attack = 0, support = 0
  for (const n of NEIGHBORS[to]) {
    if (n===from || !b[n]) continue
    const g=info.head[n]
    if (b[n]===c) {
      friendly++
      if (g !== src) support = Math.max(support,info.libs[g]-1)
    } else {
      enemy++
      if (info.libs[g] === 2) attack = Math.max(attack,Math.sqrt(info.size[g]))
    }
  }
  const air = Math.max(support,info.empty[to] + (ACTIONS[id].type === 'step' ? 1 : 0))
  const risk = !taken && air < 2 ? 3.4 : 0
  const development = from<0 ? 1.35 : 0
  return 5.8*Math.sqrt(taken) + 3.45*Math.sqrt(saves) + 1.65*attack + development
    + .14*Math.min(air,5) + .14*enemy + .09*friendly - risk
}

function pickBest(s, info, ids, rng, greedy) {
  let best=-Infinity, action, ties=0
  for (const id of ids) {
    const x=priority(s,info,id,greedy)
    if (x>best) { best=x; action=id; ties=1 }
    else if (x === best && rng()<1/(++ties)) action=id
  }
  return action
}

// Return a value from another player's point of view. Several decisions
// within the same jump chain may all belong to the same player.
export const perspective = (value, from, to) => from === to ? value : -value

function rollout(start, count, rng, cancelled) {
  let s=start
  for (let i=0; !s.terminal && (count==='full' || i<count); i++) {
    if ((i & 31) === 0 && cancelled()) return null
    s=play(s,randomAction(s,rng))
  }
  return perspective(estimate(s),s.toPlay,start.toPlay)
}

function node(s) {
  return {s,visits:0,total:0,ids:null,children:[],priors:null,base:0}
}

function expand(n, uct, rng) {
  const info=inspect(n.s)
  const ids=n.ids=choices(n.s,info)
  n.base=estimate(n.s,info)
  if (uct) {
    // Shuffle once so widening does not prefer small action IDs.
    for (let i=ids.length-1; i>0; i--) {
      const k=Math.floor(rng()*(i+1))
      const tmp=ids[k]
      ids[k]=ids[i]
      ids[i]=tmp
    }
    return
  }
  const p=n.priors=new Float64Array(ids.length)
  let peak=-Infinity, norm=0
  for (let i=0; i<ids.length; i++) {
    p[i]=priority(n.s,info,ids[i],false)
    peak=Math.max(peak,p[i])
  }
  for (let i=0;i<p.length;i++) norm += p[i]=Math.exp((p[i]-peak)/.82)
  for (let i=0;i<p.length;i++) p[i]=.98*p[i]/norm + .02/p.length
}

function q(n,child) {
  return perspective(child.total/child.visits,child.s.toPlay,n.s.toPlay)
}

function select(n, uct, rng) {
  const limit=uct ? Math.min(n.ids.length,1+Math.floor(1.65*Math.sqrt(n.visits))) : n.ids.length
  const coeff=uct ? Math.sqrt(2*Math.log(n.visits+1)) : 1.65*Math.sqrt(n.visits+1)
  let best=-Infinity, index=0, ties=0
  for (let i=0;i<limit;i++) {
    const child=n.children[i]
    if (uct && !child) return i
    const visits=child?.visits ?? 0
    const value=child ? q(n,child) : n.base-.035
    const bonus=uct ? coeff/Math.sqrt(visits) : coeff*n.priors[i]/(1+visits)
    const x=value+bonus
    if (x>best) { best=x; index=i; ties=1 }
    else if (x===best && rng()<1/(++ties)) index=i
  }
  return index
}

export function search(state, {
  agent='mcts', simulations=32, rolloutSteps=6, rng=randomStream(1), cancelled=()=>false
} = {}) {
  if (state.terminal) throw new RangeError('GAME_OVER')
  if (!['uct','mcts'].includes(agent)) throw new RangeError('BAD_SEARCH')
  if (!Number.isInteger(simulations) || simulations<1 || simulations>65536) throw new RangeError('BAD_SIMULATIONS')
  if (rolloutSteps!=='full' && (!Number.isInteger(rolloutSteps) || rolloutSteps<0)) throw new RangeError('BAD_ROLLOUT')
  const uct=agent==='uct'
  const root=node(state)
  expand(root,uct,rng)
  let depth=0, nodes=1
  for (let j=0;j<simulations;j++) {
    if (cancelled()) return null
    const path=[root]
    let n=root
    while (!n.s.terminal) {
      if (!n.ids) expand(n,uct,rng)
      const i=select(n,uct,rng)
      const fresh=!n.children[i]
      if (fresh) {
        n.children[i]=node(play(n.s,n.ids[i]))
        nodes++
      }
      n=n.children[i]
      path.push(n)
      if (fresh) break
    }
    depth=Math.max(depth,path.length-1)
    const leaf=uct ? rollout(n.s,rolloutSteps,rng,cancelled) : estimate(n.s)
    if (leaf===null) return null
    for (const p of path) {
      p.visits++
      p.total += perspective(leaf,n.s.toPlay,p.s.toPlay)
    }
  }
  const policy=root.ids.map((action,i)=>{
    const child=root.children[i]
    return {action, visits:child?.visits ?? 0, q:child ? q(root,child) : null,
      prior:uct ? 1/root.ids.length : root.priors[i]}
  })
  const ranked=policy.filter(a=>a.visits).sort((a,b)=>b.visits-a.visits || b.q-a.q || b.prior-a.prior)
  return {action:ranked[0].action,policy,value:root.total/root.visits,depth,nodes,simulations}
}

export function decide(s, agent, options={}) {
  if (s.terminal) throw new RangeError('GAME_OVER')
  if (!AGENTS.includes(agent)) throw new RangeError('UNKNOWN_AGENT')
  const rng=options.rng ?? randomStream(1)
  if (agent==='uct' || agent==='mcts') return search(s,{...options,agent,rng})
  const info=inspect(s)
  const ids=choices(s,info)
  const action=agent==='random' ? sample(ids,rng) : pickBest(s,info,ids,rng,agent==='greedy')
  return {action,simulations:0,nodes:0,depth:0}
}
