// Private binary RPC with the local Python inference worker. This actor only
// accepts one game and one complete hand, never a network or a board snapshot.
import {readSync,writeSync} from 'node:fs'
import {ACTION_COUNT,SIZE,play} from '../../engine/index.js'
import {CHANNELS,replay} from '../environment.js'
import {LiveTree,FinalTurn} from './live_search.js'

function read(n){
  const b=Buffer.alloc(n)
  for(let i=0;i<n;){
    const length=readSync(0,b,i,n-i)
    if(!length)process.exit(0)
    i+=length
  }
  return b
}
function receive(){
  return JSON.parse(read(read(4).readUInt32LE()).toString())
}
function send(header,body=Buffer.alloc(0)){
  const head=Buffer.from(JSON.stringify({...header,bytes:body.length}))
  const length=Buffer.alloc(4)
  length.writeUInt32LE(head.length)
  for(const b of [length,head,body]){
    for(let i=0;i<b.length;)i+=writeSync(1,b,i,Math.min(65536,b.length-i))
  }
}

function search(g){
  const tree=new LiveTree(g.state,g.config,g.id,g.actions.length,true)
  const input=new Float32Array(CHANNELS.length*SIZE)
  while(tree.pending){
    const planes=tree.inputs()
    for(const [i,plane] of planes.entries())input.set(plane,i*SIZE)
    send({kind:'leaf',n:1},Buffer.from(input.buffer))
    const msg=receive()
    if(msg.op!=='predict'||msg.bytes!==(ACTION_COUNT+1)*4)throw Error('神经网络返回形状异常')
    const raw=read(msg.bytes)
    const result=new Float32Array(raw.buffer,raw.byteOffset,ACTION_COUNT+1)
    tree.expand(result.subarray(0,ACTION_COUNT),result[ACTION_COUNT])
  }
  const action=g.last.pick(tree)
  // A continuation cannot be used as evidence to abandon the original turn.
  if(g.actions.length===g.start)g.assessment=tree.assessment(action)
  g.state=play(g.state,action)
  g.actions.push(action)
  send({kind:'moved',active:+!g.state.terminal,decisions:g.actions.length})
}

let game
try{
  for(;;){
    const msg=receive()
    if(msg.op==='reset'){
      if(msg.games.length!==1)throw Error('本地推理只接受一局')
      const {id,actions,color}=msg.games[0]
      const state=replay(actions,msg.config.maxTurns)
      if(state.terminal||state.toPlay!==color)throw Error('无效的待走局面')
      game={id,actions,color,state,config:msg.config,start:actions.length,last:new FinalTurn()}
      send({ok:true})
    }else if(msg.op==='turn'){
      if(game.state.terminal||game.state.toPlay!==game.color)throw Error('已交手')
      search(game)
    }else if(msg.op==='snapshot'){
      const {id,actions,assessment}=game
      send({games:[{id,actions,assessment}]})
    }else throw Error('未知的推理消息')
  }
}catch(error){
  send({error:String(error.stack)})
}
