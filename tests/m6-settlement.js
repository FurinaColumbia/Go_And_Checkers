// Exhaustive cross-check using only the public engine. In particular this
// reference never relies on the shared-last-liberty shortcut in settlement.js.
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {dirname,join} from 'node:path'
import {groupAt,legalActions,play,pointId,restoreMatch,score} from '../engine/index.js'
import {review,threatened,rescue} from '../engine/settlement.js'

const file=process.argv[2]||'ai/m6/results/league/round-200/games.json'
const read=f=>JSON.parse(readFileSync(f,'utf8'))
const {games}=read(file)
assert.equal(read(file).maxTurns,200)
assert.equal(games.length,240)
const record=(g,maxTurns=200)=>restoreMatch(JSON.stringify({format:'chiqi/1',maxTurns,actions:g.actions}))

function* complete(s){
  for(const id of legalActions(s)){
    const next=play(s,id)
    if(next.chain)yield* complete(next)
    else yield next
  }
}
function reference(state,group){
  const s={...state,toPlay:group.color,maxTurns:state.turn+2,terminal:null,passStreak:0}
  const tried=new Set()
  let safe=false
  for(const defense of complete(s)){
    const key=defense.board.join('')
    if(tried.has(key))continue
    tried.add(key)
    const path=defense.last.path
    const targets=group.members.map(p=>path.length>1&&path[0]===p?path.at(-1):p)
    let canTake=false
    for(const attack of complete(defense)){
      if(targets.every(p=>attack.last.captured.includes(p))){canTake=true;break}
    }
    if(!canTake){
      safe=true
      break
    }
  }
  return {status:safe?'saved':'forced',boards:tried.size}
}
const replay=record(games[175]).state
const one=groupAt(replay.board,pointId('L7'))
assert.equal(one.members.length,14)
assert.deepEqual(one.liberties,[pointId('N1')])
assert.equal(rescue(replay,one,{budget:1}).status,'unknown')
assert.deepEqual(review(replay,{budget:1}).remove,[])
assert.equal(replay.terminal,'limit')
const verdict=review(replay)
assert.equal(verdict.groups[0].checked,41)
assert.deepEqual(verdict.before.total.slice(1),[70,51])
assert.deepEqual(verdict.after.total.slice(1),[55,66])
assert.deepEqual(score(replay.board),verdict.before)

const jump=record(games[55]).frames[127]
assert.deepEqual(groupAt(jump.board,pointId('J3')).liberties,[pointId('K3')])
assert.equal(rescue(jump,groupAt(jump.board,pointId('J3'))).status,'saved')
const saved=record(games[55]).frames[128]
assert.deepEqual(saved.last.path,['J3','H2','J1','L3','L1'].map(pointId))
assert.equal(groupAt(saved.board,pointId('L1')).liberties.length,3)

function crossCheck(f,expected){
  const data=read(f)
  const maxTurns=data.maxTurns??data.config?.maxTurns
  let checked=0,forced=0,conflicts=0,scored=0,changes=0
  for(const [i,g] of data.games.entries()){
    const s=record(g,maxTurns).state,result=review(s)
    assert.equal(result.groups.length,threatened(s.board).length)
    for(const q of result.groups){
      const other=reference(s,q)
      assert.equal(q.status,other.status,f+' 第 '+(i+1)+' 局')
      if(other.status==='forced'){
        assert.equal(q.checked,other.boards)
        forced++
      }
      checked++
    }
    if(result.contested){
      assert.deepEqual(result.remove,[])
      conflicts++
    }
    if(result.remove.length)scored++
    if(result.before.winner!==result.after.winner)changes++
    if(data.rules==='rescue'||g.rules==='rescue'){
      assert.deepEqual(result.after.total.slice(1),[g.summary.blackScore,g.summary.whiteScore])
      assert.equal(result.after.winner,g.summary.winner)
    }
  }
  console.log('独立枚举通过',f,{checked,forced,conflicts,scored,changes})
  if(expected)assert.deepEqual([checked,forced,conflicts,scored,changes],expected)
}
crossCheck(file,[103,83,5,61,1])
if(!process.argv[2]){
  const folder=dirname(dirname(file))
  crossCheck(join(folder,'round-160/games.json'),[136,103,10,73,7])
  crossCheck(join(folder,'round-01/games.json'),[44,29,0,28,1])
  crossCheck(join(folder,'challenge-01/games.json'),[46,28,0,27,0])
}
for(const extra of process.argv.slice(3))crossCheck(extra)
