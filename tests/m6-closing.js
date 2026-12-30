// Recompute the endgame table from exported actions alone. One turn is one
// complete move, even when the policy made several decisions for a jump.
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {PASS, SIZE, matchResult, play, restoreMatch, review, score} from '../engine/index.js'

const files=process.argv.slice(2)
if(!files.length){
  const dir='ai/m6/results160', index=JSON.parse(readFileSync(dir+'/index.json','utf8'))
  files.push(dir+'/training.json')
  for(const match of [index.round,index.challenge,index.control].filter(Boolean))
    files.push(dir+'/league/'+match+'/games.json')
}

for(const file of files) {
  const set=JSON.parse(readFileSync(file,'utf8'))
  const {maxTurns,rules}=set.config??set
  assert.equal(maxTurns,160)
  assert.equal(rules,'rescue')
  assert.ok(set.games.length)
  const stats={file,games:set.games.length,limit:0,doublePass:0,open:0,dense:0,tail:0,
    moves:0,reversals:0,flatMoves:0,bigCaptures:0,passed:0,finalPass:0,winningReplies:0,
    missedReplies:0,missedAndLost:0,losingRepliesTaken:0,at140:0,changed:0,flips:0}
  for(const g of set.games) {
    const m=restoreMatch(JSON.stringify({format:'chiqi/2',maxTurns,rules,autoResign:false,actions:g.actions}))
    const {state:s,frames:f}=m, verdict=matchResult(m)
    assert.ok(verdict && !s.chain && !m.resigned)
    assert.deepEqual([s.turn,s.terminal,verdict.winner,...verdict.total.slice(1)],
      [g.summary.turns,g.summary.reason,g.summary.winner,g.summary.blackScore,g.summary.whiteScore])
    assert.ok(['limit','passes'].includes(s.terminal))
    stats[s.terminal==='limit'?'limit':'doublePass']++
    const holes=s.board.filter(x=>!x).length
    stats.open+=holes
    stats.dense+=Number(holes<=Math.floor(SIZE/10))
    const prefix=set.config?(g.start?.turn??0):4
    // A static snapshot uses the same rescue rule. It is not a rematch
    // with an earlier horizon or evidence of the best possible play.
    if(prefix<140 && s.turn>140) {
      const winner=review(f[140]).after.winner
      stats.at140++
      stats.changed+=Number(verdict.winner!==winner)
      stats.flips+=Number(Boolean(winner && verdict.winner && verdict.winner!==winner))
    }
    for(let t=prefix+1;t<=s.turn;t++) {
      const now=f[t], before=f[t-1], {type,path,captured}=now.last
      const passed=type==='pass'
      stats.passed+=Number(passed)
      stats.finalPass+=Number(passed && t===maxTurns)
      if(before.passStreak===1) {
        const win=review(play(before,PASS)).after.winner
        if(win===before.toPlay) {
          stats.winningReplies++
          stats.missedReplies+=Number(!passed)
          stats.missedAndLost+=Number(!passed && verdict.winner!==win && verdict.winner!==0)
        } else if(win && passed) stats.losingRepliesTaken++
      }
      if(t<=s.turn-20)continue
      stats.tail++
      stats.bigCaptures+=Number(captured.length>=12)
      if(path.length<2)continue
      stats.moves++
      const a=score(before.board), b=score(now.board)
      stats.flatMoves+=Number(a.total[1]===b.total[1] && a.total[2]===b.total[2])
      const prev=f[t-2]?.last?.path
      if(prev?.length>1 && path[0]===prev.at(-1) && path.at(-1)===prev[0])stats.reversals++
    }
  }
  assert.ok(stats.tail>0 && stats.reversals<=stats.moves && stats.moves<=stats.tail)
  assert.equal(stats.doublePass+stats.limit,stats.games)
  console.log(JSON.stringify(stats))
}
