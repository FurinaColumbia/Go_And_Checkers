// Export real continuations for the human game. Keep a control line even
// when the new choice is still vulnerable, to avoid hiding regressions.
import { readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { ACTIONS, POINTS, restoreMatch, play } from '../../engine/index.js'
import { attackPoint, capturePoint, margin } from './tactics.js'

const dir=process.argv[2],step=Number(process.argv[3])
const read=file=>JSON.parse(readFileSync(join(dir,file),'utf8'))
const {status:{config:{maxTurns,practice}}}=read('summary.json')
const budget=Number(process.argv[4]??16)
if (![16,32].includes(budget)) throw new Error('Expected 16 or 32 simulations')
const suffix=budget===16?'':'-'+budget
const before=read('comeback-'+practice.step+suffix+'.json'),after=read('comeback-'+step+suffix+'.json')
if (before.summary.simulations!==budget || after.summary.simulations!==budget ||
    JSON.stringify(before.selected)!==JSON.stringify(after.selected)) throw new Error('Different benchmark')
const save=(name,actions)=>{
  const json=JSON.stringify({format:'chiqi/1',maxTurns,actions})
  const {state}=restoreMatch(json)
  if (state.chain) throw new Error('Incomplete move')
  writeFileSync(join(dir,name+'.json'),json)
  return state
}
const won=g=>g.summary.winner===g.color
const flips=[]
for (const [i,p] of before.selected.entries()) {
  const a=before.games[i],b=after.games[i]
  if (a.color!==b.color || p.actions.some((id,k)=>a.actions[k]!==id || b.actions[k]!==id))
    throw new Error('Mismatched prefix')
  if (won(a)===won(b)) continue
  flips.push({i,p,a,b})
}
for (const positive of [true,false]) {
  const result=flips.filter(r=>won(r.b)===positive)
    .sort((x,y)=>y.p.color-x.p.color || x.p.startMargin-y.p.startMargin)[0]
  if (!result) continue
  const {p,a,b}=result, name=(positive?'turnaround':'setback')+suffix
  const root=save(name+'-120',p.actions)
  const original=save(name+'-'+practice.step,a.actions)
  const latest=save(name+'-'+step,b.actions)
  if (root.turn!==120 || !original.terminal || !latest.terminal ||
      margin(root,p.color)!==p.startMargin) throw new Error('Invalid continuation')
  console.log({name,file:p.file,source:p.sourceId+1,continuation:p.id+1,color:p.color,
    initial:p.startMargin,old:margin(original,p.color),now:margin(latest,p.color)})
}
const {cases,tests}=read('positions.json')
const i=cases.findIndex(c=>c.kind==='threat' && c.game===18 && c.turn===262 &&
  c.file==='duel-8039-7135-16-20-fresh.json')
if (budget===16 && i>=0) {
  const root=save('threat-before',cases[i].actions)
  for (const test of tests) {
    const {actions,unsafe}=test.answers[i]
    const s=actions.reduce(play,root)
    if (s.turn!==root.turn+1 || s.chain ||
        (capturePoint(s)>=0 || attackPoint(s)>=0)!==unsafe) throw new Error('Bad threat result')
    if (test.step===practice.step || test.step===step) save('threat-'+test.step,[...cases[i].actions,...actions])
    const moves=actions.map(a=>[ACTIONS[a].type,POINTS[ACTIONS[a].from]?.name,
      POINTS[ACTIONS[a].to]?.name].filter(Boolean).join(' '))
    console.log({step:test.step,moves,unsafe,attack:POINTS[attackPoint(s)]?.name})
  }
}
