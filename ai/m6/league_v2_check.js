// Independent rule replay, followed by the frozen rescue review and an
// independent area count on the adjudicated (never persisted) board.
import {readFileSync} from 'node:fs'
import {isDeepStrictEqual} from 'node:util'
import {createGame,play,PASS,STOP,POINTS,review,score} from '../../engine/index.js'
import {choices} from '../environment.js'
import {auditGame} from '../audit.js'
import {gainMove} from '../m4/practice.js'
import {finalTurn,settle} from './league_v2_rules.js'

const edges=POINTS.map(a=>POINTS.filter(b=>(a.x-b.x)**2+3*(a.y-b.y)**2===4).map(p=>p.id))
function checkArea(board,{summary,settlement}){
  const cells=board.slice(),seen=new Set(),area=[0,0,0]
  for(const p of settlement.removed){
    if(!cells[p] || settlement.contested)throw Error('Invalid adjudicated stone')
    cells[p]=0
  }
  for(const [p,color] of cells.entries()){
    if(color){area[color]++;continue}
    if(seen.has(p))continue
    const empty=[p],border=new Set()
    seen.add(p)
    for(const i of empty)for(const n of edges[i]){
      if(cells[n])border.add(cells[n])
      else if(!seen.has(n)){seen.add(n);empty.push(n)}
    }
    area[border.size===1?[...border][0]:0]+=empty.length
  }
  if(area[1]!==summary.blackScore || area[2]!==summary.whiteScore || area[0]!==summary.neutral ||
      (area[1]===area[2]?0:area[1]>area[2]?1:2)!==summary.winner)
    throw Error('Adjudicated area mismatch')
}

function audit(g,maxTurns,finalBudget){
  const raw=auditGame(g.actions,maxTurns)
  let s=createGame({maxTurns}),white120=null,white180=null,longest=0
  const loss=[0,0,0],passes=[0,0,0],avoidable=[0,0,0]
  for(const [i,id] of g.actions.entries()){
    if(i>=4 && (id===PASS || s.passStreak || s.turn+1===maxTurns)){
      const stop=s.chain?STOP:PASS
      const next=play(s,stop)
      const winner=review(next.terminal?next:play(next,PASS)).after.winner
      if(next.terminal && winner===s.toPlay && id!==stop)
        throw Error('Declined a winning finish '+g.id)
      if(id===PASS){
        const ids=choices(s)
        if(winner && winner!==s.toPlay && ids.length>1)throw Error('Voluntary losing pass '+g.id)
        if(!s.passStreak){
          passes[s.toPlay]++
          if(gainMove(s,ids)!==-1)avoidable[s.toPlay]++
        }
      }
    }
    s=play(s,id)
    if(s.chain)continue
    if(s.last.captured.length>=12)loss[s.toPlay]++
    if(s.last.type==='jump')longest=Math.max(longest,s.last.path.length-1)
    if(!s.terminal && (s.turn===120 || s.turn===180)){
      const a=score(s.board).total
      if(s.turn===120)white120=a[2]-a[1]
      else white180=a[2]-a[1]
    }
  }
  finalTurn(s,finalBudget,g.endplan)
  if(s.terminal){
    const result=settle(s,raw?.fields)
    if(!isDeepStrictEqual(result.summary,g.summary)||!isDeepStrictEqual(result.settlement,g.settlement))
      throw Error('Result or settlement mismatch '+g.id)
    checkArea(s.board,result)
    const diff=result.summary.whiteScore-result.summary.blackScore
    white120??=diff
    white180??=diff
  }else if(raw || g.summary!==null || g.settlement!==undefined)throw Error('Premature result '+g.id)
  return {id:g.id,loss,passes,avoidable,white120,white180,longest,
    maxTake:raw?.maxTake??0,maxTakeTurn:raw?.maxTakeTurn??0}
}

const {rows,maxTurns,finalBudget}=JSON.parse(readFileSync(0,'utf8'))
process.stdout.write(JSON.stringify(rows.map(g=>audit(g,maxTurns,finalBudget))))
