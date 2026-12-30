// M6 rescue self-play. Keep classic actor.js and all historical experiments
// untouched. The Python pool owns inference, durable prefixes and visit arrays.
import {readSync,writeSync} from 'node:fs'
import {ACTION_COUNT,SIZE,BLACK,WHITE,play} from '../../engine/index.js'
import {review} from '../../engine/settlement.js'
import {CHANNELS,encode,replay,randomStream} from '../environment.js'
import {auditGame} from '../audit.js'
import {seats} from '../m4/practice.js'
import {LiveTree,FinalTurn} from './live_search.js'

const features=CHANNELS.length*SIZE
let cfg,games=[],pending=[]
function read(n){
  const b=Buffer.allocUnsafe(n)
  for(let i=0;i<n;){
    const length=readSync(0,b,i,n-i)
    if(!length)process.exit(0)
    i+=length
  }
  return b
}
function send(header,data){
  const text=Buffer.from(JSON.stringify({...header,bytes:data?.byteLength??0}))
  const length=Buffer.allocUnsafe(4)
  length.writeUInt32LE(text.length)
  const body=data?Buffer.from(data.buffer,data.byteOffset,data.byteLength):Buffer.alloc(0)
  for(const b of [length,text,body]){
    for(let i=0;i<b.length;)i+=writeSync(1,b,i,Math.min(65536,b.length-i))
  }
}

function restore(g){
  const pair=seats(cfg,g.id)
  const start=g.start?.offset??0
  if((g.rules!=null && g.rules!=='rescue') ||
      (g.teacher!=null&&g.teacher!==pair.teacher) || (g.student!=null&&g.student!==pair.student) ||
      !Number.isInteger(start)||start<0||g.actions.length-start!==g.policies.length)
    throw Error('训练前缀、版本或席位不符')
  const state=replay(g.actions,cfg.maxTurns)
  const last=new FinalTurn()
  // Training cannot depend on elapsed wall time or the number of workers.
  // Only use the deterministic transition budget, including across resumes.
  last.deadline=Infinity
  if(g.rules==='rescue' && Boolean(g.endplan)!==Boolean(state.chain&&state.turn+1===cfg.maxTurns))
    throw Error('残局连跳缺少对应断点')
  if(g.endplan){
    const {line,remaining}=g.endplan
    if(!state.chain || state.turn+1!==cfg.maxTurns || !Array.isArray(line) ||
        !Number.isInteger(remaining)||remaining<0||remaining>last.remaining)
      throw Error('残局搜索断点不符')
    if(line.length){
      const end=line.reduce(play,state)
      const winner=end.terminal && review(end).after.winner
      if(!end.terminal || (winner&&winner!==state.toPlay))throw Error('待续跳路线未通过复核')
    }
    last.line=line.slice()
    last.remaining=remaining
  }
  return {...g,...pair,state,last}
}

function record(g){
  const endplan=g.state.chain&&g.state.turn+1===cfg.maxTurns?
    {line:g.last.line,remaining:Math.max(0,g.last.remaining)}:undefined
  return {id:g.id,rules:'rescue',actions:g.actions,policies:g.policies,
    teacher:g.teacher,student:g.student,start:g.start,endplan}
}

function start(){
  for(const g of games){
    if(g.state.terminal)continue
    const s=g.state
    const teacher=g.teacher && g.student!==s.toPlay ? g.teacher : 0
    const last=s.turn+1===cfg.maxTurns
    const greedy=Boolean(teacher || last || (cfg.recovery && g.teacher &&
      s.turn>=cfg.recovery.opening && randomStream(cfg.seed,g.id,s.turn)()>=cfg.recovery.explore))
    const options=last?{...cfg,simulations:cfg.simulations-1}:cfg
    g.tree=new LiveTree(s,options,g.id,g.actions.length,greedy)
    g.tree.teacher=teacher
  }
  next()
}

// Keep one real simulation for the final rule search's choice. It can find
// a winning move that the network did not visit. Never insert a made-up
// visit, delete a different move's visits or exceed the configured budget.
function finalVisit(g){
  const t=g.tree, r=t.root
  const action=t.chosen=g.last.pick(t)
  const {ids,children,priors}=r
  const index=ids.indexOf(action)
  if(index<0)throw Error('复核走法非法')
  t.simulations=cfg.simulations
  r.ids=[action]
  r.children=[children[index]]
  r.priors=[1]
  try{
    t.select()
  }finally{
    // An unexpanded child may need a real neural leaf before backup.
    // The path refers to node objects, so the full root can be restored now.
    children[index]=r.children[0]
    Object.assign(r,{ids,children,priors})
  }
}

function next(){
  pending=[]
  for(const g of games){
    const t=g.tree
    if(!t)continue
    if(!t.pending && t.simulations!==cfg.simulations)finalVisit(g)
    if(t.pending){
      pending.push(t)
      continue
    }
    const result=t.result()
    const id=t.chosen??result.action
    g.state=play(g.state,id)
    g.actions.push(id)
    g.policies.push(result.counts)
    g.tree=null
  }
  if(pending.length){
    const x=new Float32Array(pending.length*features)
    let at=0
    for(const tree of pending)for(const plane of tree.inputs()){
      x.set(plane,at)
      at+=SIZE
    }
    return send({kind:'leaf',n:pending.length,teachers:pending.map(t=>t.teacher)},x)
  }
  send({kind:'moved',active:games.filter(g=>!g.state.terminal).length,
    decisions:games.reduce((n,g)=>n+g.policies.length,0)})
}

const sign=color=>color===BLACK?1:color===WHITE?-1:0
function complete(g){
  const s=g.state
  if(!s.terminal)throw Error('训练对局未结束')
  const summary=auditGame(g.actions,cfg.maxTurns)?.fields
  const {before,after,groups,contested,remove}=review(s)
  if(!summary || summary.turns!==s.turn || summary.reason!==s.terminal ||
      summary.blackScore!==before.total[BLACK] || summary.whiteScore!==before.total[WHITE] ||
      summary.neutral!==before.neutral || summary.winner!==before.winner)
    throw Error('训练棋谱独立重放不符')
  Object.assign(summary,{blackScore:after.total[BLACK],whiteScore:after.total[WHITE],
    winner:after.winner,neutral:after.neutral})
  const board=s.board.slice()
  for(const id of remove)board[id]=0
  const settlement={removed:remove,contested,before:before.total.slice(1),
    unknown:groups.filter(q=>q.status==='unknown').length}
  return {id:g.id,rules:'rescue',actions:g.actions,summary,start:g.start,
    teacher:g.teacher,student:g.student,settlement,value:sign(after.winner),
    margin:after.total[BLACK]-after.total[WHITE],
    ownership:board.map((color,i)=>sign(color||after.owner[i]))}
}

function training(){
  const rows=games.map(complete)
  const total=games.reduce((n,g)=>n+g.policies.length,0)
  const x=new Float32Array(total*features), v=new Uint16Array(total*ACTION_COUNT)
  const legal=new Uint8Array(total*ACTION_COUNT), players=new Uint8Array(total)
  let j=0
  for(const g of games){
    const offset=g.start?.offset??0
    if(g.actions.length-offset!==g.policies.length)throw Error('样本数与后缀长度不符')
    let s=replay(g.actions.slice(0,offset),cfg.maxTurns)
    for(const [k,policy] of g.policies.entries()){
      const id=g.actions[offset+k], obs=encode(s)
      let cursor=j*features
      for(const plane of obs.planes){x.set(plane,cursor); cursor+=SIZE}
      const a=j*ACTION_COUNT
      legal.set(obs.mask,a)
      players[j]=s.toPlay
      let sum=0
      for(let i=0;i<policy.length;i+=2){
        const move=policy[i],n=policy[i+1]
        if(!Number.isInteger(move)||!obs.mask[move]||!Number.isInteger(n)||n<1||v[a+move])
          throw Error('访问分布异常')
        v[a+move]=n
        sum+=n
      }
      if(sum!==cfg.simulations || !v[a+id])throw Error('缺少实走访问或搜索预算不符')
      j++
      s=play(s,id)
    }
  }
  send({rows,total},Buffer.concat([x,v,legal,players].map(a=>Buffer.from(a.buffer))))
}

try{
  for(;;){
    const msg=JSON.parse(read(read(4).readUInt32LE()).toString())
    if(msg.op==='reset'){
      cfg=msg.config
      if(cfg.rules!=='rescue' || cfg.opponent || cfg.simulations<2)throw Error('救棋训练配置不符')
      games=msg.games.map(restore)
      pending=[]
      send({ok:true})
    }else if(msg.op==='turn')start()
    else if(msg.op==='predict'){
      if(msg.bytes!==pending.length*(ACTION_COUNT+1)*4)throw Error('网络返回形状异常')
      const b=read(msg.bytes),y=new Float32Array(b.buffer,b.byteOffset,b.length/4)
      for(const [i,t] of pending.entries()){
        const a=i*(ACTION_COUNT+1)
        t.expand(y.subarray(a,a+ACTION_COUNT),y[a+ACTION_COUNT])
      }
      next()
    }else if(msg.op==='snapshot')send({games:games.map(record)})
    else if(msg.op==='training')training()
    else throw Error('未知训练命令')
  }
}catch(err){
  send({error:String(err.stack)})
}
