import { groupAt, other, score } from './game.js'
import { review } from './settlement.js'

// A conservative *choice of action*, separate from all terminal rules.
// Refusal to concede has no effect on the legal moves or on scoring.
export function concessionWindow(match){
  const s=match.state, us=s.toPlay, them=other(us)
  if(match.rules!=='rescue'||!match.autoResign||s.terminal||s.chain||s.turn<120||s.passStreak||
     s.maxTurns-s.turn<=2)return false
  const behind=q=>q.total[them]-q.total[us]>=50
  for(const frame of match.frames.slice(-20)){
    if(!behind(score(frame.board)))return false
  }
  const seen=new Set()
  for(const [i,v] of s.board.entries()){
    if(v!==them||seen.has(i))continue
    const g=groupAt(s.board,i)
    if(g.members.length>=8&&g.liberties.length<=3)return false
    for(const p of g.members)seen.add(p)
  }
  const check=review(s)
  return !check.contested&&!check.groups.some(g=>g.status==='unknown')&&check.before.neutral<=4&&behind(check.after)
}

// Value and Q are in the current AI's perspective. Neither is calibrated
// as a win probability. Absent or invalid evidence means play on.
export function validAssessment(a){
  return !!a&&[a.value,a.chosen].every(x=>Number.isFinite(x)&&x>=-1&&x<=1)
}
export function shouldResign(match,assessment){
  return validAssessment(assessment)&&assessment.value<=-.8&&assessment.chosen<=-.8&&concessionWindow(match)
}
