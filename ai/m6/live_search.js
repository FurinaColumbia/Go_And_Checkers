// Rescue-rule matches, self-play and league games share this tree.
// Keep the archived search trees and their reward unchanged.
import {PASS, STOP, play} from '../../engine/index.js'
import {review} from '../../engine/settlement.js'
import {perspective} from '../agents.js'
import {choices} from '../environment.js'
import {Tree} from '../m3/search.js'

const outcome=(winner,player)=>!winner?0:winner===player?1:-1

export class LiveTree extends Tree {
  inputs(){
    const obs=super.inputs()
    const n=this.pending, s=n.state
    const last=s.turn+1===s.maxTurns
    // Evaluate a voluntary pass at the root and anywhere a pass ends the
    // game. At deeper ordinary nodes the reply is checked when explored.
    // In particular we don't run a rescue search for every opening leaf.
    if(s.chain ? !last : !last && !s.passStreak && n!==this.root)return obs
    const stop=s.chain?STOP:PASS
    const next=play(s,stop)
    const end=next.terminal?next:play(next,PASS)
    const winner=review(end).after.winner
    if(winner===s.toPlay && (next.terminal || choices(next).length===1)){
      n.ids=[stop]
      n.proven=true
    }else if(!s.chain && winner && winner!==s.toPlay && n.ids.length>1){
      // Don't accept a loss, or hand the opponent one by a simple reply.
      // An otherwise immobile player must still pass.
      n.ids=n.ids.filter(id=>id!==PASS)
    }
    return obs
  }

  expand(logits,value){
    // Keep the actual root network value for analysis. An interior position
    // that can win immediately is already solved from its player's view.
    super.expand(logits,this.pending!==this.root && this.pending.proven ? 1 : value)
  }

  backup(player,value){
    const leaf=this.path.at(-1)
    if(leaf.state.terminal){
      // Tree.select supplies the classic score. Replace it before updating
      // *any* ancestor, and only calculate a revisited leaf's result once.
      leaf.settled ??= outcome(review(leaf.state).after.winner,player)
      value=leaf.settled
    }
    super.backup(player,value)
  }

  assessment(action){
    const r=this.root
    if(this.pending || r.state.chain)return
    const child=r.children[r.ids.indexOf(action)]
    if(!child?.visits)return
    const value=r.base
    const chosen=perspective(child.total/child.visits,child.state.toPlay,r.state.toPlay)
    if([value,chosen].every(v=>Number.isFinite(v)&&Math.abs(v)<=1))return {value,chosen}
  }
}

// The last hand may contain arbitrarily many legal turns in a jump path.
// A poor prior can hide a decisive jump even at 128 visits. After normal
// PUCT, test complete endings, including every voluntary stop. Keep the
// first winning line, then a draw in preference to a known loss. If the
// extra search runs out of time or nodes it makes no claim of optimality.
export class FinalTurn {
  constructor(){
    this.line=[]
    this.remaining=4096
    this.deadline=null
  }

  pick(tree){
    const preferred=tree.result().action
    const {state,root}=tree
    if(state.turn+1!==state.maxTurns)return preferred
    // Every continuation still ran its own neural search. Follow a complete
    // non-losing line found on a prior hop, never just its first landing.
    if(this.line.length){
      const action=this.line.shift()
      if(!root.ids.includes(action))throw Error('最后一手的续跳无效')
      return action
    }
    if(root.proven || root.ids.length===1)return preferred
    this.deadline ??= performance.now()+1800
    const order=root.ids.map((id,i)=>({id,visits:root.children[i]?.visits??0,prior:root.priors[i]}))
      .sort((a,b)=>b.visits-a.visits || b.prior-a.prior)
    const first=[preferred,...order.map(x=>x.id).filter(id=>id!==preferred)]
    const queue=[{s:state,path:[],ids:first}]
    // Here only the final turn varies. All earlier history is identical,
    // and jump intermediates are never inserted into superko history.
    const seen=new Set()
    let draw=null
    paths: for(const {s,path,ids} of queue){
      for(const id of ids){
        if(--this.remaining<0 || performance.now()>=this.deadline)break paths
        const next=play(s,id)
        const line=[...path,id]
        if(next.chain){
          queue.push({s:next,path:line,ids:choices(next).filter(a=>a!==STOP)})
        }
        const end=next.chain?play(next,STOP):next
        if(!end.terminal)throw Error('最后一手尚未完成')
        const key=end.board.join('')
        if(seen.has(key))continue
        seen.add(key)
        const v=outcome(review(end).after.winner,state.toPlay)
        if(v<0)continue
        const complete=next.chain?[...line,STOP]:line
        if(v>0){
          this.line=complete.slice(1)
          return complete[0]
        }
        draw ??= complete
      }
    }
    if(!draw)return preferred
    this.line=draw.slice(1)
    return draw[0]
  }
}
