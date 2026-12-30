import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import {
  ACTIONS, POINTS, PASS, STOP, SIZE, pointId as p, moveId,
  createGame, createPosition, legalActions, play, groupAt, score, restoreMatch
} from '../engine/index.js'
import { choices, inspect, encode, replay, randomStream, targets } from '../ai/environment.js'
import { AGENTS, decide, estimate, search } from '../ai/agents.js'
import { SYMMETRIES, augment, permute } from '../ai/symmetry.js'
import { configuration, game, schedule } from '../ai/games.js'
import { auditGame } from '../ai/audit.js'
import { aggregate } from '../ai/report.js'
import { turnOptions } from '../scripts/complexity.js'
import { witness } from '../scripts/positions.js'

const go=(a,b)=>moveId(p(a),p(b))
const example=name=>restoreMatch(readFileSync(new URL('../示例棋谱/'+name+'.json',import.meta.url),'utf8')).state
function setup(black,white) {
  const b=Array(SIZE).fill(0)
  for (const name of black) b[p(name)]=1
  for (const name of white) b[p(name)]=2
  return createPosition(b)
}

test('complete moves count alternative jump paths separately from final boards',()=>{
  assert.deepEqual(turnOptions(createGame()),{
    place:121,step:0,jump:0,start:122,boards:122,paths:122,longest:0
  })
  const triangle=setup(['I5','I6','H6','H7'],[])
  assert.ok(turnOptions(triangle).paths>turnOptions(triangle).boards)
  for (const s of [triangle,example('02-吃子停跳'),example('03-先提后判气')]) {
    const boards=new Set()
    let paths=0
    function explore(t) {
      for (const id of legalActions(t)) {
        const next=play(t,id)
        if (next.chain) explore(next)
        else { boards.add(next.board.join('')); paths++ }
      }
    }
    explore(s)
    const counts=turnOptions(s)
    assert.equal(counts.start,legalActions(s).length)
    assert.equal(counts.paths,paths)
    assert.equal(counts.boards,boards.size)
  }
})

test('the paired-point construction produces valid distinct 300-turn game histories',()=>{
  const games=new Set()
  for (let seed=0;seed<12;seed++) {
    const end=witness(seed)
    assert.equal(end.terminal,'limit')
    assert.equal(end.turn,300)
    assert.equal(new Set(end.history).size,301)
    assert.deepEqual(end.captures,[0,0,0])
    assert.equal(end.board.filter(Boolean).length,60)
    games.add(end.history.join('/'))
  }
  assert.equal(games.size,12)
})

test('group features, mask and unique liberties match the reference engine throughout seeded games',()=>{
  for (const seed of [12,144]) {
    let s=createGame()
    const rng=randomStream(seed)
    while (!s.terminal) {
      const info=inspect(s)
      const ids=choices(s,info)
      assert.deepEqual(ids,legalActions(s))
      for (let i=0;i<SIZE;i++) {
        if (info.head[i]!==i) continue
        const ref=groupAt(s.board,i)
        assert.equal(info.size[i],ref.members.length)
        assert.equal(info.libs[i],ref.liberties.length)
      }
      s=play(s,ids[Math.floor(rng()*ids.length)])
    }
    assert.deepEqual(choices(s),[])
    const t=targets(s,1), u=targets(s,2)
    assert.equal(t.margin,-u.margin)
    assert.equal(t.ownership.reduce((sum,x)=>sum+x,0),t.margin)
    assert.equal(t.value+u.value,0)
  }
})

test('all 12 transforms commute with jumping, side, legal masks, features, scores and action targets',()=>{
  assert.equal(new Set(SYMMETRIES.map(t=>t.points.join(','))).size,12)
  const actions=[60,61,53,120,go('I5','I7')]
  const start=replay(actions,300)
  const obs=encode(start)
  const final=replay([...actions,STOP,PASS,PASS],300)
  for (const [k,t] of SYMMETRIES.entries()) {
    assert.equal(t.actions[PASS],PASS)
    assert.equal(t.actions[STOP],STOP)
    for (const action of ACTIONS.filter(a=>a.type==='jump')) {
      assert.equal(ACTIONS[t.actions[action.id]].via,t.points[action.via])
    }
    const transformed=replay(actions.map(i=>t.actions[i]),300)
    const input=augment(obs,k)
    assert.deepEqual(input.mask,encode(transformed).mask)
    assert.deepEqual(input.planes,encode(transformed).planes)
    const end=replay([...actions.map(i=>t.actions[i]),STOP,PASS,PASS],300)
    assert.deepEqual(score(final.board).total,score(end.board).total)
    assert.deepEqual(permute(targets(final,1).ownership,t.points),targets(end,1).ownership)
  }
})

test('fast legality includes superko, simultaneous capture, suicide and the vacancy left on departure',()=>{
  const s=setup(['I5','H8'],['I6'])
  const old=play(play(play(s,go('I5','I7')),STOP),PASS)
  const step=play(play(s,go('I5','I4')),PASS)
  assert.ok(!choices(old).includes(go('I7','I5')))
  assert.ok(!choices(step).includes(go('I4','I5')))
  const b=setup(['C1','C2','C3'],['B1','B2'])
  const surrounded=setup(['C1'],['B1','B2'])
  assert.ok(choices(b).includes(0))
  assert.ok(!choices(surrounded).includes(go('C1','A1')))
  for (const pos of [s,step,b,surrounded,old]) assert.deepEqual(choices(pos),legalActions(pos))
})

test('guided search takes enemy groups before suicide check and ends a chain on capture',()=>{
  const capture=example('03-先提后判气')
  const turn=play(example('02-吃子停跳'),go('F9','D4'))
  for (const agent of ['greedy','heuristic','mcts']) {
    assert.equal(decide(capture,agent).action,p('A1'))
    const best=decide(turn,agent).action
    assert.equal(best,go('D4','B2'))
    const end=play(turn,best)
    assert.equal(end.chain,null)
    assert.equal(end.toPlay,2)
  }
})

test('a winning second pass is selected over greedy activity',()=>{
  const s=play(replay([60,0,61,1,62],300),PASS)
  assert.equal(score(s.board).winner,s.toPlay)
  for (const a of ['greedy','heuristic','mcts']) assert.equal(decide(s,a).action,PASS)
})

test('same-player jump backup preserves sign, stop flips it',()=>{
  const mid=play(setup(['I3','I4','I6','H8'],['Q1']),go('I3','I5'))
  const next=play(mid,go('I5','I7'))
  const end=play(mid,STOP)
  assert.equal(mid.toPlay,next.toPlay)
  assert.notEqual(mid.toPlay,end.toPlay)
  const tree=search(mid,{agent:'uct',rolloutSteps:0,simulations:2})
  assert.equal(tree.policy.length,2)
  assert.ok(estimate(next)>0)
  assert.equal(tree.policy.find(r=>r.action!==STOP).q,estimate(next))
  assert.equal(tree.policy.find(r=>r.action===STOP).q,-estimate(end))
})

test('pure rollout and guided MCTS expose visit policies and use exactly the requested budget',()=>{
  const s=replay([60,61,53,120,go('I5','I7')],8)
  for (const agent of ['uct','mcts']) {
    const a=search(s,{agent,simulations:24,rolloutSteps:'full'})
    assert.ok(a.depth>1)
    assert.equal(a.policy.reduce((m,x)=>m+x.visits,0),24)
    assert.ok(Math.abs(a.policy.reduce((m,x)=>m+x.prior,0)-1)<1e-7)
    assert.ok(a.policy.some(x=>x.action===a.action && x.visits>0))
    assert.ok(a.policy.every(x=>legalActions(s).includes(x.action)))
    assert.equal(search(s,{agent,cancelled:()=>true}),null)
    assert.ok(Math.abs(a.value)<=1)
    assert.deepEqual(a,search(s,{agent,simulations:24,rolloutSteps:'full'}))
  }
})

test('50 games per pairing, 25 color-swapped openings, schedule independent of parallelism',()=>{
  const c=configuration({mode:'arena'})
  assert.equal(c.games,500)
  const pairs=new Map(), starts=new Set()
  for (let i=0;i<c.games;i+=2) {
    const a=schedule(c,i),b=schedule(c,i+1)
    assert.equal(a.black,b.white)
    assert.equal(a.white,b.black)
    assert.deepEqual(a.opening,b.opening)
    starts.add(a.opening.join(','))
    const key=a.black+'/'+a.white
    pairs.set(key,(pairs.get(key)??0)+1)
  }
  assert.equal(pairs.size,10)
  assert.ok([...pairs.values()].every(n=>n===25))
  assert.equal(starts.size,25)
})

test('independent audit rejects corruption and validates all agents and report arithmetic',()=>{
  const c=configuration({mode:'arena',players:AGENTS,pairs:1,simulations:6,maxTurns:20})
  const games=Array.from({length:c.games},(_,i)=>game(c,i))
  for (const g of games) {
    const check=auditGame(g.actions,c.maxTurns)
    for (const [k,v] of Object.entries(check.fields)) assert.equal(v,g.summary[k])
  }
  const r=aggregate(c,games.map(g=>g.summary))
  assert.equal(r.ranking.reduce((n,p)=>n+p.games,0),c.games*2)
  assert.equal(r.blackWins+r.whiteWins+r.draws,c.games)
  assert.equal(r.ranking.reduce((n,p)=>n+p.wins,0),c.games-r.draws)
  assert.throws(()=>auditGame([60,60],300))
  assert.throws(()=>auditGame([PASS,PASS,0],300))
  assert.throws(()=>auditGame([60,61,53,120,go('I5','I7'),go('I7','I5')],300))
  assert.equal(POINTS.length,121)
})
