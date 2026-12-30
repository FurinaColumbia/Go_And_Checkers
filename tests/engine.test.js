import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import {
  POINTS, SIZE, NEIGHBORS, ACTIONS, JUMPS, STEPS, ACTION_COUNT, PASS, STOP,
  BLACK, WHITE, EMPTY, pointId as p, moveId, legalActions, legalMask, observe, reward,
  createGame, createPosition, play, score, groupAt, illegalReason,
  newMatch, advance, undo, serializeMatch, restoreMatch
} from '../engine/index.js'

const go = (a, b) => moveId(p(a), p(b))
function setup(black, white, options) {
  const cells = Array(SIZE).fill(EMPTY)
  for (const [color, list] of [[BLACK, black], [WHITE, white]]) {
    for (const name of list) {
      assert.equal(cells[p(name)], EMPTY)
      cells[p(name)] = color
    }
  }
  return createPosition(cells, options)
}

test('121-point geometry, every undirected link and straight jump has a reverse', () => {
  assert.equal(SIZE, 121)
  assert.equal(ACTION_COUNT, 1281)
  assert.equal(STEPS.flat().length, 624)
  assert.equal(JUMPS.flat().length, 534)
  const counts = {}
  for (const { id, name } of POINTS) {
    assert.equal(p(name), id)
    const n = NEIGHBORS[id].length
    counts[n] = (counts[n] || 0) + 1
    for (const j of NEIGHBORS[id]) assert.ok(NEIGHBORS[j].includes(id))
    for (const a of JUMPS[id]) {
      const { from, via, to } = ACTIONS[a]
      assert.ok(NEIGHBORS[from].includes(via) && NEIGHBORS[via].includes(to))
      assert.equal(ACTIONS[moveId(to, from)].via, via)
      for (const d of ['x', 'y']) assert.equal(POINTS[from][d] + POINTS[to][d], 2 * POINTS[via][d])
    }
  }
  assert.deepEqual(counts, { 2: 6, 4: 36, 5: 6, 6: 73 })
  assert.equal(p('I5'), 60)
  assert.equal(go('A1', 'C2'), -1)
})

test('empty opening, alternating turns, immutable state and stable action masks', () => {
  const s = createGame()
  assert.equal(s.toPlay, BLACK)
  assert.equal(legalActions(s).length, 122)
  const t = play(s, p('I5'))
  assert.equal(t.toPlay, WHITE)
  assert.equal(s.board[60], 0)
  assert.throws(() => { t.board[60] = WHITE }, TypeError)
  assert.equal(legalMask(t)[60], 0)
  assert.equal(observe(t).cells[60], -1)
  assert.throws(() => play(t, 60), /OCCUPIED/)
  assert.throws(() => play(t, go('I5', 'I6')), /NOT_YOURS/)
  assert.throws(() => play(t, STOP), /NO_CHAIN/)
  for (const id of [-1, ACTION_COUNT, '60', NaN, undefined]) assert.throws(() => play(s, id), /UNKNOWN_ACTION/)
})

test('shared liberties count unique empty points, vacating the connecting stone gives air', () => {
  const s = setup(['I4', 'I5', 'I6'], [])
  assert.equal(groupAt(s.board, 60).liberties.length, 10)
  const t = play(s, go('I5', 'H6'))
  for (const key of ['I4', 'I6']) assert.ok(groupAt(t.board, p(key)).liberties.includes(60))
  assert.equal(groupAt(t.board, p('I4')).members.length, 1)
  assert.equal(groupAt(t.board, p('I6')).liberties.length, 8)
  assert.equal(groupAt(t.board, 60), null)
})

test('two adjacent enemies share their last liberty and are removed before suicide check', () => {
  const s = setup(['C1', 'C2', 'C3'], ['B1', 'B2'])
  assert.deepEqual(groupAt(s.board, p('B1')).liberties, [p('A1')])
  const t = play(s, p('A1'))
  assert.equal(t.captures[BLACK], 2)
  assert.equal(groupAt(t.board, 0).liberties.length, 2)
  assert.deepEqual(new Set(t.last.captured), new Set([1, 2]))
  const suicide = setup([], ['B1', 'B2'])
  assert.throws(() => play(suicide, 0), /SUICIDE/)
  assert.ok(!legalActions(suicide).includes(0))
})

test('a single move can capture two disconnected groups', () => {
  const victims = [p('I4'), p('I6')]
  const cells = Array(SIZE).fill(EMPTY)
  for (const v of victims) {
    cells[v] = WHITE
    for (const n of NEIGHBORS[v]) if (n !== p('I5')) cells[n] = BLACK
  }
  const t = play(createPosition(cells), p('I5'))
  assert.deepEqual(new Set(t.last.captured), new Set(victims))
})

test('jump cannot bend within one hop, jump into suicide, or skip an empty point', () => {
  const s = setup(['C1'], ['B1', 'B2'])
  assert.equal(illegalReason(s, go('C1', 'A1')), 'SUICIDE')
  assert.equal(illegalReason(s, go('C1', 'C3')), 'NO_BRIDGE')
  assert.equal(illegalReason(s, go('C1', 'D3')), 'UNKNOWN_ACTION')
})

test('turning over both colors, stop is optional, no backtracking or mixed actions', () => {
  const s = setup(['I5', 'H8'], ['I6'])
  const mid = play(s, go('I5', 'I7'))
  assert.deepEqual(mid.chain, [p('I5'), p('I7')])
  assert.equal(mid.toPlay, BLACK)
  assert.equal(mid.turn, 0)
  assert.equal(mid.history.length, 1)
  assert.equal(mid.board[p('I6')], WHITE)
  assert.equal(illegalReason(mid, go('I7', 'I5')), 'REVISIT')
  for (const id of [PASS, p('C3'), go('I7', 'I8'), go('H8', 'H7')]) {
    assert.equal(illegalReason(mid, id), 'CHAIN_ONLY')
  }
  assert.equal(observe(mid).jumpFrom, p('I7'))
  assert.equal(observe(mid).visited[p('I5')], 1)
  assert.deepEqual(legalActions(mid), [go('I7', 'G9'), STOP])
  const short = play(mid, STOP)
  assert.equal(short.toPlay, WHITE)
  assert.equal(short.turn, 1)
  assert.equal(short.board[p('I7')], BLACK)
  const end = play(mid, go('I7', 'G9'))
  assert.equal(end.turn, 1)
  assert.equal(end.toPlay, WHITE)
  assert.equal(end.chain, null)
  assert.deepEqual(end.last.path, ['I5', 'I7', 'G9'].map(p))
  assert.equal(end.board[p('H8')], BLACK)
  assert.equal(end.history.length, 2)
  assert.ok(!end.history.includes(mid.board.join('')))
})

test('capture in a chain ends it even with another available bridge', () => {
  const s = setup(['F9', 'E9', 'C3', 'C2', 'B1'], ['A1'])
  const mid = play(s, go('F9', 'D4'))
  assert.ok(mid.chain)
  const end = play(mid, go('D4', 'B2'))
  assert.equal(end.toPlay, WHITE)
  assert.equal(end.captures[BLACK], 1)
  assert.equal(end.chain, null)
  assert.equal(end.board[0], EMPTY)
  assert.equal(end.board[p('C2')], BLACK)
  assert.equal(end.board[p('D2')], EMPTY)
  assert.equal(end.turn, 1)
})

test('superko includes the starting board and tests jumps before allowing continuation', () => {
  const s = setup(['I5', 'H8'], ['I6'])
  const moved = play(play(s, go('I5', 'I7')), STOP)
  const afterPass = play(moved, PASS)
  assert.equal(illegalReason(afterPass, go('I7', 'I5')), 'REPETITION')
  const side = play(play(s, go('I5', 'I4')), PASS)
  assert.equal(illegalReason(side, go('I4', 'I5')), 'REPETITION')
  assert.equal(play(side, 0).passStreak, 0)
})

test('two passes, zero komi, neutral regions, area scoring and terminal rewards', () => {
  const empty = play(play(createGame(), PASS), PASS)
  assert.equal(empty.terminal, 'passes')
  assert.equal(score(empty.board).neutral, 121)
  assert.equal(reward(empty, BLACK), 0)
  assert.deepEqual(legalActions(empty), [])
  assert.throws(() => play(empty, PASS), /GAME_OVER/)
  const s = setup(['B1', 'B2'], ['Q1'])
  const result = score(s.board)
  assert.deepEqual(result.total, [0, 3, 1])
  assert.equal(result.owner[0], BLACK)
  assert.equal(result.neutral, 117)
  const ended = play(play(s, PASS), PASS)
  assert.equal(reward(ended, BLACK), 1)
  assert.equal(reward(ended, WHITE), -1)
  assert.equal(reward(s, BLACK), 0)
})

test('turn limit counts a multi-hop action once and does not cut the chain short', () => {
  let s = setup(['I5', 'H8'], ['I6'], { toPlay: WHITE, maxTurns: 2 })
  s = play(play(s, PASS), go('I5', 'I7'))
  assert.equal(s.terminal, null)
  s = play(s, go('I7', 'G9'))
  assert.equal(s.terminal, 'limit')
  assert.equal(s.turn, 2)
})

test('deterministic replay, undo a chain as a whole, reject corrupted data', () => {
  let m = newMatch()
  assert.equal(m.state.maxTurns,160)
  assert.equal(newMatch({rules:'rescue'}).state.maxTurns,160)
  assert.equal(createGame().maxTurns,300)
  for (const id of [p('I5'), p('I6'), p('H8'), p('Q1')]) m = advance(m, id)
  const mid = advance(m, go('I5', 'I7'))
  assert.deepEqual(undo(mid), m)
  assert.deepEqual(restoreMatch(serializeMatch(mid)), mid)
  const end = advance(mid, go('I7', 'G9'))
  assert.deepEqual(undo(end), m)
  assert.deepEqual(restoreMatch(serializeMatch(end)), end)
  for (const actions of [[0, 0], [STOP], [PASS, PASS, 1], [false], [9999]]) {
    assert.throws(() => restoreMatch(JSON.stringify({ format: 'chiqi/1', maxTurns: 300, actions })))
  }
  assert.throws(() => createGame({ maxTurns: 1 }), /BAD_LIMIT/)
  assert.throws(() => createPosition(Array(121).fill(WHITE)), /DEAD_GROUP/)
  assert.throws(() => restoreMatch('{}'), /BAD_RECORD/)
})

test('all three practice records reproduce the documented moves', () => {
  const example = name => restoreMatch(readFileSync(new URL('../示例棋谱/' + name + '.json',import.meta.url),'utf8'))
  const turn = advance(example('01-转向连跳'),go('I5','I7'))
  assert.deepEqual(legalActions(turn.state),[go('I7','G9'),STOP])
  const capture = advance(advance(example('02-吃子停跳'),go('F9','D4')),go('D4','B2'))
  assert.equal(capture.state.captures[BLACK],1)
  assert.equal(capture.state.toPlay,WHITE)
  const escape = advance(example('03-先提后判气'),p('A1'))
  assert.deepEqual(new Set(escape.state.last.captured),new Set([p('B1'),p('B2')]))
})
