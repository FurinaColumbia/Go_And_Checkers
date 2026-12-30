import test, {after} from 'node:test'
import assert from 'node:assert/strict'
import { spawn, spawnSync } from 'node:child_process'
import { mkdtempSync, existsSync, rmSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { tmpdir } from 'node:os'
import { once } from 'node:events'
import { setTimeout as sleep } from 'node:timers/promises'
import { configuration, game } from '../ai/games.js'
import { restoreMatch } from '../engine/index.js'

// All processes and files in these failure-injection tests are isolated.
const root=mkdtempSync(join(tmpdir(),'chiqi-recovery-'))
process.env.CHIQI_RUNS=root
const {openStore}=await import('../ai/store.js')
const {run}=await import('../ai/runner.js')
const {verify,report,exportGame}=await import('../ai/report.js')
const {independentAudit}=await import('../ai/audit.js')
after(()=>rmSync(root,{recursive:true,force:true,maxRetries:4,retryDelay:200}))

function read(name,fn) {
  const store=openStore(name)
  try { return fn(store) } finally { store.close() }
}
function compare(name) {
  read(name,store=>{
    const c=store.config
    assert.equal(store.status().status,'complete')
    assert.equal(verify(store).completed,c.games)
    assert.equal(independentAudit(store).games,c.games)
    for (let i=0;i<c.games;i++) {
      const expected=game(c,i)
      const row=store.row(i)
      assert.deepEqual(JSON.parse(row.actions),expected.actions)
      assert.deepEqual(JSON.parse(row.summary),expected.summary)
    }
  })
}

function start(name) {
  const proc=spawn(process.execPath,['ai/cli.js','run',name,'--mode','arena',
    '--players','mcts,heuristic','--pairs','1','--simulations','40',
    '--workers','1','--checkpoint','0.05'],{windowsHide:true,stdio:['ignore','pipe','pipe']})
  const exit=once(proc,'exit')
  let output=''
  proc.stderr.on('data',b=>{output+=b})
  const ready=async ()=>{
    for (let n=0;n<500;n++) {
      if (proc.exitCode!==null) throw new Error('进程过早退出 '+output)
      if (existsSync(join(root,name,'run.sqlite'))) {
        let saved
        try { saved=read(name,s=>s.row(0)) } catch { /* creation is atomic */ }
        if (saved && saved.turn>0 && !saved.summary) return saved
      }
      await sleep(10)
    }
    throw new Error('未观察到对局中检查点 '+output)
  }
  return {proc,exit,ready}
}

test('new sessions and resumes continue across a 13-hour clock jump without a time budget',async t=>{
  const config=configuration({games:6,maxTurns:16})
  const session=async (name,opts)=>{
    const clock=Date.now()
    const fake=t.mock.method(Date,'now',()=>clock)
    let jumped=false
    try {
      const result=await run(name,{...opts,workers:1,onProgress:()=>{
        if (!jumped) {
          jumped=true
          fake.mock.mockImplementation(()=>clock+13*3600000)
        }
      }})
      assert.ok(jumped)
      assert.equal(result.status,'complete')
      assert.ok(result.elapsed>=13*3600000)
    } finally { fake.mock.restore() }
  }
  await session('no-deadline',{config})
  const paused=await run('resume-no-deadline',{config,workers:1,signal:AbortSignal.abort()})
  assert.equal(paused.status,'paused')
  await session('resume-no-deadline',{})
})

test('a force-killed worker pool releases its lease and resumes with identical action histories',async()=>{
  const name='power-loss'
  const {proc,exit,ready}=start(name)
  let prefix
  try {
    prefix=await ready()
    assert.equal(read(name,s=>s.status().status),'running')
    await assert.rejects(run(name),/不能重复启动/)
  } finally {
    proc.kill('SIGKILL')
    await exit
  }
  assert.equal(read(name,s=>s.status().status),'interrupted')
  const saved=read(name,s=>s.row(0))
  assert.ok(saved.decisions>=prefix.decisions)
  assert.equal((await run(name,{workers:2})).status,'complete')
  assert.equal(read(name,s=>s.meta().sessions),2)
  compare(name)
})

test('external pause, shorter session, manual resume and idempotent complete run',async()=>{
  const name='external-pause'
  const {proc,exit,ready}=start(name)
  try {
    await ready()
    const request=spawnSync(process.execPath,['ai/cli.js','pause',name],{encoding:'utf8',windowsHide:true})
    assert.equal(request.status,0,request.stderr)
    assert.equal((await exit)[0],0)
  } finally {
    if (proc.exitCode===null) proc.kill('SIGKILL')
  }
  const before=read(name,s=>s.status())
  assert.equal(before.status,'paused')
  assert.equal(before.reason,'manual')
  assert.ok(before.pending>0)
  const short=await run(name,{workers:2,hours:0.00004})
  assert.equal(short.status,'paused')
  assert.equal(short.reason,'time')
  assert.ok(short.decisions>=before.decisions)
  await run(name,{workers:2})
  compare(name)
  const after=read(name,s=>s.status())
  await run(name)
  assert.deepEqual(read(name,s=>s.status()),after)
  await assert.rejects(run(name,{config:configuration()}),/同名任务/)
  read(name,s=>{
    assert.equal(report(s).games,2)
    assert.equal(restoreMatch(readFileSync(exportGame(s,1),'utf8')).state.turn,s.row(0).turn)
  })
})

test('a snapshot inside a multi-hop turn survives a restart, including stop and history',async()=>{
  const name='mid-chain'
  const config=configuration({games:3,mode:'random'})
  readSetup()
  function readSetup() {
    const store=openStore(name,config)
    try {
      const complete=game(config,0)
      const planned=game(config,1)
      let partial
      for (let i=1;i<planned.actions.length;i++) {
        const state=game(config,1,planned.actions.slice(0,i),{verifyOnly:true})
        if (state.turn < i) { partial=state; break }
      }
      assert.ok(partial)
      store.flush([complete,partial],100,'paused','manual')
    } finally { store.close() }
  }
  await run(name,{workers:2})
  compare(name)
  read(name,s=>{
    assert.throws(()=>s.flush([game(config,0)],0),/重复/)
    assert.equal(s.progress().done,3)
  })
})

test('a job cannot silently mix versions or roll back partial progress',async()=>{
  const s=openStore('bad-version',configuration({games:1}))
  s.flush([{index:0,turn:1,actions:[60],summary:null}],0,'paused')
  assert.throws(()=>s.flush([{index:0,turn:0,actions:[],summary:null}],0),/回退/)
  s.db.exec("UPDATE run SET version='other'")
  s.close()
  await assert.rejects(run('bad-version'),/代码已变动/)
  assert.equal(read('bad-version',s=>s.row(0).actions),'[60]')
  assert.throws(()=>openStore('../outside'),/任务名/)
})
