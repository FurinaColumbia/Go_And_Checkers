// One long-lived process per CPU shard. The Python learner combines leaves
// from all shards in one inference batch. Pipe frames are JSON + raw LE bytes.
import { readSync,writeSync } from 'node:fs'
import { ACTION_COUNT, SIZE, createGame, play, BLACK, score } from '../../engine/index.js'
import { CHANNELS, encode, randomStream, replay, targets } from '../environment.js'
import { decide } from '../agents.js'
import { auditGame } from '../audit.js'
import { Tree } from './search.js'
let Search = Tree
let practice=null
let starts=null

const features=SIZE*CHANNELS.length
let config, games=[], pending=[]
function read(n) {
  const b=Buffer.allocUnsafe(n)
  for (let i=0;i<n;) {
    const size=readSync(0,b,i,n-i)
    if (!size) process.exit(0)
    i+=size
  }
  return b
}
function write(b) {
  for (let i=0;i<b.length;) i+=writeSync(1,b,i,Math.min(65536,b.length-i))
}
function send(header,data) {
  const text=Buffer.from(JSON.stringify({...header,bytes:data?.byteLength??0}))
  const len=Buffer.allocUnsafe(4)
  len.writeUInt32LE(text.length)
  write(len); write(text)
  if (data?.byteLength) write(Buffer.from(data.buffer,data.byteOffset,data.byteLength))
}
function advance(g,id,counts) {
  g.state=play(g.state,id)
  g.actions.push(id)
  if (!config.opponent) g.policies.push(counts)
}
function start() {
  for (const g of games) {
    if (g.state.terminal) continue
    const opponent=config.opponent && g.state.toPlay!==g.color
    if (opponent) {
      const {action}=decide(g.state,config.opponent,{
        simulations:config.baselineSimulations,
        rng:randomStream(config.seed,g.id,g.actions.length)
      })
      advance(g,action)
    } else {
      const teacher=g.teacher && g.student!==g.state.toPlay ? g.teacher : 0
      const Policy=practice && !teacher ? practice.PracticeTree : Search
      g.tree=new Policy(g.state,config,g.id,g.actions.length,Boolean(config.opponent || teacher))
      if (starts) starts.traceSearch(g.tree,g.trace,config.starts.previousSimulations)
      g.tree.teacher=teacher
    }
  }
  return next()
}
function next() {
  pending=[]
  for (const g of games) {
    if (!g.tree) continue
    if (g.tree.pending) pending.push(g.tree)
    else {
      const {action,counts}=g.tree.result()
      advance(g,action,counts)
      g.tree=null
    }
  }
  if (pending.length) {
    const batch=new Float32Array(pending.length*features)
    let offset=0
    for (const t of pending) for (const plane of t.inputs()) {
      batch.set(plane,offset); offset+=SIZE
    }
    return send({kind:'leaf',n:pending.length,teachers:practice?pending.map(t=>t.teacher):undefined},batch)
  }
  send({kind:'moved',active:games.filter(g=>!g.state.terminal).length,
    decisions:games.reduce((sum,g)=>sum+g.actions.length-(g.start?.offset??0),0)})
}
function record(g) {
  return {id:g.id,actions:g.actions,policies:g.policies,color:g.color,teacher:g.teacher,student:g.student,
    start:g.start,trace:g.trace}
}
function complete(g) {
  if (!g.state.terminal) throw new Error('Incomplete game')
  const summary=auditGame(g.actions,config.maxTurns)?.fields
  const target=targets(g.state,BLACK)
  const area=score(g.state.board)
  if (!summary || summary.turns!==g.state.turn || summary.reason!==g.state.terminal ||
      summary.blackScore!==area.total[1] || summary.whiteScore!==area.total[2] ||
      summary.winner!==area.winner) throw new Error('Independent rules audit failed')
  return {id:g.id,actions:g.actions,color:g.color,summary,start:g.start,trace:g.trace,
    teacher:g.teacher,student:g.student,
    value:target.value,margin:target.margin,ownership:Array.from(target.ownership)}
}
function training() {
  const rows=games.map(complete)
  if (config.opponent) return send({rows})
  const total=games.reduce((n,g)=>n+g.actions.length-(g.start?.offset??0),0)
  // Four contiguous arrays, aligned with numpy's little-endian dtypes.
  const x=new Float32Array(total*features)
  const visits=new Uint16Array(total*ACTION_COUNT)
  const legal=new Uint8Array(total*ACTION_COUNT)
  const player=new Uint8Array(total)
  let j=0
  for (const g of games) {
    const offset=g.start?.offset??0
    if (g.policies.length!==g.actions.length-offset) throw new Error('Wrong suffix length')
    let s=offset?replay(g.actions.slice(0,offset),config.maxTurns):createGame(config)
    for (let i=offset;i<g.actions.length;i++,j++) {
      const obs=encode(s)
      if (!obs.mask[g.actions[i]]) throw new Error('Illegal training example')
      let cursor=j*features
      for (const plane of obs.planes) { x.set(plane,cursor); cursor+=SIZE }
      legal.set(obs.mask,j*ACTION_COUNT)
      player[j]=s.toPlay
      const p=g.policies[i-offset]
      let n=0
      for (let a=0;a<p.length;a+=2) {
        const id=p[a], count=p[a+1]
        if (!obs.mask[id] || count<1 || visits[j*ACTION_COUNT+id]) throw new Error('Bad visits')
        visits[j*ACTION_COUNT+id]=count
        n+=count
      }
      if (n!==config.simulations || !visits[j*ACTION_COUNT+g.actions[i]]) throw new Error('Missing visits')
      s=play(s,g.actions[i])
    }
  }
  const data=Buffer.concat([x,visits,legal,player].map(a=>Buffer.from(a.buffer)))
  send({rows,total},data)
}
for (;;) {
  try {
    const header=JSON.parse(read(read(4).readUInt32LE()).toString())
    if (header.op==='reset') {
      config=header.config
      Search=config.endgame ? (await import('../m4/search.js')).EndgameTree : Tree
      practice=config.practice && !config.opponent ? await import('../m4/practice.js') : null
      starts=practice && config.starts ? await import('../m4/starts.js') : null
      games=header.games.map(g=>{
        const seats=practice ? practice.seats(config,g.id) : {}
        if ((g.teacher!=null && g.teacher!==seats.teacher) || (g.student!=null && g.student!==seats.student))
          throw new Error('Training seat changed on resume')
        if (starts) {
          const offset=g.start?.offset??0
          g.trace??=starts.emptyTrace()
          if (g.trace.roots!==g.policies.length || g.policies.length!==g.actions.length-offset)
            throw new Error('Incorrect live restart offset')
          if (g.start) {
            starts.checkStart(replay(g.actions.slice(0,offset),config.maxTurns),g.start)
            if (seats.teacher && seats.student!==g.start.side) throw new Error('Wrong trailing colour')
          }
        }
        return {...g,...seats,state:replay(g.actions,config.maxTurns)}
      })
      send({ok:true})
    } else if (header.op==='turn') start()
    else if (header.op==='predict') {
      const body=read(header.bytes)
      const output=new Float32Array(body.buffer,body.byteOffset,header.bytes/4)
      if (output.length!==pending.length*(ACTION_COUNT+1)) throw new Error('Bad inference shape')
      for (let i=0;i<pending.length;i++) {
        const a=i*(ACTION_COUNT+1)
        pending[i].expand(output.subarray(a,a+ACTION_COUNT),output[a+ACTION_COUNT])
      }
      next()
    } else if (header.op==='snapshot') send({games:games.map(record)})
    else if (header.op==='training') training()
    else throw new Error('Unknown actor command')
  } catch (err) {
    send({error:String(err.stack)})
    break
  }
}
