// Replay completed games only. Count choices the player had, including moves
// outside the search tree. No strategy or simulator is run to pick new moves.
import { Worker, isMainThread, workerData, parentPort } from 'node:worker_threads'
import { availableParallelism } from 'node:os'
import { pathToFileURL } from 'node:url'
import { ACTIONS, SIZE, STOP, createGame, play } from '../engine/index.js'
import { choices } from '../ai/environment.js'
import { openStore, version } from '../ai/store.js'

export function turnOptions(s, ids=choices(s)) {
  if (s.chain || s.terminal) throw new Error('Expected the start of a live turn')
  let place=0,step=0,jump=0,routes=0,longest=0
  const endpoints=new Set()
  function visit(child, origin, dest, depth) {
    // Every landing can end this turn (automatically or via STOP). Before
    // the last hop there are no captures. Given origin and destination,
    // the final board and captures are therefore independent of the route.
    endpoints.add(origin*SIZE+dest)
    routes++
    longest=Math.max(longest,depth)
    if (child.chain) for (const id of choices(child)) {
      if (id!==STOP) visit(play(child,id),origin,ACTIONS[id].to,depth+1)
    }
  }
  for (const id of ids) {
    const a=ACTIONS[id]
    if (a.type==='place') place++
    if (a.type==='step') step++
    if (a.type==='jump') {
      jump++
      visit(play(s,id),a.from,a.to,1)
    }
  }
  const single=place+step+1 // includes pass
  return {place,step,jump,start:ids.length,boards:single+endpoints.size,paths:single+routes,longest}
}

const keys=['place','step','jump','start','boards','paths','longest','continuation']
const histograms=()=>Object.fromEntries(keys.map(k=>[k,new Map()]))
function add(hist,x,n=1) { hist.set(x,(hist.get(x)??0)+n) }

function replayBatch({name,first,stride}) {
  const store=openStore(name)
  const hist=histograms(), example={}
  let games=0, forced=0, turns=0, decisions=0, extended=0, duplicates=0
  try {
    const cfg=store.config
    if (store.meta().version!==version() || store.status().status!=='complete') throw new Error('需要同版本已完成任务')
    for (let i=first;i<cfg.games;i+=stride) {
      const row=store.row(i), summary=JSON.parse(row.summary)
      const actions=JSON.parse(row.actions)
      let s=createGame(cfg)
      for (const [index,id] of actions.entries()) {
        const ids=choices(s)
        if (!ids.includes(id)) throw new Error('棋谱不一致 '+(i+1)+' / '+(index+1))
        if (index<summary.opening) forced++
        else if (s.chain) add(hist.continuation,ids.length)
        else {
          const counts=turnOptions(s,ids)
          for (const [k,x] of Object.entries(counts)) {
            add(hist[k],x)
            if (!example[k] || x>example[k].value) example[k]={value:x,game:i+1,turn:s.turn+1}
          }
          if (counts.boards>counts.start) extended++
          if (counts.paths>counts.boards) duplicates++
        }
        s=play(s,id)
      }
      if (s.terminal!==summary.reason || s.turn!==row.turn) throw new Error('终局不一致')
      turns+=s.turn
      decisions+=actions.length
      games++
    }
    return {hist,example,games,forced,turns,decisions,extended,duplicates}
  } finally { store.close() }
}

function summarize(hist) {
  const rows=[...hist].sort(([a],[b])=>a-b)
  const n=rows.reduce((sum,[,freq])=>sum+freq,0)
  if (!n) return {n}
  function quantile(q) {
    let r=Math.ceil(n*q)
    for (const [x,freq] of rows) if ((r-=freq)<=0) return x
  }
  const sum=rows.reduce((total,[x,freq])=>total+x*freq,0)
  return {n,mean:sum/n,median:quantile(.5),p95:quantile(.95),max:rows.at(-1)[0]}
}

async function measure(name) {
  const stride=Math.min(6,Math.max(1,availableParallelism()-1))
  const batches=await Promise.all(Array.from({length:stride},(_,first)=>new Promise((resolve,reject)=>{
    const w=new Worker(new URL(import.meta.url),{workerData:{name,first,stride}})
    w.once('message',resolve)
    w.once('error',reject)
    w.once('exit',code=>{ if (code) reject(new Error('worker exit '+code)) })
  })))
  const hist=histograms(), example={}, r={name,games:0,forced:0,turns:0,decisions:0,extended:0,duplicates:0}
  for (const b of batches) {
    for (const k of keys) {
      for (const [x,n] of b.hist[k]) add(hist[k],x,n)
      const e=b.example[k], best=example[k]
      if (e && (!best || e.value>best.value || (e.value===best.value && e.game<best.game))) example[k]=e
    }
    for (const k of ['games','forced','turns','decisions','extended','duplicates']) r[k]+=b[k]
  }
  for (const k of keys) r[k]=summarize(hist[k])
  if (r.turns!==r.start.n+r.forced || r.decisions!==r.turns+r.continuation.n) throw new Error('决策计数不一致')
  return {...r,example}
}

if (!isMainThread && workerData?.stride) parentPort.postMessage(replayBatch(workerData))
else if (process.argv[1] && pathToFileURL(process.argv[1]).href===import.meta.url) {
  if (process.argv.length<3) throw new Error('node scripts/complexity.js M2-arena-500 M1-random-1000')
  for (const name of process.argv.slice(2)) console.log(JSON.stringify(await measure(name),null,2))
}
