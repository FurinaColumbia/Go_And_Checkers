// node tests/m6-resign-audit.js
// Rebuild the first eligible position in every archived M6-01 game. The
// stored network scores are observations, not the source of eligibility.
// tests/m6-resign-replay.py can independently repeat their CPU inference.
import assert from 'node:assert/strict'
import {createHash} from 'node:crypto'
import {readFileSync,writeFileSync} from 'node:fs'
import {
  POINTS,restoreMatch,serializeMatch,play,review,concessionWindow,shouldResign,
  resign,matchResult,undo
} from '../engine/index.js'
import {auditGame} from '../ai/audit.js'

const folder=new URL('../ai/m6/',import.meta.url)
const source=name=>new URL(name,folder)
const load=file=>JSON.parse(readFileSync(file,'utf8'))
const sha=body=>createHash('sha256').update(body).digest('hex')
function read(name,digest){
  const bytes=readFileSync(source(name))
  if(digest)assert.equal(sha(bytes),digest,name)
  return JSON.parse(bytes)
}
const label='M6-01'
const groups=[['round-160',160,240],['round-200',200,240],['round-01',300,240],['challenge-01',300,320]]
const output=source('resign-audit.json')
const [mode='verify',answersFile,positionsFile]=process.argv.slice(2)
assert(['verify','--cases','--build'].includes(mode))
const build=mode==='--build'
if(build)assert(answersFile && positionsFile,'--build requires captured responses and their input positions')
const saved=build?null:load(output)
const observed=build?load(answersFile):Object.fromEntries(saved.cases.map(c=>[c.key,c]))
const inputs=build?new Map(load(positionsFile).map(c=>[c.key,c])):null
const index=read('results/index.json')
const bundle=read('bundle/manifest.json',index.bundle)
const roster=read('bundle/models/roster.json',bundle.files['models/roster.json'])
for(const obj of [index,bundle,roster])assert.equal(obj.label,label)

const models={}
for(const [kind,steps] of Object.entries({
  candidates:{Luna:9501,Terra:2288,Sol:512,Astra:512},
  initial:{Luna:8989,Terra:1776,Sol:0,Astra:0}
})){
  for(const [tier,step] of Object.entries(steps)){
    const q=roster[kind][tier]
    assert.equal(q.step,step)
    assert.equal(q.tier,tier)
    assert.match(q.sha256,/^[0-9a-f]{64}$/)
    const path='models/'+q.sha256+'.pt'
    assert.equal(bundle.files[path],q.sha256)
    assert.equal(sha(readFileSync(source('bundle/'+path))),q.sha256)
    models[tier+(kind==='initial'?'-old':'')]={tier,step,sha256:q.sha256}
  }
}

// Independent geometry and flood fill. Count each liberty only once.
const adjacent=POINTS.map(p=>POINTS.filter(q=>(p.x-q.x)**2+3*(p.y-q.y)**2===4).map(q=>q.id))
function inspect(board){
  const seen=new Set(),points=[0,0,0],weak=new Set()
  for(const [i,color] of board.entries()){
    if(seen.has(i))continue
    seen.add(i)
    const component=[i],libs=new Set()
    let border=0
    for(const p of component)for(const q of adjacent[p]){
      if(board[q]!==color){
        border|=board[q]
        if(!board[q])libs.add(q)
      }else if(!seen.has(q)){
        seen.add(q)
        component.push(q)
      }
    }
    if(color && component.length>=8 && libs.size<=3)weak.add(color)
    points[color || (border===3?0:border)]+=component.length
  }
  return {points,weak,winner:points[1]===points[2]?0:points[1]>points[2]?1:2}
}

function settled(s){
  const result=review(s)
  const board=s.board.slice()
  for(const i of result.remove){
    assert(board[i])
    board[i]=0
  }
  const area=inspect(board)
  assert.deepEqual(area.points,[result.after.neutral,...result.after.total.slice(1)])
  assert.equal(area.winner,result.after.winner)
  return {...area,uncertain:result.contested || result.groups.some(g=>g.status==='unknown')}
}

function firstWindow(m){
  const seen=[]
  const at=t=>seen[t]??=inspect(m.frames[t].board)
  for(let t=120;t<m.state.turn;t++){
    const state=m.frames[t], us=state.toPlay, them=3-us
    let possible=!state.passStreak && state.maxTurns-t>2
    for(let i=t;possible && i>t-20;i--){
      const {points}=at(i)
      possible=points[them]-points[us]>=50
    }
    if(possible && (at(t).points[0]>4 || at(t).weak.has(them)))possible=false
    if(possible){
      const {points,uncertain}=settled(state)
      possible=!uncertain && points[them]-points[us]>=50
    }
    const prefix={state,frames:m.frames.slice(0,t+1),rules:'rescue',autoResign:true}
    assert.equal(concessionWindow(prefix),possible,'Eligibility differs at turn '+t)
    if(possible)return t
  }
  return null
}

const results=()=>({draw:0,black:0,white:0})
const counts=()=>({games:0,turns:0,original:results(),settled:results(),winnerChanges:0,
  windows:0,evidence:0,initial:0,candidates:0,wouldResign:0,savedTurns:0,
  disagreedOriginal:0,disagreedSettled:0,differentReplies:0})
const totals=counts(),series={},cases=[],requests=[]
const color=['draw','black','white']
for(const [name,limit,size] of groups){
  const path='league/'+name+'/'
  const checked=file=>{
    const expected=index.files[path+file]
    assert(expected)
    return read('results/'+path+file,expected)
  }
  const archive=checked('games.json'), plan=checked('manifest.json')
  assert.equal(archive.games.length,size)
  assert.equal(archive.maxTurns,limit)
  assert.equal(plan.label,label)
  assert.equal(plan.maxTurns,limit)
  assert.equal(plan.name,name)
  assert.equal(plan.simulations,32)
  for(const [seat,entry] of Object.entries(plan.models)){
    for(const field of ['tier','step','sha256'])assert.equal(entry[field],models[seat][field])
  }
  const group=series[name]={maxTurns:limit,gamesSha256:index.files[path+'games.json'],...counts()}
  for(const [i,g] of archive.games.entries()){
    assert.equal(g.id,i)
    assert.deepEqual(auditGame(g.actions,limit).fields,g.summary)
    const m=restoreMatch(JSON.stringify({format:'chiqi/2',maxTurns:limit,actions:g.actions,autoResign:true}))
    const originalWinner=g.summary.winner, settledWinner=settled(m.state).winner
    assert.equal(m.state.turn,g.summary.turns)
    assert.equal(m.state.terminal,g.summary.reason)
    assert.equal(inspect(m.state.board).winner,originalWinner)
    for(const s of [group,totals]){
      s.games++
      s.turns+=m.state.turn
      s.original[color[originalWinner]]++
      s.settled[color[settledWinner]]++
      if(originalWinner!==settledWinner)s.winnerChanges++
    }
    const turn=firstWindow(m)
    if(turn===null)continue
    const key=name+'-'+(i+1), state=m.frames[turn], side=state.toPlay
    const seat=side===1?g.black:g.white,kind=seat.endsWith('-old')?'initial':'candidates'
    const model=models[seat],item=observed[key]
    assert(item,key+' missing evidence')
    const record={format:'chiqi/2',maxTurns:limit,actions:m.actions.slice(0,m.ends[turn])}
    const start=restoreMatch(JSON.stringify({...record,autoResign:true}))
    assert.equal(start.state.turn,turn)
    assert.deepEqual(start.state,state)
    if(build){
      assert.deepEqual(inputs.get(key),{key,seat,record,t:turn,kind,sha256:model.sha256,tier:model.tier,
        score:inspect(state.board).points.slice(1)})
      for(const field of ['tier','step','sha256'])assert.equal(item[field],model[field],key)
      assert.equal(item.simulations,32)
    }
    const reply=build?item.actions:item.reply
    const {value,chosen}=build?item.assessment:item
    assert([value,chosen].every(v=>Number.isFinite(v)&&Math.abs(v)<=1))
    let s=state
    for(const action of reply){
      assert.equal(s.turn,turn)
      s=play(s,action)
    }
    assert.equal(s.turn,turn+1)
    assert.equal(s.chain,null)
    const assessment={value,chosen}
    const wouldResign=value<=-.8 && chosen<=-.8
    assert.equal(shouldResign(start,assessment),wouldResign)
    assert.equal(shouldResign(start,null),false)
    const savedTurns=wouldResign?m.state.turn-turn:0
    if(wouldResign){
      const restored=restoreMatch(serializeMatch(resign(start,assessment)))
      assert.equal(restored.state.turn,turn)
      assert.equal(restored.resigned,side)
      assert.equal(matchResult(restored).winner,3-side)
      assert.deepEqual(undo(restored).state,state)
    }
    const archived=m.actions.slice(m.ends[turn],m.ends[turn+1])
    for(const a of [group,totals]){
      a.windows++
      a.evidence++
      a[kind]++
      if(archived.join()!==reply.join())a.differentReplies++
      if(wouldResign){
        a.wouldResign++
        a.savedTurns+=savedTurns
        if(originalWinner!==3-side)a.disagreedOriginal++
        if(settledWinner!==3-side)a.disagreedSettled++
      }
    }
    cases.push({key,turn,seat,side,value,chosen,reply,wouldResign,originalWinner,settledWinner,savedTurns})
    if(mode==='--cases')requests.push({key,kind,record,...model,assessment,reply})
  }
}
assert.deepEqual(Object.keys(observed).sort(),cases.map(c=>c.key).sort())
if(inputs)assert.equal(inputs.size,cases.length)
assert.equal(totals.games,1040)
const header={format:'chiqi/resign-audit/1',label,device:'cpu',simulations:32,
  sampling:'first eligible turn per archived game',scores:'original and post-rescue continuation of the recorded game',
  modelManifest:index.bundle,models,totals,series,casesSha256:sha(JSON.stringify(cases))}
if(build){
  const text=JSON.stringify(header,null,2).slice(0,-2)+',\n  "cases": [\n'+
    cases.map(c=>'    '+JSON.stringify(c)).join(',\n')+'\n  ]\n}\n'
  writeFileSync(output,text,{flag:'wx'})
}else assert.deepEqual(saved,{...header,cases})
if(mode==='--cases')process.stdout.write(JSON.stringify(requests))
else{
  console.table(Object.fromEntries([...Object.entries(series),['合计',totals]].map(([name,q])=>[name,
    {'局数':q.games,'首个窗口':q.windows,'双估值':q.evidence,'会认输':q.wouldResign,'可省手数':q.savedTurns,
      '与原胜负冲突':q.disagreedOriginal,'与判死后冲突':q.disagreedSettled,'下一手不同':q.differentReplies}])))
  console.log('基于历史续弈回查。未在新版规则下重赛，网络复算见 tests/m6-resign-replay.py。')
}
