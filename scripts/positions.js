// Static board counts and a constructive lower bound for complete game records.
// See ai/复杂度.md for the two proofs. This does not play an AI tournament.
import { pathToFileURL } from 'node:url'
import { SIZE, NEIGHBORS, createPosition, createGame, moveId, play } from '../engine/index.js'
import { randomStream } from '../ai/environment.js'

function sampleBoards(n, seed) {
  const b=Array(SIZE)
  const rng=randomStream(seed)
  let legal=0
  for (let k=0;k<n;k++) {
    for (let i=0;i<SIZE;i++) b[i]=Math.floor(3*rng())
    try {
      createPosition(b)
      legal++
    } catch (e) {
      if (e.message!=='DEAD_GROUP') throw e
    }
  }
  const p=legal/n, total=3**SIZE
  return {seed,n,legal,p,estimate:p*total,standardError:Math.sqrt(p*(1-p)/n)*total}
}

// A fixed matching of the star. Greedily take a minimum-degree point
// and its minimum-degree remaining neighbor. Check the certificate below.
export function matching() {
  const free=new Set(NEIGHBORS.keys()), pairs=[]
  const neighbors=i=>NEIGHBORS[i].filter(j=>free.has(j))
  function pick(ids) {
    let best
    for (const i of ids) if (best===undefined || neighbors(i).length<neighbors(best).length) best=i
    return best
  }
  while (free.size) {
    const i=pick(free)
    free.delete(i)
    const j=pick(neighbors(i))
    if (j!==undefined) { free.delete(j); pairs.push([i,j]) }
  }
  if (pairs.length!==60 || new Set(pairs.flat()).size!==120 ||
    !pairs.every(([a,b])=>NEIGHBORS[a].includes(b))) throw new Error('Invalid matching')
  return pairs
}

export function witness(seed) {
  const rng=randomStream(seed)
  function take(list) { return list.splice(Math.floor(list.length*rng()),1)[0] }
  const free=matching(), movable=[[],[],[]]
  let s=createGame()
  function add(active) {
    const pair=take(free)
    if (active) movable[s.toPlay].push(pair)
    s=play(s,pair[Math.floor(rng()*2)])
  }
  for (let i=0;i<50;i++) add(true)
  for (let phase=0;phase<10;phase++) {
    const pool=movable.map(a=>a.slice())
    for (let j=0;j<24;j++) {
      const [a,b]=take(pool[s.toPlay])
      s=play(s,s.board[a]?moveId(a,b):moveId(b,a))
    }
    add(false)
  }
  return s
}

if (process.argv[1] && pathToFileURL(process.argv[1]).href===import.meta.url) {
  const example=witness(42)
  if (example.turn!==300 || example.terminal!=='limit' || new Set(example.history).size!==301) {
    throw new Error('Bad witness')
  }
  function fact(n) { return n<2 ? 1n : BigInt(n)*fact(n-1) }
  const records=fact(60)*2n**60n*(fact(25)/fact(13))**20n
  console.log('raw boards',String(3n**BigInt(SIZE)))
  console.log('300-turn games, lower bound',String(records))
  console.log(sampleBoards(1000000,20261229))
}
