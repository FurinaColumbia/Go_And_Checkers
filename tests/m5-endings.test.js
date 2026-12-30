import assert from 'node:assert/strict'
import test from 'node:test'
import {createGame, createPosition, play, pointId, legalActions, moveId, PASS, STOP, score} from '../engine/index.js'
import {solve,SearchLimit} from '../ai/m5/endings.js'
import {targets} from '../ai/m5/lessons.js'
import {escapes} from '../ai/m5/traps.js'

// Deliberately slow reference enumerator. No alpha-beta or merging.
function value(s,player){
  if (s.terminal) {
    const a=score(s.board).total
    return a[player]-a[3-player]
  }
  const values=legalActions(s).map(id=>value(play(s,id),player))
  return s.toPlay===player ? Math.max(...values) : Math.min(...values)
}
test('M5 scores a full jump as one turn and checks the reply after stopping',()=>{
  const cells=Array(121).fill(0)
  for (const p of ['I3','I4','I6','H8']) cells[pointId(p)]=2
  const s=createPosition(cells,{toPlay:2,maxTurns:2})
  const first=moveId(pointId('I3'),pointId('I5'))
  const second=moveId(pointId('I5'),pointId('I7'))
  const result=solve(s)
  assert.throws(()=>solve(s,1),SearchLimit)
  assert.equal(escapes(s,0),null)
  // An initial jump inherits its best full continuation; stopping is a
  // separate decision. Multiple equal roots stay positive.
  const longer=result.options.find(o=>o.line[0]===first && o.line[1]===second).line
  const labels=targets(s,[{line:[first,STOP],margin:-9},{line:longer,margin:1},{line:[PASS],margin:1},{line:[0],margin:-4}])
  assert.equal(labels[0].best,1)
  assert.deepEqual(labels[0].scores,[[first,1],[PASS,1],[0,-4]])
  assert.deepEqual(labels[1].scores,[[STOP,-9],[second,1]])
  for (const id of [STOP,second]) {
    const answers=result.options.filter(x=>x.line[0]===first&&x.line[1]===id)
    assert.ok(answers.length>0)
    for (const {line,margin} of answers) {
      const next=line.reduce(play,s)
      assert.equal(next.turn,1)
      assert.equal(margin,value(next,s.toPlay))
    }
  }
  assert.throws(()=>solve(play(s,first)))
})
test('M5 supports consecutive passes, turn limits and both colours',()=>{
  const s=play(createGame({maxTurns:2}),PASS)
  const r=solve(s)
  assert.equal(r.best,121)
  assert.equal(r.worst,0)
  assert.equal(r.options.find(o=>o.line[0]===PASS).margin,0)
  assert.throws(()=>solve(play(s,PASS)))
  assert.throws(()=>solve(createGame({maxTurns:4})))
})
test('M5 three-turn scores agree with an unpruned full tree on a crowded board',()=>{
  const cells=Array.from({length:121},(_,i)=>i<60?1:2)
  for(const p of [1,19,59,60,61,98,116])cells[p]=0
  const s=createPosition(cells,{maxTurns:3})
  const result=solve(s)
  for (const {line,margin} of result.options) {
    const next=line.reduce(play,s)
    assert.equal(margin,value(next,1))
  }
  assert.ok(result.options.length>7)
})
