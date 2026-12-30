import { POINTS, ACTIONS, PASS, STOP, moveId, pointAt } from '../engine/index.js'

// Dihedral group D6. Row coordinates represent (x/2, y*sqrt(3)/2).
// Directions, jump bridges, visited points and action targets transform together.
export const SYMMETRIES = Object.freeze(Array.from({length:12}, (_,k) => {
  const points = POINTS.map(p => {
    let x = k < 6 ? p.x : -p.x, y = p.y
    for (let r=0; r<k%6; r++) [x,y] = [(x-3*y)/2,(x+y)/2]
    return pointAt(x,y)
  })
  const actions = ACTIONS.map(({id,from,to}) =>
    id === PASS || id === STOP ? id : from < 0 ? points[to] : moveId(points[from],points[to]))
  if (new Set(points).size !== points.length || points.includes(-1) ||
      new Set(actions).size !== actions.length || actions.includes(-1)) throw new Error('Invalid symmetry')
  return Object.freeze({points:Object.freeze(points),actions:Object.freeze(actions)})
}))

export function permute(values, map) {
  if (values.length !== map.length) throw new RangeError('BAD_SHAPE')
  const out = new values.constructor(values.length)
  for (let i=0; i<values.length; i++) out[map[i]] = values[i]
  return out
}

export function augment(obs, index) {
  const transform = SYMMETRIES[index]
  if (!transform) throw new RangeError('BAD_SYMMETRY')
  return {
    ...obs, planes:obs.planes.map(channel => permute(channel,transform.points)),
    mask:permute(obs.mask,transform.actions),
    legal:obs.legal.map(id=>transform.actions[id])
  }
}
