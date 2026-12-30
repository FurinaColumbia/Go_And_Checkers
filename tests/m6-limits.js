// Binary actor for tests/m6_limits.py. With two file arguments it is an
// independent, network-free replay check: node tests/m6-limits.js games.json manifest.json
import assert from 'node:assert/strict'
import {createHash} from 'node:crypto'
import {readFileSync,readSync,writeSync} from 'node:fs'
import {
  ACTION_COUNT,SIZE,BLACK,advance,matchResult,newMatch,resign,restoreMatch,
  score,serializeMatch,shouldResign
} from '../engine/index.js'
import {CHANNELS} from '../ai/environment.js'
import {LiveTree,FinalTurn} from '../ai/m6/live_search.js'

const tiers=['Luna','Terra','Sol','Astra']
const limits=[160,200]
const seat=(g,color)=>color===BLACK?g.black:g.white
const start=g=>g.actions.reduce(advance,newMatch({maxTurns:g.maxTurns,rules:'rescue',autoResign:true}))

function summary(match) {
  const s=match.state, r=matchResult(match)
  assert.ok(s.terminal && !s.chain && r)
  return {reason:s.terminal,turns:s.turn,winner:r.winner,margin:r.margin,
    blackScore:r.total[1],whiteScore:r.total[2],neutral:r.neutral,
    blackCaptures:s.captures[1],whiteCaptures:s.captures[2],removed:r.detail?.remove.length??0}
}

// Same framed little-endian transport and batch shape as the league actors.
function read(n) {
  const b=Buffer.allocUnsafe(n)
  for(let i=0;i<n;) {
    const length=readSync(0,b,i,n-i)
    if(!length)process.exit(0)
    i+=length
  }
  return b
}
function receive(){return JSON.parse(read(read(4).readUInt32LE()).toString())}
function emit(msg,planes) {
  const body=planes?Buffer.from(planes.buffer,planes.byteOffset,planes.byteLength):Buffer.alloc(0)
  const header=Buffer.from(JSON.stringify({...msg,bytes:body.length})), length=Buffer.alloc(4)
  length.writeUInt32LE(header.length)
  for(const b of [length,header,body]) {
    for(let i=0;i<b.length;)i+=writeSync(1,b,i,Math.min(65536,b.length-i))
  }
}

function tick(games,config) {
  for(const g of games) {
    const m=g.match, s=m.state
    // Live service requests always have stream 0. The batch ID is only for routing.
    g.owner=seat(g,s.toPlay)
    g.owners+=g.owner[0]
    if(!s.chain || !g.final)g.final=new FinalTurn()
    g.tree=new LiveTree(s,{...config,maxTurns:s.maxTurns,endgame:true,opponent:'random'},0,m.actions.length,true)
  }
  for(;;) {
    const pending=games.filter(g=>g.tree.pending)
    if(!pending.length)break
    const x=new Float32Array(pending.length*CHANNELS.length*SIZE)
    let offset=0
    for(const g of pending) {
      g.leaves++
      for(const plane of g.tree.inputs()) {
        x.set(plane,offset)
        offset+=SIZE
      }
    }
    // The same root network evaluates every leaf, even when the leaf is an opponent node.
    emit({kind:'leaf',ids:pending.map(g=>g.id),owners:pending.map(g=>g.owner)},x)
    const msg=receive()
    assert.equal(msg.op,'predict')
    assert.equal(msg.bytes,pending.length*(ACTION_COUNT+1)*4)
    const b=read(msg.bytes), output=new Float32Array(b.buffer,b.byteOffset,b.length/4)
    for(const [i,g] of pending.entries()) {
      const at=i*(ACTION_COUNT+1)
      g.tree.expand(output.subarray(at,at+ACTION_COUNT),output[at+ACTION_COUNT])
    }
  }
  const moves=[]
  for(const g of games) {
    const m=g.match, action=g.final.pick(g.tree)
    // A continuation cannot supply a new resignation assessment. The declaration
    // replaces the proposed turn without adding an action to the public record.
    const assessment=m.state.chain?undefined:g.tree.assessment(action)
    const next=shouldResign(m,assessment)?resign(m,assessment):advance(m,action)
    g.tree=null
    g.match=next
    let fields=null
    if(next.state.terminal) {
      fields={...summary(next),owners:g.owners,leaves:g.leaves}
      if(next.resigned)Object.assign(fields,{resigned:next.resigned,assessment:next.assessment})
    }
    moves.push({id:g.id,action:next.resigned?null:action,summary:fields})
  }
  emit({kind:'moved',moves})
}

function worker() {
  let games=[],config
  for(;;) {
    const msg=receive()
    if(msg.op==='reset') {
      config=msg.config
      games=msg.games.map(g=>({...g,match:start(g),owners:'',leaves:0}))
      assert.ok(games.every(g=>!g.match.state.terminal && g.black!==g.white))
      emit({ok:true})
    } else if(msg.op==='tick') {
      tick(games,config)
      games=games.filter(g=>!g.match.state.terminal)
    } else throw Error('未知对弈消息')
  }
}

// Rebuild the paired schedule independently of the Python league scheduler.
function schedule(plan) {
  assert.deepEqual([plan.format,plan.mode,plan.kind,plan.maxTurns,plan.simulations,plan.pairs,plan.seed],
    ['chiqi/m6-league/1','round','candidates',200,32,20,20261230])
  assert.deepEqual(Object.keys(plan.models).sort(),[...tiers].sort())
  assert.equal(new Set(tiers.map(t=>plan.models[t].sha256)).size,4)
  for(const name of tiers) {
    const model=plan.models[name]
    assert.equal(model.tier,name)
    assert.match(model.sha256,/^[a-f0-9]{64}$/)
    assert.ok(Number.isSafeInteger(model.step) && model.step>=0 && Number.isSafeInteger(model.parameters) && model.parameters>0)
  }
  const fixtures=tiers.flatMap((a,i)=>tiers.slice(i+1).map(b=>[a,b]))
  assert.deepEqual(plan.fixtures,fixtures)
  assert.equal(plan.groups.length,1)
  const deck=plan.groups[0].positions
  assert.equal(deck.length,20)
  const assigned=[], openings=new Set()
  for(const {actions} of deck.slice(0,4)) {
    assert.equal(actions.length,4)
    assert.ok(actions.every(a=>Number.isInteger(a)&&a>=0&&a<SIZE))
    openings.add(start({actions,maxTurns:160}).state.board.join(''))
    for(const [a,b] of fixtures)for(const [black,white] of [[a,b],[b,a]]) {
      const number=assigned.length/2+1
      for(const maxTurns of limits)assigned.push({number,black,white,maxTurns,actions})
    }
  }
  assert.equal(openings.size,4)
  assert.equal(assigned.length,96)
  return assigned
}

function verifyGame(g,id,expected) {
  const {record,number,black,white}=g
  assert.deepEqual([g.id,number,black,white,record.maxTurns],[id,expected.number,expected.black,expected.white,expected.maxTurns])
  assert.deepEqual(record.actions.slice(0,4),expected.actions)
  const m=restoreMatch(JSON.stringify(record))
  assert.ok(m.rules==='rescue' && m.autoResign && m.state.terminal && !m.state.chain)
  assert.deepEqual(JSON.parse(serializeMatch(m)),record)
  if(m.resigned) {
    const live=restoreMatch(JSON.stringify({format:'chiqi/2',autoResign:true,maxTurns:record.maxTurns,actions:record.actions}))
    assert.ok(shouldResign(live,record.assessment))
    assert.equal(m.resigned,live.state.toPlay)
    assert.equal(live.state.turn,m.state.turn)
  }
  const {owners,leaves,...fields}=g.summary
  assert.deepEqual(fields,summary(m),'重放结算不符，记录 '+id)
  assert.equal(fields.blackScore+fields.whiteScore+fields.neutral,SIZE)
  // Count each neural decision (including each hop and chain stop) against
  // the side that actually played the completed turn. Initials are unique.
  let trace=''
  for(let t=5;t<=m.state.turn;t++)trace+=seat(g,m.frames[t].last.player)[0].repeat(m.ends[t]-m.ends[t-1])
  if(m.resigned)trace+=seat(g,m.resigned)[0]
  assert.equal(owners,trace,'搜索模型归属不符，记录 '+id)
  assert.ok(Number.isSafeInteger(leaves)&&leaves>=trace.length&&leaves<=33*trace.length)
  return {...g,match:m}
}

const ratio=(n,d)=>d?n+'/'+d+' ('+(100*n/d).toFixed(1)+'%)':'无样本'
function report(games,limit) {
  const n=games.length
  let open=0, dense=0, turns=0, tail=0, motion=0, back=0, flat=0, big=0, removed=0
  const reasons={passes:0,limit:0,resign:0}, wins=[0,0,0]
  for(const {match:m,summary:r} of games) {
    const end=m.state, empty=end.board.filter(c=>!c).length
    open+=empty
    dense+=Number(empty<=12)
    turns+=end.turn
    reasons[end.terminal]++
    wins[r.winner]++
    removed+=Number(r.removed>0)
    // Match duration.js: count completed turns, not action IDs. Use the
    // original board before adjudication for density and single-turn changes.
    for(let t=Math.max(1,end.turn-19);t<=end.turn;t++) {
      tail++
      const move=m.frames[t].last, path=move.path, previous=m.frames[t-2]?.last?.path
      big+=Number(move.captured.length>=12)
      if(path.length<2)continue
      motion++
      const a=score(m.frames[t-1].board), b=score(m.frames[t].board)
      flat+=Number(a.total[1]===b.total[1] && a.total[2]===b.total[2])
      if(previous?.length>1&&previous[0]===path.at(-1)&&previous.at(-1)===path[0])back++
    }
  }
  console.log(limit+' 手共 '+n+' 局，平均 '+(turns/n).toFixed(1)+' 手，限手 '+reasons.limit+'、双停 '+reasons.passes+
    '、认输 '+reasons.resign+'，移除死子 '+removed+' 局，黑胜 / 白胜 / 平 '+[wins[1],wins[2],wins[0]].join('/'))
  console.log('  终局原盘平均空位 '+(open/n).toFixed(2)+'，占用 '+(100*(1-open/n/SIZE)).toFixed(1)+'%，空位不超过 12 个 '+ratio(dense,n))
  console.log('  末 20 手挪棋 '+ratio(motion,tail)+'，折返 '+ratio(back,tail)+'，挪棋后双方分数不变 '+ratio(flat,motion)+'，单手提至少 12 子 '+big+' 次')
}

function compare(short,long) {
  let same=0,changed=0,flips=0,active=0,cutChanged=0,cutFlips=0
  const diff=[],reversals=[]
  for(const [i,a] of short.entries()) {
    const b=long[i], w=a.summary.winner, v=b.summary.winner
    if(w!==v) {
      changed++
      if(w && v)flips++
      diff.push(a.number)
    }
    const m=b.match
    const prefix=m.actions.slice(0,m.ends[Math.min(160,m.state.turn)])
    if(a.record.actions.length===prefix.length && a.record.actions.every((id,j)=>id===prefix[j]))same++
    if(m.state.turn<=160)continue
    active++
    const cut=restoreMatch(JSON.stringify({format:'chiqi/2',autoResign:true,maxTurns:160,actions:prefix}))
    const first=matchResult(cut).winner
    if(first!==v) {
      cutChanged++
      if(first && v) {cutFlips++; reversals.push(b.number)}
    }
  }
  console.log('真实配对，胜负或平局不同 '+ratio(changed,short.length)+'，其中胜负互换 '+flips+
    ' 对。截至第 160 手的动作序列相同 '+ratio(same,short.length)+'。不同结果的配对编号 '+(diff.join(',')||'无'))
  console.log('仅重算 200 手组中走过第 160 手的棋谱，按第 160 手判死结算与终局不同 '+ratio(cutChanged,active)+
    '，其中落后方翻盘 '+cutFlips+' 局，编号 '+(reversals.join(',')||'无'))
  for(const name of tiers) {
    const line=batch=>{
      const played=batch.filter(g=>g.black===name || g.white===name)
      assert.equal(played.length,24)
      const wins=played.filter(g=>g.summary.winner && seat(g,g.summary.winner)===name).length
      const draws=played.filter(g=>!g.summary.winner).length
      return [wins,draws,24-wins-draws].join('/')+' 胜率 '+(100*wins/24).toFixed(1)+'%'
    }
    console.log(name+' 胜/平/负，160 手 '+line(short)+'，200 手 '+line(long))
  }
}

function audit(file,manifest) {
  const raw=readFileSync(manifest), plan=JSON.parse(raw), expected=schedule(plan)
  const data=JSON.parse(readFileSync(file==='-'?0:file))
  assert.equal(data.format,'chiqi/m6-live-comparison/1')
  assert.equal(data.plan,createHash('sha256').update(raw).digest('hex'))
  assert.deepEqual(data.models,plan.models)
  assert.equal(data.simulations,plan.simulations)
  assert.equal(data.seed,plan.seed)
  assert.equal(data.games.length,expected.length)
  const games=data.games.map((g,i)=>verifyGame(g,i,expected[i]))
  assert.equal(data.leaves,games.reduce((n,g)=>n+g.summary.leaves,0))
  console.log('96 局重放通过，4 组固定开局、换色、模型清单和决策归属、认输条件、判死与胜负一致。每次决策搜索 32 次。')
  const [short,long]=limits.map(limit=>games.filter(g=>g.record.maxTurns===limit))
  report(short,160)
  report(long,200)
  compare(short,long)
}

const args=process.argv.slice(2)
if(!args.length) {
  try {worker()} catch(error) {emit({error:error.stack})}
} else if(args.length===1 && args[0]==='--check-plan')schedule(JSON.parse(readFileSync(0)))
else if(args.length===2)audit(...args)
else throw Error('请提供对照棋谱和原始循环赛清单')
