import test from 'node:test'
import { strict as assert } from 'node:assert'
import { readFileSync } from 'node:fs'
import { createPosition, play, PASS, STOP, pointId, moveId, illegalReason } from '../engine/index.js'
import { replay, choices } from '../ai/environment.js'
import { seats, classify, gainMove, PracticeTree } from '../ai/m4/practice.js'
import { biasClosing, closingTargets } from '../ai/m4/closing.js'
import { alternatives, attackPoint, capturePoint, trapped } from '../ai/m4/tactics.js'

const specimen=JSON.parse(readFileSync(new URL('./lead18-turn264.json',import.meta.url)))
test('game 18 two-turn threat is detected before E11 closes a liberty',()=>{
  const before=replay(specimen.actions.slice(0,-3),300)
  const hop=play(before,specimen.actions.at(-3))
  assert.ok(hop.chain)
  assert.equal(attackPoint(hop),-1)
  assert.ok(!alternatives(before,choices(before),{guard:true}).bad.includes(specimen.actions.at(-3)))
  const trap=play(hop,specimen.actions.at(-2))
  assert.equal(capturePoint(trap),-1)
  assert.equal(attackPoint(trap,17),pointId('E11'))
  const defense=play(trap,pointId('E11'))
  assert.equal(defense.turn,263)
  assert.equal(choices(defense).length,45)
  assert.equal(trapped(defense,17),true)
  assert.equal(trapped(defense,17,3),false)
  assert.equal(trapped(defense,20),false)
  assert.equal(trapped({...defense,maxTurns:264},17),false)
  assert.equal(attackPoint({...trap,history:[...trap.history,defense.board.join('')]},17),-1)
})

test('proof checks every legal completion and uses real captures',()=>{
  const defense=replay(specimen.actions,300)
  let count=0
  function visit(s) {
    for (const id of choices(s)) {
      const t=play(s,id)
      if (t.chain) visit(t)
      else {
        count++
        const p=capturePoint(t,17)
        assert.ok(p>=0 && p<121)
        assert.ok(play(t,p).last.captured.length>=17)
      }
    }
  }
  visit(defense)
  assert.equal(count,45)
  const noThreat=replay([60,0,61,1],300)
  assert.equal(trapped(noThreat),false)
})

test('midgame reduces exploration only on student turns against frozen models',()=>{
  const c={actors:64,practice:{start:2080,schedule:[7135,4256,4640,7135]},closing:{cycle:8},
    recovery:{minimum:12,opening:18,explore:0},simulations:2,seed:14}
  const state=replay([60,0,61,1],300)
  assert.equal(new PracticeTree(state,c,2082,4).evaluation,false)
  const mid={...state,turn:90}
  assert.equal(new PracticeTree(mid,c,2080,90).evaluation,false)
  assert.equal(new PracticeTree(mid,c,2082,90).evaluation,true)
  assert.equal(new PracticeTree(mid,{...c,recovery:null},2082,90).evaluation,false)
})

const cfg={actors:96,practice:{start:1536,schedule:[4256,4640,4256]}}
test('history schedule is deterministic, colour-balanced and independent of workers',()=>{
  const n={}
  for (let i=1536;i<1824;i++) {
    const {teacher,student}=seats(cfg,i)
    const key=teacher+'-'+student
    n[key]=(n[key]??0)+1
  }
  assert.deepEqual(n,{'0-0':144,'4256-1':48,'4256-2':48,'4640-1':24,'4640-2':24})
  assert.deepEqual(seats(cfg,1826),{teacher:4256,student:1})
  assert.throws(()=>seats(cfg,1535))
})

test('closing schedule includes the frozen incumbent, while earlier schedules remain stable',()=>{
  const c={actors:64,practice:{start:1824,schedule:[7135,4256,4640,7135]},closing:{cycle:8}}
  const tally={}
  for(let id=1824;id<2080;id++) {
    const {teacher,student}=seats(c,id)
    const k=teacher+'-'+student
    tally[k]=(tally[k]??0)+1
  }
  assert.deepEqual(tally,{'0-0':64,'7135-1':48,'7135-2':48,'4256-1':24,
    '4256-2':24,'4640-1':24,'4640-2':24})
  assert.deepEqual(seats(c,2087),{teacher:7135,student:2})
})

test('late training bias leaves the input intact and spares forced or winning passes',()=>{
  const cells=Array(121).fill(0)
  for (const i of [60,61,62,63,64,65,66,67,68,69]) cells[i]=1
  cells[0]=2
  const early=createPosition(cells)
  const s={...early,turn:220}
  assert.equal(closingTargets(early,choices(early)),null)
  const targets=closingTargets(s,choices(s))
  assert.ok(targets.preferred.length)
  assert.ok(targets.preferred.every(id=>targets.safe.includes(id) && !illegalReason(s,id)))
  const logits=new Float32Array(1281)
  const revised=biasClosing(logits,targets)
  assert.ok(revised[PASS]<0 && revised[targets.preferred[0]]>0)
  assert.ok(logits.every(x=>x===0))
  const reply=play({...s,toPlay:2},PASS)
  assert.equal(closingTargets(reply,choices(reply)),null)
  assert.equal(closingTargets({...s,turn:299},choices(s)),null)
  const full=Array(121).fill(1)
  full[0]=full[120]=0
  const finished={...createPosition(full),turn:250}
  assert.equal(closingTargets(finished,choices(finished)),null)
  const forced=play(finished,PASS)
  assert.equal(closingTargets(forced,choices(forced)),null)
})
function root(s) {
  const t=new PracticeTree(s,{simulations:2,seed:25},0,0)
  t.inputs()
  return t.root.ids
}

test('training avoids a first pass with a safe gain but secures a winning reply or forced pass',()=>{
  const s=replay([60,0,61,PASS,62,1],300)
  const gain=gainMove(s,choices(s))
  assert.ok(gain>=0 && gain<121)
  assert.ok(!root(s).includes(PASS))
  assert.ok(choices(s).includes(PASS))
  const winning=replay([60,0,61,1,62,PASS],300)
  assert.deepEqual(root(winning),[PASS])
  assert.equal(gainMove(winning,choices(winning)),-1)
  assert.deepEqual(root(replay([60,0,61,PASS,62,1],7)),[PASS])
  const b=Array(121).fill(1)
  b[0]=b[120]=0
  const forced=play(createPosition(b),PASS)
  assert.deepEqual(root(forced),[PASS])
  assert.deepEqual(root(createPosition(b)),[PASS])
})

test('risk and gain labels are disjoint and preserve a legal jump in progress',()=>{
  const s=replay([0,1],300)
  const {safe,risky}=classify(s,choices(s),1)
  assert.ok(risky.includes(60))
  assert.ok(safe.includes(2))
  assert.ok(safe.every(a=>!risky.includes(a) && !illegalReason(s,a)))
  const b=Array(121).fill(0)
  for (const p of ['I3','I4','I6']) b[pointId(p)]=1
  const chain=play(createPosition(b),moveId(pointId('I3'),pointId('I5')))
  assert.ok(chain.chain)
  assert.equal(gainMove(chain,choices(chain)),-1)
  assert.ok(root(chain).includes(STOP))
  assert.ok(!root(chain).includes(PASS))
})
