import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import {
  BLACK,WHITE,PASS,STOP,advance,createGame,groupAt,legalActions,matchResult,moveId,
  newMatch,pointId,rescue,resign,restoreMatch,review,score,serializeMatch,shouldResign,undo,matchReward
} from '../engine/index.js'

const example=name=>readFileSync(new URL('../示例棋谱/'+name+'.json',import.meta.url),'utf8')
const restore=data=>restoreMatch(JSON.stringify(data))
const rescueStart=()=>newMatch({rules:'rescue',maxTurns:200,autoResign:true})
const replay=name=>restoreMatch(example(name))
const e8='08-终局十四子判死',e9='09-一气连跳逃生'
test('普通双停与到限都按版本结算，判死复算不覆盖原盘',()=>{
  const modern=replay(e8)
  const classic=restore({...JSON.parse(example(e8)),format:'chiqi/1'})
  assert.equal(modern.state.terminal,'limit')
  assert.equal(modern.rules,'rescue')
  assert.equal(classic.rules,'classic')
  const before=modern.state.board.slice()
  const result=matchResult(modern)
  assert.deepEqual(matchResult(classic).total.slice(1),[70,51])
  assert.deepEqual(result.total.slice(1),[55,66])
  assert.equal(result.detail.remove.length,14)
  assert.equal(result.detail.groups[0].checked,41)
  assert.equal(result.winner,WHITE)
  assert.equal(matchReward(modern,WHITE),1)
  assert.equal(matchReward(classic,WHITE),-1)
  assert.deepEqual(modern.state.board,before)
  assert.equal(modern.state.history.at(-1),before.join(''))
  assert.deepEqual(modern.state.captures,classic.state.captures)
  assert.deepEqual(restoreMatch(serializeMatch(modern)),modern)
  const earlier=restore({...JSON.parse(example(e8)),maxTurns:300})
  const passes=advance(advance(earlier,PASS),PASS)
  assert.equal(passes.state.terminal,'passes')
  assert.deepEqual(matchResult(passes).total,result.total)
  assert.equal(matchResult(undo(passes)),null)
  assert.equal(matchResult(advance(advance(rescueStart(),PASS),PASS)).winner,0)
})

test('只剩一气仍可连跳脱身，检查中断留盘，半手不判死',()=>{
  let m=replay(e9)
  const p=pointId('J3'),g=groupAt(m.state.board,p)
  assert.deepEqual(g.liberties,[pointId('K3')])
  assert.equal(rescue(m.state,g).status,'saved')
  assert.equal(rescue(m.state,g,{budget:0}).status,'unknown')
  const path=['J3','H2','J1','L3','L1'].map(pointId)
  for(let i=1;i<path.length;i++){
    m=advance(m,moveId(path[i-1],path[i]))
    if(i===1){
      assert.ok(m.state.chain)
      assert.throws(()=>resign(m),/CHAIN_ONLY/)
      assert.deepEqual(restoreMatch(serializeMatch(m)),m)
      assert.deepEqual(undo(m),replay(e9))
    }
  }
  if(m.state.chain)m=advance(m,STOP)
  assert.equal(m.state.turn,128)
  assert.equal(groupAt(m.state.board,path.at(-1)).liberties.length,3)
})

test('玩家认输不消耗手数，恢复、悔棋及重新开局均不改动棋谱',()=>{
  for(const rules of ['rescue','classic']){
    let m=newMatch({rules,maxTurns:200,autoResign:rules==='rescue'})
    for(let i=0;i<2;i++){
      const r=resign(m)
      assert.equal(r.resigned,m.state.toPlay)
      assert.equal(r.state.terminal,'resign')
      assert.deepEqual(r.actions,m.actions)
      assert.equal(r.frames.at(-1),r.state)
      assert.deepEqual(r.state.history,m.state.history)
      assert.equal(r.state.turn,i)
      assert.equal(matchResult(r).winner,3-m.state.toPlay)
      assert.equal(matchReward(r,m.state.toPlay),-1)
      assert.equal(matchResult(r).margin,null)
      assert.equal(matchResult(r).detail,null)
      assert.deepEqual(legalActions(r.state),[])
      assert.deepEqual(restoreMatch(serializeMatch(r)),r)
      assert.throws(()=>advance(r,PASS),/GAME_OVER/)
      assert.throws(()=>resign(r),/GAME_OVER/)
      const u=undo(r)
      assert.deepEqual(u,{...m,autoResign:false})
      assert.equal(matchResult(u),null)
      m=advance(m,pointId(i?'H5':'I5'))
    }
  }
})

test('拒绝非行棋方认输、伪造证明和冒用格式，不信任导入分数',()=>{
  const base={format:'chiqi/2',maxTurns:200,actions:[]}
  for(const item of [{resigned:WHITE},{resigned:true},{resigned:0},{resigned:null},{autoResign:'true'},
    {rules:'other'},{assessment:{value:-1,chosen:-1}},{resigned:BLACK,assessment:{value:-1,chosen:-1}},
    {format:'chiqi/1',resigned:BLACK},{format:'chiqi/1',autoResign:true},
    {actions:[PASS,PASS],resigned:BLACK}]){
    assert.throws(()=>restore({...base,...item}))
  }
  const modern=restore({...JSON.parse(example(e8)),winner:BLACK,total:[0,121,0],remove:[]})
  assert.equal(matchResult(modern).winner,WHITE)
  assert.throws(()=>resign(modern))
  assert.deepEqual(score(createGame().board).total,[0,0,0])
})

test('没有真实负面评估不能触发自动认输，经典对局不自动认输',()=>{
  const a={value:-.91,chosen:-.95}
  for(const m of [newMatch(),rescueStart(),replay(e8),replay(e9)]){
    assert.equal(shouldResign(m),false)
    assert.equal(shouldResign(m,a),false)
    assert.throws(()=>resign(m,a))
  }
  const r=review(replay(e8).state,{budget:1})
  assert.deepEqual(r.before,r.after)
  assert.equal(r.groups[0].status,'unknown')
})

test('大幅落后仍须网络和搜索均悲观，认输凭据可验证且能原样续弈',()=>{
  const start=replay('10-白方是否认输')
  const a={value:-.93,chosen:-.91}
  assert.equal(start.state.turn,193)
  assert.equal(shouldResign(start,a),true)
  for(const v of [null,{},false,{value:-.79,chosen:-1},{value:-1,chosen:-.6},
                  {value:-1,chosen:-1.1},{value:NaN,chosen:-1},{value:-1,chosen:'-1'}]){
    assert.equal(shouldResign(start,v),false)
  }
  assert.equal(shouldResign({...start,autoResign:false},a),false)
  const end=resign(start,a)
  assert.equal(end.resigned,WHITE)
  assert.deepEqual(restoreMatch(serializeMatch(end)),end)
  assert.equal(undo(end).autoResign,false)
  assert.equal(shouldResign(undo(end),a),false)
  assert.equal(matchReward(undo(end),BLACK),0)
  assert.throws(()=>restore({...JSON.parse(serializeMatch(end)),assessment:{value:-.99,chosen:1}}))
})
