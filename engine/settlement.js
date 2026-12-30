// Pure settlement for the rescue variant. Training and archived matches
// keep their original area score. Never rewrite the active or saved board.
import {ACTIONS, PASS, STOP} from './board.js'
import {groupAt, illegalReason, legalActions, play, score} from './game.js'

export function threatened(board) {
  const seen=new Set(),groups=[]
  for(const [p,color] of board.entries()){
    if(!color||seen.has(p))continue
    const group=groupAt(board,p)
    for(const k of group.members)seen.add(k)
    if(group.liberties.length===1)groups.push(group)
  }
  return groups
}

// One completed turn can consume at most one empty point. Moving vacates
// the origin, and the first capture ends a chain. All surviving parts of
// the tracked group must therefore share *the same* sole liberty to be
// capturable together. A legal placement there is a constructive witness.
function capturable(s,original,allow){
  const path=s.last.path
  const targets=original.map(p=>path.length>1&&p===path[0]?path.at(-1):p)
  const checked=new Set()
  let at=-1
  for(const p of targets){
    if(checked.has(p))continue
    const group=groupAt(s.board,p)
    if(!group||group.color===s.toPlay)throw Error('失去防守棋子的位置')
    if(group.liberties.length!==1||at>=0&&at!==group.liberties[0])return 'saved'
    at=group.liberties[0]
    for(const k of group.members)checked.add(k)
  }
  // Superko can forbid the placement while a step or a jump still works.
  // No other placement can possibly remove these stones in the same turn.
  if(illegalReason(s,at)){
    function tryMovement(pos){
      for(const opt of legalActions(pos)){
        const a=ACTIONS[opt]
        if(a.type!=='jump'&&!(a.type==='step'&&a.to===at))continue
        if(!allow())return 'unknown'
        const next=play(pos,opt)
        if(next.chain){
          const result=tryMovement(next)
          if(result!=='saved')return result
        }else if(a.to===at&&targets.every(p=>next.last.captured.includes(p)))return 'caught'
      }
      return 'saved'
    }
    return tryMovement(s)
  }
  const after=play(s,at)
  if(!targets.every(p=>after.last.captured.includes(p)))throw Error('提子见证不完整')
  return 'caught'
}

export function rescue(s,group,{budget=12000}={}){
  if(s.chain||group.liberties.length!==1)throw Error('只试算已走完一手、剩一口气的棋群')
  // A two-turn hypothetical extension, preserving all prior superko
  // positions, with a fresh pass streak and the defending side to move.
  const board={...s,toPlay:group.color,terminal:null,passStreak:0,maxTurns:s.turn+2}
  const members=new Set(group.members),target=group.liberties[0]
  const priority=id=>id===PASS?0:members.has(ACTIONS[id].from)?1:id===target?2:3
  const ids=legalActions(board).sort((a,b)=>priority(a)-priority(b))
  let checked=0,expanded=0,save=null
  const allow=()=>++expanded<=budget
  const observed=new Set()
  function visit(pos,id){
    if(!allow())return
    const next=play(pos,id)
    if(next.chain){
      // Each continuation, including an immediate voluntary stop, must
      // be checked. A terminal capture has no successors.
      visit(next,STOP)
      if(save||expanded>budget)return
      for(const opt of legalActions(next)){
        if(opt!==STOP)visit(next,opt)
        if(save||expanded>budget)return
      }
      return
    }
    const key=next.board.join('')
    if(observed.has(key))return
    observed.add(key)
    checked++
    const result=capturable(next,group.members,allow)
    if(result==='saved')save=next.last
  }
  for(const id of ids){
    visit(board,id)
    if(save||expanded>budget)break
  }
  const status=save?'saved':expanded>budget?'unknown':'forced'
  return {status,checked,save}
}

export function review(s,options){
  const groups=threatened(s.board).map(g=>({...g,...rescue(s,g,options)}))
  const found=groups.filter(g=>g.status==='forced')
  // Avoid simultaneous adjudication of conflicting claims by both sides.
  const contested=new Set(found.map(g=>g.color)).size>1
  const remove=contested?[]:found.flatMap(g=>g.members)
  const preview=s.board.slice()
  for(const p of remove)preview[p]=0
  return {groups,contested,remove,before:score(s.board),after:score(preview)}
}
