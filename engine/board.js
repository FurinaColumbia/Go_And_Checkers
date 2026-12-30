// Coordinates use half-pitches horizontally and staggered rows vertically.
// Row-major point order and action order are part of the chiqi/1 replay format.
export const ROWS = Object.freeze([1, 2, 3, 4, 13, 12, 11, 10, 9, 10, 11, 12, 13, 4, 3, 2, 1])
const directions = [[2, 0], [1, 1], [-1, 1], [-2, 0], [-1, -1], [1, -1]]
const points = []
const byCoord = new Map()
const byName = new Map()
const coord = (x, y) => (y + 12) * 48 + x + 20
for (const [row, width] of ROWS.entries()) {
  for (let col = 0; col < width; col++) {
    const id = points.length
    const x = 2 * col + 1 - width
    const y = row - 8
    const name = String.fromCharCode(65 + row) + (col + 1)
    points.push(Object.freeze({ id, name, x, y, row, col }))
    byCoord.set(coord(x, y), id)
    byName.set(name, id)
  }
}
export const POINTS = Object.freeze(points)
export const SIZE = POINTS.length
export const pointId = name => byName.get(name) ?? -1
export const pointAt = (x, y) => Number.isInteger(x) && Number.isInteger(y) &&
  Math.abs(x) <= 12 && Math.abs(y) <= 8 ? (byCoord.get(coord(x, y)) ?? -1) : -1
const freezeLists = lists => Object.freeze(lists.map(list => Object.freeze(list)))
const rays = points.map(p => directions.map(([dx, dy]) => pointAt(p.x + dx, p.y + dy)))
export const NEIGHBORS = freezeLists(rays.map(list => list.filter(i => i >= 0)))

const actions = []
const steps = points.map(() => [])
const jumps = points.map(() => [])
const routes = new Int16Array(SIZE * SIZE).fill(-1)
function define(type, from = -1, to = -1, via = -1) {
  const id = actions.length
  actions.push(Object.freeze({ id, type, from, to, via }))
  if (from >= 0) routes[from * SIZE + to] = id
  return id
}
// A placement has the same ID as its destination. Movement IDs are directed.
for (const { id } of points) define('place', -1, id)
for (const { id } of points) {
  for (const to of NEIGHBORS[id]) steps[id].push(define('step', id, to))
}
for (const { id } of points) {
  rays[id].forEach((via, dir) => {
    if (via < 0) return
    const to = rays[via][dir]
    if (to >= 0) jumps[id].push(define('jump', id, to, via))
  })
}
export const PASS = define('pass')
export const STOP = define('stop')
export const STEPS = freezeLists(steps)
export const JUMPS = freezeLists(jumps)
export const ACTIONS = Object.freeze(actions)
export const ACTION_COUNT = actions.length
export const isPoint = i => Number.isInteger(i) && i >= 0 && i < SIZE
export function moveId(from, to) {
  return isPoint(from) && isPoint(to) ? routes[from * SIZE + to] : -1
}
