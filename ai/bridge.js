// Local newline-delimited JSON, one request and one reply per batch.
// A slot retains the complete state. Neural observations alone cannot encode
// all the board history needed for superko.
import { createInterface } from 'node:readline'
import {
  POINTS, NEIGHBORS, ACTIONS, PASS, STOP, BLACK, RECORD_FORMAT,
  play, createGame, restoreMatch, score, reward
} from '../engine/index.js'
import { CHANNELS, encode, targets, randomStream } from './environment.js'
import { SYMMETRIES, augment } from './symmetry.js'
import { decide } from './agents.js'

const slots=new Map()
const valid=slot=>{
  if (!Number.isInteger(slot)||slot<0||slot>65535) throw new RangeError('BAD_SLOT')
  return slot
}
function get(slot) {
  const v=slots.get(valid(slot))
  if (!v) throw new Error('UNKNOWN_SLOT')
  return v
}
function view(state) {
  const obs=encode(state)
  return {
    ...obs,mask:Array.from(obs.mask),planes:obs.planes.map(p=>Array.from(p)),
    passStreak:state.passStreak,chain:state.chain,
    last:state.last,score:state.terminal?score(state.board):null
  }
}

function describe(state, k=0) {
  if (!k) return view(state)
  const input=augment(encode(state),k)
  return {...input,mask:Array.from(input.mask),planes:input.planes.map(p=>Array.from(p)),symmetry:k}
}
function request({op,slot=0,...params}) {
  valid(slot)
  if (op==='topology') return {
    points:POINTS,neighbors:NEIGHBORS,actions:ACTIONS,pass:PASS,stop:STOP,
    channels:CHANNELS,symmetries:SYMMETRIES,format:RECORD_FORMAT
  }
  if (op==='reset') {
    const state=createGame({maxTurns:params.maxTurns})
    slots.set(slot,{state,actions:[]})
    return view(state)
  }
  if (op==='restore') {
    const {state,actions}=restoreMatch(JSON.stringify(params.record))
    slots.set(slot,{state,actions:[...actions]})
    return view(state)
  }
  if (op==='drop') return slots.delete(slot)
  const item=get(slot)
  const {state,actions}=item
  if (op==='snapshot') return {format:RECORD_FORMAT,maxTurns:state.maxTurns,actions:[...actions]}
  if (op==='observe') return describe(state,params.symmetry)
  if (op==='fork') {
    slots.set(valid(params.target),{state,actions:[...actions]})
    return true
  }
  if (op==='decide') {
    return decide(state,params.agent??'mcts',{
      simulations:params.simulations,rolloutSteps:params.rolloutSteps,
      rng:randomStream(params.seed??42,params.game??slot,actions.length)
    })
  }
  if (op==='step') {
    const actor=state.toPlay
    const next=play(state,params.action)
    item.state=next
    actions.push(params.action)
    return {...view(next),actor,reward:reward(next,actor),switched:actor!==next.toPlay}
  }
  if (op==='targets') {
    const data=targets(state,params.player??BLACK)
    return {...data,ownership:Array.from(data.ownership)}
  }
  throw new Error('BAD_OPERATION')
}

function safe(item) {
  try { return {ok:true,result:request(item)} }
  catch(e) { return {ok:false,error:e.message} }
}
const rl=createInterface({input:process.stdin,crlfDelay:Infinity})
for await (const line of rl) {
  let output
  try {
    const message=JSON.parse(line)
    output=Array.isArray(message)?message.map(safe):safe(message)
  } catch { output={ok:false,error:'BAD_JSON'} }
  if (!process.stdout.write(JSON.stringify(output)+'\n')) await new Promise(resolve=>process.stdout.once('drain',resolve))
}
