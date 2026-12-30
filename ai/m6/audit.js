// Reconstruct the features from the public rules and compare the outcome
// against a second, independently implemented engine.
import { createHash } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { isDeepStrictEqual } from 'node:util'
import { createGame, play, BLACK, PASS, STOP, POINTS, score } from '../../engine/index.js'
import { review as rescueReview } from '../../engine/settlement.js'
import { auditGame } from '../audit.js'
import { encode, choices, targets } from '../environment.js'
import { signature } from '../m5/lessons.js'
import { margin, capturePoint } from '../m4/tactics.js'
import { gainMove } from '../m4/practice.js'
import { winningPass } from '../m3/endgame.js'

function point(s,q){
  if (s.terminal || s.chain || s.passStreak || s.turn!==q.turn || s.toPlay!==q.side ||
      margin(s)!==q.diff || signature(s)!==q.key) throw new Error('Wrong starting position')
  if(q.group && (q.group!==(q.diff>=5?'lead':q.diff<=-5?'trail':'even') ||
      q.turn<96 || q.turn>=180 || Math.abs(q.diff)>25 || q.n!==q.offset))
    throw new Error('Invalid starting stratum')
}

function observe(hash,s){
  const {planes,mask}=encode(s)
  hash.update(Uint8Array.of(s.toPlay))
  for(const p of planes)hash.update(p)
  hash.update(mask)
  return mask
}

function verifyExercise(q){
  let s=createGame({maxTurns:300})
  for(const id of q.actions)s=play(s,id)
  point(s,q)
  if(q.actions.length!==q.n)throw new Error('Wrong starting prefix')
  if(q.group)return
  const hash=createHash('sha256'), mask=observe(hash,s)
  if(hash.digest('hex')!==q.sampleHash)throw new Error('Exercise features differ')
  const good=[],bad=[],witness=[]
  for(const id of choices(s)){
    const t=play(s,id)
    if(t.terminal)continue
    const a=capturePoint(t.chain?play(t,STOP):t,6)
    if(a>=0 && !t.chain){bad.push(id);witness.push(a)}
    else if(a<0 && id!==PASS)good.push(id)
  }
  if(!isDeepStrictEqual(good,q.good) || !isDeepStrictEqual(bad,q.bad) ||
     !isDeepStrictEqual(witness,q.witness) || [...good,...bad].some(id=>!mask[id]))
    throw new Error('Incorrect tactical labels')
}

// Recount the settled board independently of both the learner and score().
// Reconstruct adjacency geometrically, including the six re-entrant corners.
const edges=POINTS.map(a=>POINTS.filter(b=>(a.x-b.x)**2+3*(a.y-b.y)**2===4).map(b=>b.id))
function recount(board){
  const owners=board.slice(),seen=new Set()
  for(const [at,color] of board.entries()){
    if(color || seen.has(at))continue
    let boundary=0
    const component=[at]
    seen.add(at)
    for(const i of component)for(const n of edges[i]){
      if(board[n])boundary|=board[n]
      else if(!seen.has(n)){seen.add(n);component.push(n)}
    }
    if(boundary===1 || boundary===2)for(const i of component)owners[i]=boundary
  }
  const totals=[0,0,0]
  for(const c of owners)totals[c]++
  const margin=totals[1]-totals[2]
  return {
    summary:{neutral:totals[0],blackScore:totals[1],whiteScore:totals[2],
      winner:margin>0?1:margin<0?2:0},
    target:{value:Math.sign(margin),margin,ownership:owners.map(c=>c===2?-1:c)}
  }
}

function checkSettlement(s,g,independent,stats){
  const verdict=rescueReview(s)
  const forced=verdict.groups.filter(group=>group.status==='forced')
  const contested=new Set(forced.map(group=>group.color)).size>1
  const remove=contested?[]:forced.flatMap(group=>group.members)
  const unknown=verdict.groups.filter(group=>group.status==='unknown').length
  const before=[independent.blackScore,independent.whiteScore]
  if(!isDeepStrictEqual(g.settlement,{removed:remove,contested,before,unknown}) ||
      !isDeepStrictEqual(verdict.remove,remove)||verdict.contested!==contested)
    throw Error('Rescue adjudication differs from the replay')
  const cells=s.board.slice()
  for(const i of remove){
    if(!cells[i])throw Error('Removed stone absent or counted twice')
    cells[i]=0
  }
  const {summary,target}=recount(cells)
  const {after}=verdict
  if(summary.blackScore!==after.total[1]||summary.whiteScore!==after.total[2]||
      summary.neutral!==after.neutral||summary.winner!==after.winner)
    throw Error('Independent rescue area differs')
  stats.removedStones=remove.length
  stats.removalGames=Number(remove.length>0)
  stats.contestedGames=Number(contested)
  stats.unknownGroups=unknown
  stats.changedWinners=Number(independent.winner!==summary.winner)
  Object.assign(independent,summary)
  return target
}

function review(g,maxTurns,simulations,rules){
  const rescue=rules==='rescue'
  if((g.rules??'classic')!==rules)throw Error('Training rules do not match this batch')
  const prefix=g.start?.offset??0
  const hash=createHash('sha256')
  const stats={decisions:g.actions.length-prefix,prefix,limits:0,doublePasses:0,first:0,
    gainPasses:0,teacherGainPasses:0,winningReplies:0,forcedLosingPasses:0,
    longest:0,drops6:0,drops12:0,plays:0}
  let s=createGame({maxTurns})
  if(g.start && g.teacher && g.start.side!==g.student)throw new Error('Unexpected student colour')
  for(const [i,id] of g.actions.entries()){
    if(i<prefix){s=play(s,id);continue}
    if(i===prefix && g.start)point(s,g.start)
    const mask=observe(hash,s)
    if(!mask[id])throw new Error('Illegal training decision')
    if(g.policies){
      const policy=g.policies[i-prefix],seen=new Set()
      let sum=0
      if(!Array.isArray(policy) || policy.length%2)throw new Error('Invalid policy')
      for(let k=0;k<policy.length;k+=2){
        const a=policy[k],n=policy[k+1]
        if(!Number.isInteger(a) || !mask[a] || seen.has(a) || !Number.isInteger(n) || n<1)
          throw new Error('Invalid live visit')
        seen.add(a)
        sum+=n
      }
      if(!seen.has(id) || sum!==simulations)throw new Error('Search budget changed')
    }
    let passWinner
    if(rescue && !s.chain && (s.passStreak || id===PASS || s.turn+1===maxTurns)){
      const next=play(s,PASS)
      passWinner=rescueReview(next.terminal?next:play(next,PASS)).after.winner
      if((s.passStreak || s.turn+1===maxTurns) && passWinner===s.toPlay && id!==PASS)
        throw Error('Missed settled win')
    }
    if(s.passStreak && (rescue?passWinner===s.toPlay:winningPass(s)===PASS)){
      if(id!==PASS)throw new Error('Missed immediate win')
      stats.winningReplies++
    }
    if(id===PASS){
      const ids=choices(s),winner=rescue?passWinner:score(s.board).winner
      if(winner && winner!==s.toPlay){
        if(ids.length>1)throw new Error('Voluntary losing pass')
        stats.forcedLosingPasses++
      }
      if(!s.passStreak){
        stats.first++
        if(gainMove(s,ids)!==-1)stats[g.teacher && g.student!==s.toPlay?'teacherGainPasses':'gainPasses']++
      }
    }
    s=play(s,id)
    if(!s.chain){
      stats.plays++
      if(s.last.type==='jump')stats.longest=Math.max(stats.longest,s.last.path.length-1)
      if(s.last.captured.length>=12)stats.drops12++
      else if(s.last.captured.length>=6)stats.drops6++
    }
  }
  if(g.policies){
    if(g.policies.length!==stats.decisions)throw new Error('Wrong live sample count')
    if(g.start && !stats.decisions)point(s,g.start)
    if(rescue){
      if(Boolean(g.endplan)!==Boolean(s.chain&&s.turn+1===maxTurns))throw Error('Missing final jump state')
      if(g.endplan){
        const {line,remaining}=g.endplan
        if(!Array.isArray(line)||!Number.isInteger(remaining)||remaining<0||remaining>4096)
          throw Error('Invalid final search budget')
        if(line.length){
          const end=line.reduce(play,s)
          const winner=end.terminal&&rescueReview(end).after.winner
          if(!end.terminal || (winner&&winner!==s.toPlay))throw Error('Invalid final continuation')
        }
      }
    }
    return {active:Number(!s.terminal)}
  }
  if(hash.digest('hex')!==g.sampleHash)throw new Error('Features differ from reconstructed positions')
  const independent=auditGame(g.actions,maxTurns)?.fields
  const area=score(s.board)
  if(!independent || independent.turns!==s.turn || independent.reason!==s.terminal ||
      independent.blackCaptures!==s.captures[1] || independent.whiteCaptures!==s.captures[2] ||
      independent.blackScore!==area.total[1] || independent.whiteScore!==area.total[2] ||
      independent.winner!==area.winner || independent.neutral!==area.neutral)
    throw Error('Independent replay differs')
  const target=rescue?checkSettlement(s,g,independent,stats):targets(s,BLACK)
  if(target.margin!==g.margin || target.value!==g.value ||
      !isDeepStrictEqual([...target.ownership],g.ownership))throw new Error('Training labels differ')
  if(!isDeepStrictEqual(independent,g.summary) || s.terminal!==g.summary.reason ||
      s.turn!==g.summary.turns)throw new Error('Settlement mismatch')
  stats.limits=Number(s.terminal==='limit')
  stats.doublePasses=Number(s.terminal==='passes')
  return stats
}

const {rows,maxTurns,simulations,exercises,rules='classic'}=JSON.parse(readFileSync(0,'utf8'))
if(!['classic','rescue'].includes(rules))throw Error('Unknown training rules')
if(exercises){
  for(const q of exercises)verifyExercise(q)
  process.stdout.write(JSON.stringify(exercises.length))
}else{
  process.stdout.write(JSON.stringify(rows.map(g=>review(g,maxTurns,simulations,rules))))
}
