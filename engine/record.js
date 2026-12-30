import { SIZE } from './board.js'
import { createGame, play, score, other } from './game.js'
import { review } from './settlement.js'
import { shouldResign } from './concede.js'

export const RECORD_FORMAT = 'chiqi/1'
export const RESCUE_FORMAT = 'chiqi/2'
export const MATCH_LIMIT = 160
const freeze = Object.freeze

function settings({rules='classic',autoResign=false}={}){
  if(!['classic','rescue'].includes(rules)||typeof autoResign!=='boolean')throw new RangeError('BAD_RECORD')
  return {rules,autoResign:rules==='rescue'&&autoResign,resigned:0,assessment:null}
}

// Optional match timeline for humans. The training API can skip it entirely.
export function newMatch(options={}) {
  const {maxTurns=MATCH_LIMIT}=options
  const state = createGame({maxTurns})
  return freeze({ ...settings(options), state, frames: freeze([state]), actions: freeze([]), ends: freeze([0]) })
}

export function advance(match, action) {
  const state = play(match.state, action)
  const actions = freeze([...match.actions, action])
  return freeze({
    ...match, state, actions,
    frames: state.chain ? match.frames : freeze([...match.frames, state]),
    ends: state.chain ? match.ends : freeze([...match.ends, actions.length])
  })
}

export function undo(match) {
  // Resignation is a declaration, never a move or a pass. Give control
  // back at the exact position and avoid a loop with the AI's decision.
  if(match.resigned){
    const state=freeze({...match.state,terminal:null})
    return freeze({...match,state,resigned:0,assessment:null,autoResign:false,frames:freeze([...match.frames.slice(0,-1),state])})
  }
  // During a jump chain, cancel this entire incomplete turn only.
  const turn = match.state.turn - (match.state.chain ? 0 : 1)
  if (turn < 0) return match
  return freeze({
    ...match,
    state: match.frames[turn],
    frames: freeze(match.frames.slice(0, turn + 1)),
    actions: freeze(match.actions.slice(0, match.ends[turn])),
    ends: freeze(match.ends.slice(0, turn + 1))
  })
}

export function resign(match,assessment=null){
  if(match.state.terminal)throw new RangeError('GAME_OVER')
  if(match.state.chain)throw new RangeError('CHAIN_ONLY')
  if(assessment!==null&&!shouldResign(match,assessment))throw new RangeError('BAD_ASSESSMENT')
  const state=freeze({...match.state,terminal:'resign'})
  const proof=assessment&&freeze({value:assessment.value,chosen:assessment.chosen})
  return freeze({...match,state,resigned:state.toPlay,assessment:proof,frames:freeze([...match.frames.slice(0,-1),state])})
}

export function matchResult(match){
  const s=match.state
  if(!s.terminal)return null
  if(match.resigned)return {...score(s.board),winner:other(match.resigned),margin:null,detail:null}
  const detail=match.rules==='rescue'?review(s):null
  return {...(detail?.after??score(s.board)),detail}
}

// Keep the legacy state-only reward unchanged for existing learners.
export function matchReward(match,player){
  if(player!==1&&player!==2)throw new RangeError('BAD_PLAYER')
  const result=matchResult(match)
  return !result?.winner?0:result.winner===player?1:-1
}

export function serializeMatch(match) {
  const data={format:RECORD_FORMAT,maxTurns:match.state.maxTurns,actions:match.actions}
  if(match.rules==='rescue'||match.resigned){
    data.format=RESCUE_FORMAT
    if(match.rules==='classic')data.rules='classic'
    if(match.resigned)data.resigned=match.resigned
    if(match.assessment)data.assessment=match.assessment
    if(match.autoResign)data.autoResign=true
  }
  return JSON.stringify(data)
}

export function restoreMatch(text) {
  if (typeof text !== 'string' || text.length > 1_000_000) throw new RangeError('BAD_RECORD')
  const data = JSON.parse(text)
  if (![RECORD_FORMAT,RESCUE_FORMAT].includes(data?.format) || !Number.isInteger(data.maxTurns) ||
      !Array.isArray(data.actions) || data.actions.length > data.maxTurns * SIZE) {
    throw new RangeError('BAD_RECORD')
  }
  const modern=data.format===RESCUE_FORMAT
  if(!modern&&('rules' in data||'resigned' in data||'autoResign' in data))throw new RangeError('BAD_RECORD')
  if('assessment' in data&&(!data.resigned||!data.assessment||Object.keys(data.assessment).length!==2))
    throw new RangeError('BAD_RECORD')
  const config=modern?settings({rules:'rules' in data?data.rules:'rescue',autoResign:data.autoResign}):settings()
  if(modern&&config.rules==='classic'&&(!data.resigned||data.autoResign))throw new RangeError('BAD_RECORD')
  // Never trust imported board snapshots, scores, or history keys.
  let state = createGame({ maxTurns: data.maxTurns })
  const frames = [state]
  const ends = [0]
  for (const [i, id] of data.actions.entries()) {
    state = play(state, id)
    if (!state.chain) {
      ends.push(i + 1)
      frames.push(state)
    }
  }
  const match=freeze({ ...config,state,frames:freeze(frames),ends:freeze(ends),actions:freeze(data.actions) })
  if(!('resigned' in data))return match
  if(data.resigned!==state.toPlay||state.chain||state.terminal)throw new RangeError('BAD_RECORD')
  return resign(match,data.assessment)
}
