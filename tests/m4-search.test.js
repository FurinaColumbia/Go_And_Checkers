import { strict as assert } from 'node:assert'
import test from 'node:test'
import { createPosition, ACTION_COUNT, PASS, STOP, play, moveId, pointId, score } from '../engine/index.js'
import { choices, replay } from '../ai/environment.js'
import { endgame, EndgameTree } from '../ai/m4/search.js'
import { exposed, defensiveMoves } from '../ai/m4/defense.js'

function search(state, biased, evaluation=true) {
  const t = new EndgameTree(state,{simulations:16,seed:42},0,0,evaluation)
  const logits = new Float32Array(ACTION_COUNT).fill(-60)
  logits[biased] = 60
  while (t.pending) {
    t.inputs()
    t.expand(logits,-.9)
  }
  return t.result()
}

test('M4 secures a winning reply as both colours, even with bad priors and root noise',()=>{
  for (const start of [[60,0,61,1,62,PASS],[0,60,1,61,PASS,62,2,63,PASS]]) {
    const s = replay(start,300)
    assert.equal(score(s.board).winner,s.toPlay)
    assert.equal(endgame(s,choices(s)).reason,'reply')
    for (const mode of [true,false]) assert.deepEqual(search(s,10,mode),{action:PASS,counts:[PASS,16]})
  }
})

test('M4 does not hand over a win, force a draw or call a first pass a win too soon',()=>{
  assert.notEqual(search(replay([60],300),PASS).action,PASS)
  const behind = replay([60,0,61,1,62,PASS,63,2,PASS],300)
  assert.equal(score(behind.board).winner,1)
  assert.equal(behind.toPlay,2)
  assert.notEqual(search(behind,PASS).action,PASS)
  const drawn = replay([PASS],300)
  assert.deepEqual(endgame(drawn,choices(drawn)).ids,choices(drawn))
  const lead = replay([60,0,61,PASS,62,1],300)
  assert.equal(score(lead.board).winner,lead.toPlay)
  assert.equal(endgame(lead,choices(lead)).proven,undefined)
})

test('M4 keeps STOP separate from PASS and can win by reaching the turn limit',()=>{
  const cells=Array(121).fill(0)
  for (const p of ['I3','I4','I6','H8']) cells[pointId(p)]=1
  const s=play(createPosition(cells),moveId(pointId('I3'),pointId('I5')))
  assert.ok(s.chain)
  assert.deepEqual(endgame(s,choices(s)).ids,choices(s))
  assert.equal(search(s,STOP).action,STOP)
  const last=replay([60,0,61,PASS,62,1],7)
  assert.equal(score(last.board).winner,last.toPlay)
  assert.equal(search(last,9).action,PASS)
})

test('M4 recognises a forced second pass and never filters the sole legal action',()=>{
  const cells=Array(121).fill(1)
  cells[0]=cells[120]=0
  const s=createPosition(cells)
  assert.equal(endgame(s,choices(s)).reason,'forced')
  const reply=play(s,PASS)
  assert.deepEqual(choices(reply),[PASS])
  assert.deepEqual(endgame(reply,choices(reply)).ids,[PASS])
  assert.equal(search(reply,10).action,PASS)
})

test('optional defense checks the next legal placement and respects the turn boundary',()=>{
  const s=replay([0,1],300)
  const t=play(s,60)
  assert.equal(exposed(t,1),true)
  assert.equal(exposed(t,20),false)
  assert.equal(exposed(play(replay([0,1],3),60),1),false)
  const ids=choices(s)
  const safe=defensiveMoves(s,ids,1)
  assert.ok(!safe.includes(60) && safe.includes(2))
  assert.deepEqual(defensiveMoves(s,[60,PASS],1),[60,PASS])
  const cells=Array(121).fill(0)
  for (const p of ['I3','I4','I6']) cells[pointId(p)]=1
  const mid=play(createPosition(cells),moveId(pointId('I3'),pointId('I5')))
  assert.ok(mid.chain)
  assert.equal(exposed(mid,1),false)
})
