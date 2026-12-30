// One complete PUCT decision per active game per tick. The owner is the
// player at the root, even for a leaf where the other side is to play.
import {readSync,writeSync} from 'node:fs'
import {ACTION_COUNT,SIZE,play} from '../../engine/index.js'
import {replay,CHANNELS} from '../environment.js'
import {auditGame} from '../audit.js'
import {LiveTree} from './live_search.js'
import {continuation,finalTurn,settle} from './league_v2_rules.js'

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
    g.tree=new LiveTree(g.s,{...config,seed:g.seed},g.stream,g.actions.length,true)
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
    emit({kind:'leaf',ids:pending.map(g=>g.id),owners:pending.map(g=>g.owner)},x)
    const msg=receive()
    if(msg.op!=='predict'||msg.bytes!==pending.length*(ACTION_COUNT+1)*4)throw Error('Bad prediction')
    const b=read(msg.bytes),y=new Float32Array(b.buffer,b.byteOffset,b.length/4)
    for(const [j,g] of pending.entries()){
      const off=j*(ACTION_COUNT+1)
      g.tree.expand(y.subarray(off,off+ACTION_COUNT),y[off+ACTION_COUNT])
    }
  }
  const moves=[]
  for(const g of live){
    const action=g.plan.pick(g.tree)
    g.s=play(g.s,action)
    g.actions.push(action)
    g.tree=null
    const result=g.s.terminal?settle(g.s,auditGame(g.actions,config.maxTurns)?.fields):{summary:null}
    moves.push({id:g.id,action,...result,endplan:continuation(g.s,g.plan)})
  }
  emit({kind:'moved',moves})
}

let games=[],config
try{
  for(;;){
    const msg=receive()
    if(msg.op==='reset'){
      config=msg.config
      games=msg.games.map(g=>{
        const s=replay(g.actions,config.maxTurns)
        if(s.terminal)throw Error('Terminal game scheduled')
        return {...g,s,plan:finalTurn(s,config.finalBudget,g.endplan)}
      })
      emit({ok:true})
    }else if(msg.op==='tick'){
      tick(games,config)
      games=games.filter(g=>!g.s.terminal)
    }else throw Error('Unexpected worker command')
  }
}catch(e){emit({error:e.stack})}
