// Build a single offline explanation from *complete* games. Each jump chain
// counts once. No scores, moves or outcomes are inferred from action IDs.
import {readFileSync} from 'node:fs'
import {strict as assert} from 'node:assert'
import {createGame,play,restoreMatch,score,review,concessionWindow} from '../../engine/index.js'

const read=p=>readFileSync(p,'utf8').replaceAll('\r\n','\n')
const start=120
const bucket=()=>({
  games:0,turns:0,place:0,step:0,jump:0,pass:0,taken:0,flatMove:0,back:0,
  stones:0,flipped:0,ties:0,stable:0,large:0,reverseGame:null,quietGame:null
})
const trials=[
  ['首次剩余不超过 12 个空位',(_t,open)=>open<=12],
  ['连续 20 手比分不变且无提子',(_t,_open,streak)=>streak>=20],
  ['上述两项同时成立',(_t,open,streak)=>open<=12&&streak>=20],
  ['第 200 手结算',t=>t===200],
  ['第 250 手结算',t=>t===250]
]
const density=()=>({n:0,open:0,neutral:0,motion:0,flat:0,back:0,big:0,drop:0,fill:0,home:0,example:null})
const results=()=>({groups:0,saved:0,forced:0,unknown:0,conflicts:0,stones:0,adjusted:0,different:0,
  resigned:0,premature:0,savedTurns:0,example:null})
const pool=stop=>({full:bucket(),cuts:Array.from({length:stop-start},bucket),
  bands:Array.from({length:Math.ceil(stop/20)},density),spaces:Array.from({length:4},density),
  last20:density(),rescue:results(),
  trials:trials.slice(0,stop===300?5:3).map(([name])=>({name,early:0,saved:0,changed:0,big:0,example:null}))})
const blank=()=>({place:0,step:0,jump:0,pass:0,taken:0,flatMove:0,back:0})

function scenario(match,sets,n){
  const s=match.state,r=review(s),diff=r.before.winner!==r.after.winner
  let concede=null
  for(let t=120;t<s.turn;t++){
    if(concessionWindow({state:match.frames[t],frames:match.frames.slice(0,t+1),rules:'rescue',autoResign:true})){
      concede={t,winner:3-match.frames[t].toPlay}
      break
    }
  }
  for(const set of sets){
    const v=set.rescue
    v.groups+=r.groups.length
    for(const g of r.groups)v[g.status]++
    v.conflicts+=Number(r.contested)
    v.stones+=r.remove.length
    v.adjusted+=Number(!!r.remove.length)
    v.different+=Number(diff)
    if(r.remove.length&&(!v.example||!v.example.diff&&diff))v.example={n,diff}
    if(concede){
      v.resigned++
      v.premature+=Number(concede.winner!==r.before.winner||concede.winner!==r.after.winner)
      v.savedTurns+=s.turn-concede.t
    }
  }
}

// Every sampled opening contributes all six games for a tier (12 for a side) under both
// limits. Convolving the observed win differences gives the entire discrete
// paired bootstrap distribution, with no simulation seed or Monte Carlo error.
function compareWins(long,short,stop,tier,side=0){
  let oldWins=0,cutWins=0,newWins=0,total=0
  const groups=new Map()
  for(const [i,g] of long.entries()){
    const seat=side||(g.black===tier?1:g.white===tier?2:0)
    if(!seat)continue
    const key=g.actions.slice(0,4).join(',')
    const group=groups.get(key)??{games:0,value:0}
    const old=Number(g.result===seat),recent=Number(short[i].result===seat)
    total++
    oldWins+=old;cutWins+=Number(g['winner'+stop]===seat);newWins+=recent
    group.games++;group.value+=recent-old
    groups.set(key,group)
  }
  const values=[...groups.values()]
  assert.ok(values.length&&values.every(g=>g.games===(side?12:6)))
  let dist=new Map([[0,1n]])
  for(let i=0;i<values.length;i++){
    const next=new Map()
    for(const [sum,count] of dist)for(const {value} of values){
      next.set(sum+value,(next.get(sum+value)??0n)+count)
    }
    dist=next
  }
  const population=BigInt(values.length)**BigInt(values.length)
  function percentile(numerator) {
    let cumulative=0n
    for(const [k,v] of [...dist].sort((a,b)=>a[0]-b[0])){
      cumulative+=v
      if(cumulative*40n>=population*numerator)return k
    }
  }
  return {tier,oldWins,cutWins,newWins,total,openings:values.length,low:percentile(1n),high:percentile(39n)}
}

function batch(file,title) {
  const source=JSON.parse(read(file))
  const stop=source.maxTurns
  assert.ok([160,200,300].includes(stop))
  const all=pool(stop),limits=pool(stop),games=[]
  const cache=new Set()
  for(const g of source.games) {
    assert.ok(Number.isInteger(g.id)&&g.id>=0&&!cache.has(g.id))
    cache.add(g.id)
    const match=restoreMatch(JSON.stringify({format:'chiqi/1',maxTurns:stop,actions:g.actions}))
    const last=match.state, z=g.summary, result=score(last.board)
    assert.ok(last.terminal)
    assert.equal(last.terminal,z.reason)
    assert.equal(last.turn,z.turns)
    assert.equal(result.winner,z.winner)
    assert.equal(result.total[1],z.blackScore)
    assert.equal(result.total[2],z.whiteScore)
    const scores=match.frames.map(s=>score(s.board))
    const n=games.length
    games.push({number:g.id+1,black:g.black,white:g.white,actions:g.actions,reason:last.terminal,
                result:z.winner,turns:last.turn,winner200:scores[Math.min(200,last.turn)].winner,
                winner160:scores[Math.min(160,last.turn)].winner})
    const groups=last.terminal==='limit'?[all,limits]:[all]
    scenario(match,groups,n)
    // Stop on the first qualifying *completed turn*. Never look at future
    // scores to decide where to stop. Later events only measure what was missed.
    const seen=new Set()
    let streak=0
    for(let t=1;t<last.turn;t++){
      const a=scores[t-1],b=scores[t]
      const open=121-b.stones[1]-b.stones[2]
      streak=!match.frames[t].last.captured.length&&a.total[1]===b.total[1]&&a.total[2]===b.total[2]?streak+1:0
      if(t<start)continue
      for(const [i,[,fires]] of trials.entries()){
        if(seen.has(i)||!fires(t,open,streak))continue
        seen.add(i)
        const different=b.winner!==z.winner
        const big=match.frames.slice(t+1).some(s=>s.last.captured.length>=12)
        for(const set of groups){
          const v=set.trials[i]
          v.early++
          v.saved+=last.turn-t
          v.changed+=Number(different)
          v.big+=Number(big)
          if(!v.example||(!v.example.different&&different))v.example={n,t,different}
        }
      }
    }
    const sum=blank()
    let scoreChanged=false,large=false
    for(let t=last.turn;t>0;t--) {
      const move=match.frames[t].last, a=scores[t-1], b=scores[t]
      const path=move.path, previous=match.frames[t-2]?.last?.path
      const motion=path.length>1
      const same=a.total[1]===b.total[1]&&a.total[2]===b.total[2]
      sum[move.type]++
      sum.taken+=move.captured.length
      if(motion&&same)sum.flatMove++
      const back=motion&&previous?.length>1&&previous[0]===path.at(-1)&&previous.at(-1)===path[0]
      if(back)sum.back++
      const open=121-a.stones[1]-a.stones[2],home=a.owner[path.at(-1)]===move.player
      for(const set of groups){
        const buckets=[set.bands[Math.floor((t-1)/20)],set.spaces[open<=12?0:open<=24?1:open<=36?2:3]]
        if(last.turn-t<20)buckets.push(set.last20)
        for(const q of buckets){
          q.n++;q.open+=open;q.neutral+=a.neutral
          q.motion+=Number(motion);q.flat+=Number(motion&&same);q.back+=Number(back)
          q.drop+=Number(move.type==='place')
          q.fill+=Number(move.type==='place'&&home)
          q.home+=Number(motion&&home)
          if(move.captured.length>=12)q.big++
          if(!q.example||move.captured.length>q.example.take)q.example={n,t,take:move.captured.length}
        }
      }
      scoreChanged||=!same
      large||=move.captured.length>=12
      const ply=t-1
      if(ply!==0&&ply<start)continue
      const flipped=a.winner!==0&&z.winner!==0&&a.winner!==z.winner
      for(const set of groups) {
        const row=ply===0?set.full:set.cuts[ply-start]
        row.games++
        row.turns+=last.turn-ply
        row.stones+=ply?a.stones[1]+a.stones[2]:result.stones[1]+result.stones[2]
        for(const key of Object.keys(sum))row[key]+=sum[key]
        row.flipped+=Number(flipped)
        row.ties+=Number(!flipped&&a.winner!==z.winner)
        row.stable+=Number(!scoreChanged)
        row.large+=Number(large)
        if(flipped&&(!row.reverseGame||a.margin>row.reverseGame.margin))row.reverseGame={n,margin:a.margin}
        if(!scoreChanged&&sum.back&&(!row.quietGame||sum.back>row.quietGame.back))row.quietGame={n,back:sum.back}
      }
    }
    assert.equal(sum.place+sum.jump+sum.step+sum.pass,last.turn)
    assert.equal(sum.place-sum.taken,result.stones[1]+result.stones[2])
    assert.equal(sum.taken,z.blackCaptures+z.whiteCaptures)
  }
  assert.ok(games.length)
  return {title,games,all,limits,stop}
}

const files=process.argv.slice(2)
assert.ok([1,4,5].includes(files.length))
const labels=['空盘训练','循环赛 · 300 手','晋级挑战','循环赛 · 200 手','循环赛 · 160 手']
const data=files.map((p,i)=>batch(p,labels[i]))
for(const [i,j] of [[1,3],[3,4]]){
  if(!data[j])continue
  const long=data[i],short=data[j]
  assert.equal(long.stop,i===1?300:200)
  assert.equal(short.stop,i===1?200:160)
  assert.equal(long.games.length,short.games.length)
  let changed=0,samePrefix=0,diffCut=0,cutChanged=0
  const firstDifferences=[]
  for(const [i,g] of long.games.entries()){
    const h=short.games[i]
    for(const key of ['number','black','white'])assert.equal(g[key],h[key])
    assert.deepEqual(g.actions.slice(0,4),h.actions.slice(0,4))
    changed+=Number(g.result!==h.result)
    cutChanged+=Number(g.result!==g['winner'+short.stop])
    diffCut+=Number(g['winner'+short.stop]!==h.result)
    const at=h.actions.findIndex((id,j)=>g.actions[j]!==id)
    if(at<0){
      assert.ok(h.actions.length<=g.actions.length)
      samePrefix++
    }
    else{
      // A divergence during a chain is still part of the same turn.
      let state=createGame({maxTurns:short.stop})
      for(const id of h.actions.slice(0,at))state=play(state,id)
      h.firstDifference=state.turn+1
      firstDifferences.push(h.firstDifference)
    }
  }
  const tiers=['Luna','Terra','Sol','Astra'].map(t=>compareWins(long.games,short.games,short.stop,t))
  const sides=['黑方','白方'].map((label,i)=>compareWins(long.games,short.games,short.stop,label,i+1))
  firstDifferences.sort((a,b)=>a-b)
  const n=firstDifferences.length
  const median=n?(firstDifferences[Math.floor((n-1)/2)]+firstDifferences[Math.floor(n/2)])/2:null
  short.paired={changed,diffCut,cutChanged,samePrefix,first50:firstDifferences.filter(t=>t<=50).length,median,tiers,sides}
}
const script=JSON.parse(read(new URL('replay.json',import.meta.url))).script
const html=read(new URL('duration.html',import.meta.url))
  .replace('/*RULES*/',()=>script.replaceAll('</script','<\\/script'))
  .replace('/*DATA*/null',()=>JSON.stringify(data).replaceAll('<','\\u003c'))
process.stdout.write(html)
