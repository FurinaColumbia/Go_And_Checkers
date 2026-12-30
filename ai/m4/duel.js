// Two frozen neural policies share one rules process. The owner of a tree,
// not the colour at its current leaf, decides which network evaluates it.
import { readSync, writeSync } from 'node:fs'
import { play, score, ACTION_COUNT, SIZE } from '../../engine/index.js'
import { replay, CHANNELS } from '../environment.js'
import { auditGame } from '../audit.js'
import { EndgameTree } from './search.js'
import { DefensiveTree } from './defense.js'

function read(length) {
  const buf=Buffer.allocUnsafe(length)
  for (let i=0;i<length;) {
    const n=readSync(0,buf,i,length-i)
    if (!n) process.exit(0)
    i+=n
  }
  return buf
}
function write(buf) {
  for (let i=0;i<buf.length;) i+=writeSync(1,buf,i,Math.min(65536,buf.length-i))
}
function send(msg,data) {
  const head=Buffer.from(JSON.stringify({...msg,bytes:data?.byteLength??0}))
  const count=Buffer.alloc(4)
  count.writeUInt32LE(head.length)
  write(count)
  write(head)
  if (data) write(Buffer.from(data.buffer,data.byteOffset,data.byteLength))
}
function receive() {
  return JSON.parse(read(read(4).readUInt32LE()).toString())
}

function duel() {
  const {games,config}=receive()
  const Search=config.defense ? DefensiveTree : EndgameTree
  for (const g of games) g.state=replay(g.actions,config.maxTurns)
  while (games.some(g=>!g.state.terminal)) {
    const live=games.filter(g=>!g.state.terminal)
    for (const g of live) {
      // Fixed midgame restarts retain the source opening's tie-break stream.
      const settings=g.sourceSeed==null?config:{...config,seed:g.sourceSeed}
      g.tree=new Search(g.state,settings,g.sourceId??g.id,g.actions.length,true)
    }
    for (;;) {
      const batch=live.filter(g=>g.tree.pending)
      if (!batch.length) break
      const x=new Float32Array(batch.length*CHANNELS.length*SIZE)
      let k=0
      for (const g of batch) for (const plane of g.tree.inputs()) {
        x.set(plane,k)
        k+=SIZE
      }
      send({which:batch.map(g=>Number(g.state.toPlay===g.color))},x)
      const h=receive()
      if (h.op!=='predict' || h.bytes!==batch.length*(ACTION_COUNT+1)*4) throw new Error('Bad inference')
      const bytes=read(h.bytes)
      const y=new Float32Array(bytes.buffer,bytes.byteOffset,bytes.byteLength/4)
      for (const [i,g] of batch.entries()) {
        const a=i*(ACTION_COUNT+1)
        g.tree.expand(y.subarray(a,a+ACTION_COUNT),y[a+ACTION_COUNT])
      }
    }
    for (const g of live) {
      const {action}=g.tree.result()
      g.actions.push(action)
      g.state=play(g.state,action)
      g.tree=null
    }
  }
  const rows=games.map(({id,actions,color,state})=>{
    const summary=auditGame(actions,config.maxTurns)?.fields
    const area=score(state.board)
    if (!summary || summary.winner!==area.winner || summary.reason!==state.terminal ||
        summary.turns!==state.turn || area.total[1]!==summary.blackScore ||
        area.total[2]!==summary.whiteScore) throw new Error('Independent settlement disagreement')
    return {id,actions,color,summary}
  })
  send({rows})
}
try { duel() } catch (e) { send({error:e.stack}) }
