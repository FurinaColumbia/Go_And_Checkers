// node ai/m6/live_compare.js [output.html]
// Only the frozen records, public opening manifest and bundled replay engine
// supply the results. No optimizer, inference process or browser server.
import assert from 'node:assert/strict'
import {createHash} from 'node:crypto'
import {readFileSync,writeFileSync} from 'node:fs'
import {runInNewContext} from 'node:vm'

const read=name=>readFileSync(new URL(name,import.meta.url),'utf8')
const hash=text=>createHash('sha256').update(text).digest('hex')
const raw=read('live-games.json'), manifest=read('results/league/round-200/manifest.json')
const source=JSON.parse(raw), plan=JSON.parse(manifest)
const {script}=JSON.parse(read('replay.json'))
// Execute the same shipped copy of the rules the offline reader will use.
const rules=runInNewContext(script+'\nRules',Object.create(null),{timeout:2000})
const tiers=['Luna','Terra','Sol','Astra']
const fixtures=tiers.flatMap((a,i)=>tiers.slice(i+1).map(b=>[a,b]))
const limits=[160,200]
assert.deepEqual([plan.label,plan.mode,plan.kind,plan.maxTurns,plan.simulations,plan.pairs],
  ['M6-01','round','candidates',200,32,20])
assert.deepEqual(plan.fixtures,fixtures)
assert.deepEqual([source.format,source.plan,source.seed,source.simulations,source.games.length],
  ['chiqi/m6-live-comparison/1',hash(manifest),plan.seed,32,96])
assert.deepEqual(source.models,plan.models)
assert.deepEqual(Object.keys(plan.models).sort(),[...tiers].sort())
const openings=plan.groups[0].positions.slice(0,4).map(p=>p.actions)
assert.equal(new Set(openings.map(x=>x.join(','))).size,4)
assert.ok(openings.every(x=>x.length===4 && x.every(a=>Number.isInteger(a)&&a>=0&&a<rules.SIZE)))

const batches=limits.map(limit=>({
  limit,turns:0,open:0,dense:0,wins:[0,0,0],passes:0,resign:0,capped:0,
  removed:0,removedGames:0,adjusted:0,changed:0,tail:0,motion:0,flat:0,back:0,large:0,
  place:0,step:0,jump:0,pass:0,
  tiers:Object.fromEntries(tiers.map(t=>[t,[0,0,0]]))
}))
const pairs=[]
const compare={changed:0,flipped:0,early:0,active:0,cutChanged:0,cutFlipped:0}
const sameScore=(a,b)=>a.total[1]===b.total[1] && a.total[2]===b.total[2]
const model=(g,side)=>side===1?g.black:g.white
let leaves=0

function replay(id,pair,stats) {
  const g=source.games[id], r=g.record
  assert.deepEqual([g.id,g.number,g.black,g.white,r.format,r.maxTurns,r.autoResign],
    [id,pair.number,pair.black,pair.white,'chiqi/2',stats.limit,true])
  assert.deepEqual(r.actions.slice(0,4),openings[pair.opening-1])
  const m=rules.restoreMatch(JSON.stringify(r)), s=m.state
  assert.ok(s.terminal && !s.chain && m.rules==='rescue')
  assert.deepEqual(JSON.parse(rules.serializeMatch(m)),r)
  if(m.resigned)assert.ok(m.assessment)
  const result=rules.matchResult(m), rawScore=rules.score(s.board)
  const removed=result.detail?.remove.length??0
  const {owners,leaves:count,...fields}=g.summary
  assert.deepEqual(fields,{
    reason:s.terminal,turns:s.turn,winner:result.winner,margin:result.margin,
    blackScore:result.total[1],whiteScore:result.total[2],neutral:result.neutral,
    blackCaptures:s.captures[1],whiteCaptures:s.captures[2],removed
  })
  let trace=''
  for(let t=5;t<=s.turn;t++)trace+=model(g,m.frames[t].last.player)[0].repeat(m.ends[t]-m.ends[t-1])
  if(m.resigned)trace+=model(g,m.resigned)[0]
  assert.equal(owners,trace)
  assert.ok(Number.isSafeInteger(count)&&count>=trace.length&&count<=33*trace.length)
  leaves+=count
  const open=rules.SIZE-rawScore.stones[1]-rawScore.stones[2]
  stats.open+=open
  stats.dense+=Number(open<=12)
  stats.turns+=s.turn
  stats[s.terminal==='limit'?'capped':s.terminal]++
  stats.wins[result.winner]++
  for(const side of [1,2])stats.tiers[model(g,side)][!result.winner?1:result.winner===side?0:2]++
  stats.removed+=removed
  stats.removedGames+=Number(removed>0)
  const adjusted=!sameScore(rawScore,result)
  stats.adjusted+=Number(adjusted)
  const verdictChanged=removed>0 && rawScore.winner!==result.winner
  stats.changed+=Number(verdictChanged)
  const last={turns:0,motion:0,back:0,flat:0,firstBack:null}
  for(let t=Math.max(1,s.turn-19);t<=s.turn;t++) {
    const move=m.frames[t].last, path=move.path
    last.turns++
    stats[move.type]++
    stats.large+=Number(move.captured.length>=12)
    if(path.length<2)continue
    last.motion++
    const before=rules.score(m.frames[t-1].board), after=rules.score(m.frames[t].board)
    last.flat+=Number(sameScore(before,after))
    // Same-side preceding move, even when that move started outside the window.
    const p=m.frames[t-2]?.last?.path
    if(p?.length>1 && p[0]===path.at(-1) && p.at(-1)===path[0]) {
      last.back++
      last.firstBack??=t
    }
  }
  stats.tail+=last.turns
  for(const key of ['motion','back','flat'])stats[key]+=last[key]
  pair.games.push({record:r,last,turns:s.turn,winner:result.winner,reason:s.terminal,adjusted,verdictChanged})
  return m
}

for(let i=0;i<48;i++) {
  const seats=fixtures[Math.floor(i/2)%6]
  const [black,white]=i%2?[seats[1],seats[0]]:seats
  const pair={number:i+1,opening:Math.floor(i/12)+1,black,white,games:[],first:null}
  const [short,long]=batches.map((stats,j)=>replay(2*i+j,pair,stats))
  const [a,b]=pair.games
  pair.changed=a.winner!==b.winner
  compare.changed+=Number(pair.changed)
  compare.flipped+=Number(pair.changed && a.winner!==0 && b.winner!==0)
  for(let t=5;t<=Math.min(a.turns,b.turns);t++) {
    const x=short.frames[t].last, y=long.frames[t].last
    if(x.type!==y.type || x.path.join(',')!==y.path.join(',')) {
      pair.first=t
      if(t<=50)compare.early++
      break
    }
  }
  // This counterfactual is intentionally separate from the real short game.
  if(b.turns>160) {
    const cut=rules.restoreMatch(JSON.stringify({format:'chiqi/2',autoResign:true,
      maxTurns:160,actions:long.actions.slice(0,long.ends[160])}))
    const r=rules.matchResult(cut)
    pair.cut={winner:r.winner,black:r.total[1],white:r.total[2],removed:r.detail.remove.length}
    compare.active++
    if(r.winner!==b.winner) {
      compare.cutChanged++
      if(r.winner && b.winner)compare.cutFlipped++
    }
  }
  pairs.push(pair)
}
assert.equal(leaves,source.leaves)
for(const s of batches) {
  assert.equal(s.capped+s.resign+s.passes,48)
  assert.equal(s.place+s.step+s.jump+s.pass,s.tail)
  for(const row of Object.values(s.tiers))assert.equal(row.reduce((a,b)=>a+b,0),24)
}
const data={pairs,batches,compare,models:plan.models,plan:source.plan,hash:hash(raw),seed:source.seed,leaves}
const html=read('live_compare.html').replaceAll('\r\n','\n')
  .replace('/*RULES*/',()=>script.replaceAll('</script','<\\/script'))
  .replace('/*DATA*/null',()=>JSON.stringify(data).replaceAll('<','\\u003c'))
const out=process.argv[2]??new URL('局长对照.html',import.meta.url)
if(process.argv.includes('--check')) {
  assert.equal(read('局长对照.html').replaceAll('\r\n','\n'),html,'离线页面与原始棋谱不同步')
  console.log('离线复盘与原始 96 局、发布清单和内嵌规则一致。')
} else {
  writeFileSync(out,html)
  console.log('已生成 48 对离线复盘，'+compare.changed+' 对结果不同，'+Math.round(Buffer.byteLength(html)/1024)+' KiB。')
}
