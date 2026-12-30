import { strict as assert } from 'node:assert'
import test from 'node:test'
import { ACTION_COUNT, pointId, moveId, createPosition, legalActions,
  play, STOP, PASS, BLACK, WHITE } from '../engine/index.js'
import { replay } from '../ai/environment.js'
import { Tree } from '../ai/m3/search.js'
import { emptyTrace, traceSearch } from '../ai/m4/starts.js'
import { winningPass } from '../ai/m3/endgame.js'

const move=(from,to)=>moveId(pointId(from),pointId(to))
function chain() {
  const cells=Array(121).fill(0)
  for (const p of ['I3','I4','I6','H8']) cells[pointId(p)]=BLACK
  cells[pointId('Q1')]=WHITE
  return play(createPosition(cells),move('I3','I5'))
}

function force(tree,action,value=0) {
  const logits=new Float32Array(ACTION_COUNT).fill(-50)
  logits[action]=50
  tree.inputs()
  tree.expand(logits,value)
}

test('network leaf backup keeps sign across hops and changes sign on stop',()=>{
  for (const id of [move('I5','I7'),STOP]) {
    const tree=new Tree(chain(),{simulations:1,seed:1},0,4,true)
    force(tree,id)
    assert.equal(tree.pending.state.toPlay,id===STOP?WHITE:BLACK)
    force(tree,PASS,.75)
    assert.equal(tree.root.total,id===STOP?-.75:.75)
    assert.deepEqual(tree.result(),{action:id,counts:[id,1]})
  }
})

test('depth is measured in completed turns, tracing preserves PUCT choices',()=>{
  const state=chain()
  const run=(n,trace)=>{
    const t=new Tree(state,{simulations:n,seed:11},12,8,true)
    if(trace) traceSearch(t,trace,1)
    while(t.pending) {
      const a=t.pending===t.root?move('I5','I7'):t.pending.state.chain?STOP:PASS
      force(t,a)
    }
    return t.result()
  }
  const trace=emptyTrace()
  assert.deepEqual(run(32,emptyTrace()),run(32))
  // Four visits on the forced line are a hop, stop, pass and pass.
  assert.deepEqual(run(4,trace),run(4))
  assert.equal(trace.roots,1)
  assert.equal(trace.short,0)
  assert.equal(trace.full,3)
  assert.equal(trace.deeper,1)
  assert.equal(trace.peak,3)
})

test('a terminal pass is evaluated by the rules without a neural leaf',()=>{
  const s=play(replay([60,0,61,1,62],300),PASS)
  const tree=new Tree(s,{simulations:8,seed:2},2,6,true)
  force(tree,PASS)
  assert.equal(tree.pending,null)
  assert.deepEqual(tree.result(),{action:PASS,counts:[PASS,8]})
  assert.equal(tree.root.total,8)
})

test('optional pass shortcut only takes a confirmed win after an opponent pass',()=>{
  const s=replay([60,0,61,1,62],300)
  const winner=play(s,PASS)
  assert.equal(winningPass(winner),PASS)
  for(const t of [s, chain(), replay([PASS],300), replay([PASS,0,PASS,1,60,2,61,PASS],300),
    play(winner,PASS)]) assert.equal(winningPass(t),null)
})

test('noise, visit samples and policies are reproducible from the decision prefix',()=>{
  const s=chain()
  const simulate=()=>{
    const tree=new Tree(s,{simulations:24,seed:82},6,19)
    while (tree.pending) force(tree,PASS)
    const {action,counts}=tree.result()
    let sum=0
    for(let i=0;i<counts.length;i+=2) {
      assert.ok(legalActions(s).includes(counts[i]))
      sum+=counts[i+1]
    }
    assert.equal(sum,24)
    assert.ok(legalActions(s).includes(action))
    return [action,counts,tree.root.priors]
  }
  assert.deepEqual(simulate(),simulate())
})
