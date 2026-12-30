// Search regression fixtures for the live rescue rule, without loading Torch.
import assert from 'node:assert/strict'
import {test} from 'node:test'
import {PASS,STOP,ACTION_COUNT,play,review} from '../engine/index.js'
import {replay} from '../ai/environment.js'
import {LiveTree,FinalTurn} from '../ai/m6/live_search.js'

// Black A1 is trapped. Its only liberty B2 cannot save it from B1/C1/C2/C3.
const trap=[0,1,118,3,119,4,60,5]
// H7 -> F9 -> D4 -> B2 captures A1. Each intermediate stop is only a draw.
const route=[1,0,4,120,5,118,18,115,52,116,42,60]

function search(actions,prior,limit=300,simulations=8){
  const tree=new LiveTree(replay(actions,limit),{seed:23,simulations},0,actions.length,true)
  const logits=new Float32Array(ACTION_COUNT).fill(-100)
  logits[prior]=100
  while(tree.pending){
    tree.inputs()
    tree.expand(logits,tree.pending===tree.root?-.875:-.25)
  }
  return tree
}

test('跟停按救棋结果，终局奖励回传根方，网络原值不被胜负覆盖',()=>{
  const tree=search([...trap,PASS],60)
  const verdict=review(play(tree.state,PASS))
  assert.deepEqual(verdict.remove,[0])
  assert.deepEqual(verdict.before.total.slice(1),[5,4])
  assert.deepEqual(verdict.after.total.slice(1),[4,6])
  assert.equal(tree.result().action,PASS)
  assert.deepEqual(tree.assessment(PASS),{value:-.875,chosen:1})
  assert.equal(tree.root.total,8)
})

test('有别的走法时，禁止停入败局，包括跟停和手数上限',()=>{
  for(const [actions,limit] of [[trap,300],[[...trap,6,PASS],300],[trap,9]]){
    const tree=search(actions,PASS,limit)
    assert.equal(tree.root.ids.includes(PASS),false)
    assert.notEqual(new FinalTurn().pick(tree),PASS)
  }
})

test('一个网络值属于己方或对手时，所选动作的 Q 始终换算到决策方视角',()=>{
  const next=search([],60,300,1)
  assert.deepEqual(next.assessment(60),{value:-.875,chosen:.25})
  const jump=search(route,971,300,1)
  assert.deepEqual(jump.assessment(971),{value:-.875,chosen:-.25})
  assert.equal(jump.assessment(PASS),undefined)
})

test('最后一手继续搜索转向连跳，首跳后直接停跳只能和棋',()=>{
  const last=new FinalTurn()
  const first=search([...route,971],STOP,13)
  assert.equal(first.result().action,STOP)
  assert.equal(review(play(first.state,STOP)).after.winner,0)
  assert.equal(last.pick(first),866)
  assert.equal(first.assessment(866),undefined)
  const second=search([...route,971,866],STOP,13)
  assert.equal(second.result().action,STOP)
  assert.equal(last.pick(second),776)
  const end=play(second.state,776)
  assert.deepEqual(end.last.path,[52,31,9,2])
  assert.deepEqual(end.last.captured,[0])
  assert.equal(end.terminal,'limit')
  assert.equal(review(end).after.winner,1)
})

test('最后一手复核找到树外胜着时不编造网络证据',()=>{
  const tree=search(route,PASS,13)
  assert.equal(tree.result().action,PASS)
  const better=new FinalTurn().pick(tree)
  assert.equal(better,2)
  assert.equal(review(play(tree.state,better)).after.winner,1)
  assert.equal(tree.assessment(better),undefined)
})
