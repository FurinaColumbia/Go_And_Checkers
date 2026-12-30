import { ACTIONS, BLACK, WHITE, POINTS, play, createGame, score, legalActions, illegalReason, MAX_LIMIT } from '../engine/index.js'
import { AGENTS, decide } from './agents.js'
import { choices, randomStream } from './environment.js'

function integer(label, value, min, max) {
  if (!Number.isInteger(value) || value<min || value>max) throw new Error(label+' 需为 '+min+' 到 '+max+' 之间的整数')
}

export function configuration(options={}) {
  const mode=options.mode ?? 'random'
  if (!['random','arena'].includes(mode)) throw new Error('模式仅支持 random 或 arena')
  const arena=mode==='arena'
  const players=arena ? [...(options.players ?? AGENTS)] : ['random']
  if (players.some(p=>!AGENTS.includes(p)) || (arena && (players.length<2 || new Set(players).size!==players.length))) {
    throw new Error('竞技需要至少两个不同的基准，支持 '+AGENTS.join(', '))
  }
  const c={
    mode, players, seed:options.seed ?? 42, maxTurns:options.maxTurns ?? 300,
    opening:arena ? (options.opening ?? 4) : 0,
    pairs:arena ? (options.pairs ?? 25) : 0,
    simulations:options.simulations ?? 32, rolloutSteps:options.rolloutSteps ?? 6,
    auditEvery:options.auditEvery ?? (arena ? 0 : 32)
  }
  integer('种子',c.seed,0,4294967295)
  integer('手数上限',c.maxTurns,2,MAX_LIMIT)
  integer('开局长度',c.opening,0,Math.min(12,c.maxTurns-1))
  integer('检查间隔',c.auditEvery,0,100000)
  integer('模拟次数',c.simulations,1,65536)
  if (c.rolloutSteps!=='full') integer('推演长度',c.rolloutSteps,0,1000)
  if (arena) integer('开局对数',c.pairs,1,100000)
  c.games=arena ? players.length*(players.length-1)*c.pairs : (options.games ?? 1000)
  integer('总局数',c.games,1,1000000)
  return c
}

function openingFor(c, round) {
  if (!round || !c.opening) return []
  let s=createGame(c)
  const actions=[]
  const rng=randomStream(c.seed ^ 0xf3137868,round)
  while (actions.length<c.opening) {
    const id=Math.floor(rng()*POINTS.length)
    if (illegalReason(s,id)) continue
    const t=play(s,id)
    if (t.last.captured.length) continue
    actions.push(id)
    s=t
  }
  return actions
}

// Same opening for every pairing in a round. Game 2 reverses the colors.
export function schedule(c,index) {
  integer('对局索引',index,0,c.games-1)
  if (c.mode==='random') return {black:'random',white:'random',round:index,opening:[]}
  const pairs=[]
  for (let i=0;i<c.players.length;i++) for (let j=i+1;j<c.players.length;j++) pairs.push([c.players[i],c.players[j]])
  const round=Math.floor(index/(pairs.length*2))
  const pair=pairs[Math.floor(index/2)%pairs.length]
  return {black:pair[index%2],white:pair[1-index%2],round,opening:openingFor(c,round)}
}

function checkOptions(s) {
  const ids=choices(s)
  const truth=legalActions(s)
  if (ids.length!==truth.length || ids.some((id,i)=>id!==truth[i])) {
    throw new Error('第 '+(s.turn+1)+' 手的合法动作与规则引擎不一致')
  }
}

// A checkpoint stores the full decision prefix. Replaying it reconstructs
// superko history, passes and partially completed jumps exactly.
export function game(c, index, prefix=[], {
  cancelled=()=>false, checkpoint=()=>{}, interval=3000, verifyOnly=false
}={}) {
  const spec=schedule(c,index)
  const {black,white,round,opening}=spec
  if (!Array.isArray(prefix) || prefix.length>c.maxTurns*121 ||
      (prefix.length && opening.some((id,i)=>prefix[i]!==id))) throw new Error('开局或断点不符')
  const actions=prefix.length ? prefix.slice() : (verifyOnly ? [] : opening.slice())
  let s=createGame(c)
  let lastSave=Date.now(), checks=0, jumps=0, hopTotal=0, longest=0, multi=0
  const counts={place:0,step:0,jump:0,stop:0,pass:0}
  const include = id => {
    const i=processed++
    const check=c.auditEvery>0 && i%c.auditEvery===0
    if (check) {
      checkOptions(s)
      checks++
    }
    s=play(s,id)
    if (i>=opening.length) counts[ACTIONS[id].type]++
    if (!s.chain && s.last.type==='jump') {
      const length=s.last.path.length-1
      jumps++
      hopTotal+=length
      longest=Math.max(longest,length)
      if (length>1) multi++
    }
  }
  let processed=0
  for (const id of actions) include(id)
  const snapshot = () => ({index,actions:actions.slice(),turn:s.turn,summary:null})
  if (!verifyOnly) {
    while (!s.terminal) {
      if (cancelled()) return snapshot()
      const agent=s.toPlay===BLACK?black:white
      const result=decide(s,agent,{
        simulations:c.simulations,rolloutSteps:c.rolloutSteps,
        rng:randomStream(c.seed,index,processed),cancelled
      })
      if (!result) return snapshot()
      include(result.action)
      actions.push(result.action)
      if (!s.terminal && Date.now()-lastSave>=interval) {
        checkpoint(snapshot())
        lastSave=Date.now()
      }
    }
  }
  if (!s.terminal) return snapshot()
  const area=score(s.board)
  if (area.total[BLACK]+area.total[WHITE]+area.neutral!==121) throw new Error('终局面积不守恒')
  const summary={
    black,white,round,opening:opening.length,turns:s.turn,decisions:processed-opening.length,
    reason:s.terminal,winner:area.winner,blackScore:area.total[BLACK],whiteScore:area.total[WHITE],
    neutral:area.neutral,blackCaptures:s.captures[BLACK],whiteCaptures:s.captures[WHITE],
    jumps,hopTotal,longest,multi,counts,checks
  }
  return {index,actions,turn:s.turn,summary}
}
