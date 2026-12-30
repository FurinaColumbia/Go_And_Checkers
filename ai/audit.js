// Independent replay audit for experiment output. Only point coordinates and
// the public action vocabulary are shared. No game transitions, group index,
// adjacency lists, legal-move generator or scoring functions are reused.
import { POINTS, ACTIONS, PASS, STOP } from '../engine/board.js'
import { isDeepStrictEqual } from 'node:util'

const edges=POINTS.map(a=>POINTS.filter(b=>(a.x-b.x)**2+3*(a.y-b.y)**2===4).map(p=>p.id))
const bridges=edges.map((ns,i)=>ns.flatMap(via=>{
  const to=edges[via].find(n=>POINTS[i].x+POINTS[n].x===2*POINTS[via].x &&
    POINTS[i].y+POINTS[n].y===2*POINTS[via].y)
  return to===undefined?[]:[{to,via}]
}))

function components(cells,color,visit) {
  const seen=new Uint8Array(121)
  for (let i=0;i<121;i++) {
    if (seen[i] || cells[i]!==color) continue
    const stack=[i]
    seen[i]=1
    let neighbors=0
    for (const v of stack) for (const n of edges[v]) {
      if (cells[n]!==color) neighbors |= 1<<cells[n]
      else if (!seen[n]) { seen[n]=1; stack.push(n) }
    }
    visit(stack,neighbors)
  }
}

function settle(cells, player, from, to, history) {
  const b=cells.slice()
  if (from!==-1) b[from]=0
  b[to]=player
  const lost=[]
  components(b,3-player,(group,border)=>{ if (!(border&1)) lost.push(...group) })
  for (const i of lost) b[i]=0
  let suicide=false
  components(b,player,(_,border)=>{ if (!(border&1)) suicide=true })
  if (suicide || history.has(b.join(''))) return null
  return {cells:b,taken:lost.length}
}

export function auditGame(actions, limit) {
  let cells=new Uint8Array(121), side=1, turns=0, passes=0, chain=null, finished=null
  const history=new Set([cells.join('')]), captures=[0,0,0]
  let maxTake=0, maxTakeTurn=0
  for (const [i,id] of actions.entries()) {
    const a=ACTIONS[id]
    const fail=msg=>{throw new Error('决策 '+(i+1)+' '+msg)}
    if (!a || finished) fail('动作无效或终局后继续行棋')
    const {from,to,type,via}=a
    if (id===STOP) {
      if (!chain) fail('没有连跳')
    } else if (id===PASS) {
      if (chain) fail('连跳中停着')
    } else {
      if (cells[to] || (from>=0 && cells[from]!==side)) fail('占位错误')
      if (chain && (type!=='jump' || from!==chain.at(-1) || chain.includes(to))) fail('连跳路径错误')
      if (type==='step' && !edges[from].includes(to)) fail('非相邻移动')
      if (type==='jump' && (!cells[via] || !bridges[from].some(b=>b.to===to && b.via===via))) fail('跳跃无效')
      const t=settle(cells,side,from,to,history)
      if (!t) fail('自杀或重复')
      cells=t.cells
      captures[side]+=t.taken
      if (t.taken>maxTake) { maxTake=t.taken; maxTakeTurn=turns+1 }
      if (type==='jump' && !t.taken) {
        chain=[...(chain??[from]),to]
        if (bridges[to].some(b=>cells[b.via] && !cells[b.to] && !chain.includes(b.to) &&
              settle(cells,side,to,b.to,history))) continue
      }
    }
    passes=id===PASS?passes+1:0
    turns++
    chain=null
    side=3-side
    history.add(cells.join(''))
    finished=passes===2?'passes':turns>=limit?'limit':null
  }
  if (!finished) return null
  const totals=[0,0,0]
  for (const color of cells) if (color) totals[color]++
  components(cells,0,(group,border)=>{
    const color=border===2?1:border===4?2:0
    totals[color]+=group.length
  })
  return {fields:{
    turns,reason:finished,blackCaptures:captures[1],whiteCaptures:captures[2],
    blackScore:totals[1],whiteScore:totals[2],neutral:totals[0],
    winner:totals[1]===totals[2]?0:totals[1]>totals[2]?1:2
  },maxTake,maxTakeTurn}
}

export function independentAudit(store) {
  const out={games:0,decisions:0,sweeps:0,maxTake:0,maxTakeGame:null,maxTakeTurn:null}
  let previous=null
  for (const row of store.db.prepare('SELECT * FROM games WHERE summary IS NOT NULL ORDER BY id').iterate()) {
    try {
      const actions=JSON.parse(row.actions), summary=JSON.parse(row.summary)
      const r=auditGame(actions,store.config.maxTurns)
      if (!r) throw new Error('未到终局')
      for (const [k,v] of Object.entries(r.fields)) if (summary[k]!==v) throw new Error('不一致 '+k)
      if (store.config.mode==='arena') {
        if (row.id%2===0) previous={id:row.id,summary,actions}
        else if (previous?.id===row.id-1 && (previous.summary.black!==summary.white ||
          previous.summary.white!==summary.black || previous.summary.opening!==summary.opening ||
          !isDeepStrictEqual(previous.actions.slice(0,summary.opening),actions.slice(0,summary.opening)))) {
          throw new Error('换色或开局不一致')
        }
      }
      if (summary.blackScore===121 || summary.whiteScore===121) out.sweeps++
      if (out.maxTake<r.maxTake) {
        out.maxTake=r.maxTake
        out.maxTakeGame=row.id+1
        out.maxTakeTurn=r.maxTakeTurn
      }
      out.decisions+=actions.length
      out.games++
    } catch(e) {
      throw new Error('第 '+(row.id+1)+' 局 '+e.message)
    }
  }
  return out
}
