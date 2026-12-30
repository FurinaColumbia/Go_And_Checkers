import test from 'node:test'
import assert from 'node:assert/strict'
import {
  BLACK, WHITE, ACTIONS, PASS, STOP, POINTS, observe, reward, createGame, score, play,
  newMatch, advance, restoreMatch, serializeMatch, legalActions
} from '../engine/index.js'

// Slow reference: reconstruct adjacency geometrically, scan the whole board
// after each move, and remove all surrounded enemy groups simultaneously.
const neighbors = POINTS.map(p => POINTS.filter(q =>
  (q.x-p.x)**2 + 3*(q.y-p.y)**2 === 4
).map(q => q.id))
function dead(cells, color) {
  const remaining = new Set(POINTS.filter(p => cells[p.id] === color).map(p => p.id))
  const removed = []
  while (remaining.size) {
    const first = remaining.values().next().value
    const list = [first]
    remaining.delete(first)
    let alive = false
    for (const i of list) {
      for (const j of neighbors[i]) {
        if (!cells[j]) alive = true
        else if (remaining.delete(j)) list.push(j)
      }
    }
    if (!alive) removed.push(...list)
  }
  return removed
}
function reference(s, id) {
  if (s.terminal) return null
  if (id === PASS) return s.chain ? null : s.board
  if (id === STOP) return s.chain ? s.board : null
  const {type, from, to, via} = ACTIONS[id]
  if (s.board[to] || (from !== -1 && s.board[from] !== s.toPlay)) return null
  if (s.chain && (type !== 'jump' || from !== s.chain.at(-1) || s.chain.includes(to))) return null
  if (type === 'jump' && !s.board[via]) return null
  const next = [...s.board]
  next[to] = s.toPlay
  if (from !== -1) next[from] = 0
  for (const i of dead(next, 3-s.toPlay)) next[i] = 0
  if (dead(next, s.toPlay).length || s.history.includes(next.join(''))) return null
  return next
}

test('sampled complete legal sets and rollout transitions match independent full-board settlement', () => {
  let seed = 7429
  const random = () => (seed = (Math.imul(seed,1664525)+1013904223) >>> 0) / (2**32)
  const hits = { place:0, step:0, jump:0, chain:0, stop:0, capture:0 }
  for (let i = 0; i < 4; i++) {
    let m = newMatch()
    while (!m.state.terminal) {
      const s = m.state
      const options = legalActions(s)
      if (s.turn % 29 === 0 || s.chain) {
        const expected = ACTIONS.filter(a => reference(s,a.id)).map(a => a.id)
        assert.deepEqual([...options].sort((a,b) => a-b),expected)
        const mask = observe(s).mask
        assert.deepEqual(ACTIONS.filter(a => mask[a.id]).map(a => a.id), expected)
      }
      if (s.chain) hits.chain++
      const id = options[Math.floor(random()*options.length)]
      const expected = reference(s,id)
      const t = play(s,id)
      assert.deepEqual(t.board, expected)
      assert.equal(t.toPlay, t.chain ? s.toPlay : 3-s.toPlay)
      assert.equal(t.turn, s.turn + (t.chain ? 0 : 1))
      assert.equal(t.history.length, t.turn + 1)
      assert.equal(t.history.at(-1), t.chain ? s.history.at(-1) : t.board.join(''))
      const type = ACTIONS[id].type
      hits[type] = (hits[type] ?? 0) + 1
      if (t.captures[s.toPlay] !== s.captures[s.toPlay]) {
        assert.equal(t.chain,null)
        hits.capture++
      }
      m = advance(m,id)
      assert.deepEqual(m.state,t)
      assert.ok(m.actions.length <= s.maxTurns*121)
    }
    const final = m.state
    assert.ok(final.turn<=300)
    const result = score(final.board)
    assert.equal(result.total[BLACK] + result.total[WHITE] + result.neutral,121)
    assert.equal(reward(final,WHITE) + reward(final,BLACK),0)
    assert.deepEqual(restoreMatch(serializeMatch(m)).state,final)
    assert.equal(observe(final).mask.some(Boolean),false)
  }
  for (const [name, count] of Object.entries(hits)) assert.ok(count>0,name)
})

test('an isolated state can be branched without history leakage', () => {
  const base = createGame()
  const a = play(base,60)
  const b = play(base,1)
  const sample = observe(a)
  sample.cells.fill(0)
  sample.mask.fill(0)
  assert.equal(a.board[60],BLACK)
  assert.equal(b.board[60],0)
  assert.notDeepEqual(a.history,b.history)
  assert.equal(base.history.length,1)
  assert.ok(observe(a).mask[1])
})
