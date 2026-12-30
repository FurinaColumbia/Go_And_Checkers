// Validate frozen search lines in the rules engine before showing the boards.
import {readFileSync} from 'node:fs'
import {POINTS, NEIGHBORS, ACTIONS, play, score, PASS} from '../../engine/index.js'
import {replay, choices} from '../environment.js'
import {moves} from './endings.js'

const {questions,solutions,starts}=JSON.parse(readFileSync(0,'utf8'))
function show(actions,color){
  const s=replay(actions,300)
  if (s.terminal || (color && s.toPlay!==color)) throw new Error('Invalid side or terminal question')
  return s
}
function check(s,actions){
  let t=s
  for (const id of actions){
    if (t.turn!==s.turn) throw new Error('Overlong answer')
    t=play(t,id)
  }
  if(t.turn!==s.turn+1 || t.chain) throw new Error('Incomplete answer')
}
const rows=questions.map((q,i)=>{
  const s=show(q.actions,q.color)
  for(const a of solutions) check(s,a[i])
  if(q.options){
    const lines=Array.from(moves(s),v=>v.line)
    const margins=q.options.map(v=>v.margin)
    if(JSON.stringify(lines)!==JSON.stringify(q.options.map(o=>o.line)) ||
       Math.max(...margins)!==q.best || Math.min(...margins)!==q.worst || q.turn!==s.turn+1 ||
       s.maxTurns-s.turn>3 || s.chain) throw new Error('Incomplete endgame')
  }
  if(q.kind.endsWith('pass') && (!s.passStreak || !choices(s).includes(PASS) ||
      (score(s.board).winner===s.toPlay)!==q.positive)) throw new Error('Invalid pass question')
  return {board:s.board.join(''),turn:s.turn+1}
})
const origins=starts.map(p=>show(p.actions).board.join(''))
console.log(JSON.stringify({rows,origins,points:POINTS,neighbors:NEIGHBORS,actions:ACTIONS}))
