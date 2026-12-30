// One decision per active game per tick, including the decision to stop a chain.
// Python owns the durable action prefixes. It can restart a whole tick exactly.
import {readSync,writeSync} from 'node:fs'
import {ACTION_COUNT,SIZE,play,score} from '../../engine/index.js'
import {replay,CHANNELS} from '../environment.js'
import {auditGame} from '../audit.js'
import {EndgameTree} from '../m4/search.js'

function read(n){
  const b=Buffer.allocUnsafe(n)
  for(let i=0;i<n;){
    const size=readSync(0,b,i,n-i)
    if(!size)process.exit(0)
    i+=size
  }
  return b
}
function receive(){return JSON.parse(read(read(4).readUInt32LE()).toString())}
function emit(packet,data){
  const payload=data?Buffer.from(data.buffer,data.byteOffset,data.byteLength):Buffer.alloc(0)
  const head=Buffer.from(JSON.stringify({...packet,bytes:payload.length}))
  const size=Buffer.alloc(4)
  size.writeUInt32LE(head.length)
  for(const b of [size,head,payload]){
    for(let i=0;i<b.length;)i+=writeSync(1,b,i,Math.min(65536,b.length-i))
  }
}
function tick(live,config){
  for(const g of live){
    g.owner=g.s.toPlay===1?g.black:g.white
    g.tree=new EndgameTree(g.s,{...config,seed:g.seed},g.stream,g.actions.length,true)
  }
  for(;;){
    const pending=live.filter(g=>g.tree.pending)
    if(!pending.length)break
    const x=new Float32Array(pending.length*CHANNELS.length*SIZE)
    let i=0
    for(const g of pending)for(const plane of g.tree.inputs()){
      x.set(plane,i)
      i+=SIZE
    }
    // A leaf can be on either side to move. Route by the root player's model.
    emit({kind:'leaf',ids:pending.map(g=>g.id),owners:pending.map(g=>g.owner)},x)
    const msg=receive()
    if(msg.op!=='predict'||msg.bytes!==pending.length*(ACTION_COUNT+1)*4)throw new Error('Bad prediction')
    const b=read(msg.bytes), y=new Float32Array(b.buffer,b.byteOffset,b.length/4)
    for(const [j,g] of pending.entries()){
      const off=j*(ACTION_COUNT+1)
      g.tree.expand(y.subarray(off,off+ACTION_COUNT),y[off+ACTION_COUNT])
    }
  }
  const moves=[]
  for(const g of live){
    const {action}=g.tree.result()
    g.s=play(g.s,action)
    g.actions.push(action)
    g.tree=null
    let summary=null
    if(g.s.terminal){
      summary=auditGame(g.actions,config.maxTurns)?.fields
      const a=score(g.s.board)
      if(!summary || a.winner!==summary.winner || a.total[1]!==summary.blackScore ||
        a.total[2]!==summary.whiteScore || summary.reason!==g.s.terminal || g.s.turn!==summary.turns)
        throw new Error('Independent result mismatch')
    }
    moves.push({id:g.id,action,summary})
  }
  emit({kind:'moved',moves})
}

let games=[],config
try{
  for(;;){
    const msg=receive()
    if(msg.op==='reset'){
      config=msg.config
      games=msg.games.map(g=>({...g,s:replay(g.actions,config.maxTurns)}))
      if(games.some(g=>g.s.terminal))throw new Error('Terminal game scheduled')
      emit({ok:true})
    }else if(msg.op==='tick'){
      tick(games,config)
      games=games.filter(g=>!g.s.terminal)
    }else throw new Error('Unexpected worker command')
  }
}catch(e){emit({error:e.stack})}
