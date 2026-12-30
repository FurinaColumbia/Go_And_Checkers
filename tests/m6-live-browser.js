// Exercise all four real networks. Defaults to CPU, or set CHIQI_M6_DEVICE=cuda.
// Run "npm run build" first. CHIQI_PYTHON and CHIQI_BROWSER override discovery.
import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { readFileSync, writeFileSync, mkdirSync, existsSync } from 'node:fs'
import { join } from 'node:path'
import { createInterface } from 'node:readline'
import { launchBrowser, controls } from './m6-ui-driver.js'
import { restoreMatch, advance, pointId, moveId, score, PASS, WHITE, matchResult, shouldResign } from '../engine/index.js'
import { auditGame } from '../ai/audit.js'

const out='test-output'
mkdirSync(out,{recursive:true})
const kind=process.argv[2] || 'champions'
assert.ok(['champions','initial','candidates'].includes(kind))
const device=process.env.CHIQI_M6_DEVICE||'cpu'
assert.ok(['cpu','cuda'].includes(device))
const prefix='m6-live-'+(device==='cuda'?'cuda-':'')+(kind==='champions'?'':kind+'-')
const python=process.env.CHIQI_PYTHON || [
  '.venv-m6/Scripts/python.exe','.venv-m3/Scripts/python.exe','.venv-m6/bin/python','.venv-m3/bin/python'
].find(existsSync) || (process.platform==='win32'?'python':'python3')

// The Windows venv redirector runs a separate process. Give the actual server
// a private stdin lifetime and a normal Ctrl+C shutdown, including on parent exit.
const entry=`
import os, threading, _thread
from ai.m6.server import main
def shutdown():
    os.read(0, 1)
    _thread.interrupt_main()
threading.Thread(target=shutdown, daemon=True).start()
raise SystemExit(main())
`
const child=spawn(python,['-B','-X','utf8','-u','-c',entry,'--device',device,'--port','0','--no-browser','--kind',kind],
  {windowsHide:true,stdio:['pipe','pipe','inherit']})
const closed=new Promise(resolve=>child.once('close',resolve))
const startup=new Promise((resolve,reject)=>{
  const lines=createInterface({input:child.stdout})
  const timer=setTimeout(()=>reject(Error(device+' 服务启动超时')),90000)
  child.once('error',reject)
  child.once('close',code=>{
    clearTimeout(timer)
    reject(Error(device+' 服务未能启动，退出码 '+code))
  })
  lines.on('line',line=>{
    if (/^http:\/\/127\.0\.0\.1:\d+\/$/.test(line)) {
      clearTimeout(timer)
      resolve(line)
    }
  })
})
const delay=ms=>new Promise(resolve=>setTimeout(resolve,ms))
const report=[]
const errors=[]
let page,browser,status
try {
  const host=await startup
  browser=await launchBrowser()
  page=await browser.newPage({viewport:{width:1366,height:768},acceptDownloads:true})
  page.setDefaultTimeout(8000)
  page.on('pageerror',e=>errors.push(e.message))
  page.on('request',r=>{
    if (!r.url().startsWith(host) && !r.url().startsWith('blob:'+host)) errors.push(r.url())
  })
  const {at,el,click,cell,saved,ok,dismiss,mode,fresh,load}=controls(page)
  const match=async()=>restoreMatch(JSON.stringify(await saved()))
  const record=(actions,maxTurns=300)=>({format:'chiqi/1',actions,maxTurns})
  const snap=async name=>{
    await page.mouse.move(3,3)
    await delay(420)
    await page.screenshot({path:join(out,prefix+name+'.png')})
  }
  const [catalogReply]=await Promise.all([page.waitForResponse(host+'api/models'),page.goto(host)])
  const catalog=await catalogReply.json()
  assert.equal(catalog.device,device)
  assert.equal(catalog.kind,kind)
  const tiers=['Luna','Terra','Sol','Astra'],levels=['fast','standard','deep','extreme']
  assert.deepEqual(catalog.models.map(m=>m.tier),tiers)
  assert.deepEqual(catalog.levels,{fast:8,standard:32,deep:64,extreme:128})
  console.log(device.toUpperCase()+' / '+kind+'   '+catalog.models.map(m=>m.tier+' '+m.step).join('   '))
  await at('recommend').waitFor()
  if(kind==='candidates') assert.match(await at('ai-info').innerText(),/候选/)
  if(kind==='initial') assert.match(await at('ai-info').innerText(),/初始/)
  await click('sound')

  // Check the wire request, immutable model ID and exact engine state after
  // each response. A hint must leave the saved match completely unchanged.
  const request=async (tier,level,action,hint=false)=>{
    const [response]=await Promise.all([page.waitForResponse(host+'api/move',{timeout:60000}),action()])
    const input=response.request().postDataJSON()
    const output=await response.json()
    assert.equal(response.status(),200,JSON.stringify(output))
    assert.equal(input.tier,tier)
    assert.equal(input.level,level)
    const model=catalog.models.find(x=>x.tier===tier)
    assert.equal(input.sha256,model.sha256)
    assert.equal(output.tier,tier)
    assert.equal(output.sha256,model.sha256)
    assert.equal(output.step,model.step)
    assert.equal(output.simulations,catalog.levels[level])
    assert.ok(Number.isFinite(output.elapsedMs))
    let next=restoreMatch(JSON.stringify(input.record))
    const turn=next.state.turn
    for (const id of output.actions) {
      assert.equal(next.state.turn,turn)
      next=advance(next,id)
    }
    assert.equal(next.state.turn,turn+1)
    assert.equal(next.state.chain,null)
    if (hint) {
      await page.waitForFunction(()=>document.querySelector('#recommend').textContent.includes('收起'))
      assert.deepEqual((await saved()).actions,input.record.actions)
    } else {
      await page.waitForFunction(n=>document.querySelectorAll('.record-row').length===n,turn+1)
      assert.deepEqual((await saved()).actions,next.actions)
    }
    report.push({tier,level,turn:turn+1,hint,actions:output.actions,elapsedMs:output.elapsedMs})
    return next
  }

  const hint=await request('Luna','standard',()=>click('recommend'),true)
  assert.equal(hint.rules,'rescue')
  assert.equal((await match()).state.turn,0)
  assert.equal(hint.state.maxTurns,160)
  assert.equal(await el('.on-board').count(),0)
  assert.match(await at('hint').innerText(),/Luna 推荐/)
  if (hint.state.last.type==='place') await el('#suggestion circle').first().waitFor()
  await snap('hint')
  await click('recommend')
  assert.equal(await el('#suggestion circle').count(),0)

  // 4 models × 4 actual search budgets. Alternate seats for each combination.
  for(const [i,tier] of tiers.entries()) {
    for(const [j,level] of levels.entries()) {
      const human=(i+j)%2?'2':'1'
      if (human==='1') {
        await fresh({tier,level,human})
        await request(tier,level,()=>cell('I5').click())
        assert.deepEqual((await saved()).actions.slice(0,1),[pointId('I5')])
        await click('undo')
        await ok()
        assert.equal((await match()).state.turn,0)
      } else {
        await request(tier,level,()=>fresh({tier,level,human}))
        assert.ok(await at('undo').isDisabled())
        assert.equal((await match()).state.turn,1)
      }
      assert.equal((await saved()).session.human,Number(human))
      assert.equal((await saved()).maxTurns,160)
      assert.ok(await at('recommend').isVisible())
    }
    console.log('通过  '+tier+' 双方执色与 8 / 32 / 64 / 128 次思考')
  }

  await request('Terra','fast',()=>fresh({human:'2',tier:'Terra',level:'fast'}))
  const opening=(await saved()).actions
  const point=opening[0]===pointId('I5')?'I6':'I5'
  await request('Terra','fast',()=>cell(point).click())
  await page.reload()
  await at('recommend').waitFor()
  assert.equal((await match()).state.turn,3)
  assert.equal((await saved()).session.players[1].tier,'Terra')
  await click('undo')
  await ok()
  assert.deepEqual((await saved()).actions,opening)
  console.log('通过  推荐不自动落子、重载后悔棋、保留执白前的 AI 首手')

  const watch={mode:'watch',black:'Sol',white:'Astra',level:'fast'}
  await request('Sol','fast',()=>fresh(watch))
  await click('ai-pause')
  await at('ai-step').waitFor()
  await delay(950)
  assert.equal((await match()).state.turn,1)
  await request('Astra','fast',()=>click('ai-step'))
  await delay(950)
  assert.equal((await match()).state.turn,2)
  await click('first')
  await cell('I5').click()
  assert.equal((await match()).state.turn,2)
  await click('live')
  await request('Sol','fast',()=>click('ai-pause'))
  await click('ai-pause')
  await page.reload()
  await at('ai-step').waitFor()
  assert.equal((await match()).state.turn,3)
  await click('ai-info')
  assert.match(await at('dialog-body').innerText(),/Sol/)
  assert.match(await at('dialog-body').innerText(),/Astra/)
  await snap('models')
  await dismiss()
  console.log('通过  Sol 对 Astra 观战，暂停、单手、回看、继续与重载')

  const jumpStart=[60,61,53,120,moveId(pointId('I5'),pointId('I7'))]
  assert.ok(restoreMatch(JSON.stringify(record(jumpStart))).state.chain)
  await load(record(jumpStart,5),watch)
  const result=await request('Sol','fast',()=>click('ai-step'))
  assert.equal(result.state.terminal,'limit')
  assert.equal(result.state.last.type,'jump')
  assert.deepEqual(result.actions.slice(0,jumpStart.length),jumpStart)
  await el('#popup[open]').waitFor()
  assert.match(await at('dialog-body').innerText(),/手数上限/)
  await ok()
  const [download]=await Promise.all([page.waitForEvent('download'),click('export')])
  const exported=JSON.parse(readFileSync(await download.path(),'utf8'))
  assert.deepEqual(exported,record(result.actions,5))
  await load(exported)
  assert.ok(await at('end-info').isVisible())
  console.log('通过  真人棋谱连跳中交给 AI、手数上限、导出并导回终局')

  const example='示例棋谱/04-Sol与Astra续弈.json'
  if (existsSync(example)) {
    const mid=JSON.parse(readFileSync(example,'utf8'))
    const full=JSON.parse(readFileSync('示例棋谱/05-Sol与Astra全局.json','utf8'))
    const end=restoreMatch(JSON.stringify(full)).state
    assert.ok(end.terminal)
    assert.deepEqual(full.actions.slice(0,mid.actions.length),mid.actions)
    await load(mid,{...watch,level:'standard'})
    await at('ai-step').waitFor()
    const ready=await match()
    assert.deepEqual(ready.actions,mid.actions)
    assert.equal(ready.state.last.type,'jump')
    assert.ok(ready.state.last.path.length>=3)
    await snap('example')
    await request(ready.state.toPlay===WHITE?'Astra':'Sol','standard',()=>click('ai-step'))
    await load(full)
    await at('end-info').waitFor()
    assert.deepEqual(score((await match()).state.board),score(end.board))
    console.log('通过  正式比赛续弈和全局示例')
  }

  const old=JSON.parse(readFileSync('tests/lead18-turn264.json','utf8'))
  const oldMatch=restoreMatch(JSON.stringify(old))
  const short=record(old.actions.slice(0,oldMatch.ends[199]),200)
  await load(short,watch)
  await at('ai-step').waitFor()
  const last200=await request('Astra','fast',()=>click('ai-step'))
  assert.equal(last200.state.maxTurns,200)
  assert.equal(last200.state.turn,200)
  assert.equal(last200.state.terminal,'limit')
  await el('#popup[open]').waitFor()
  assert.match(await at('dialog-body').innerText(),/达到手数上限/)
  await ok()
  await page.reload()
  await at('end-info').waitFor()
  assert.equal((await match()).state.maxTurns,200)
  await click('new')
  assert.equal(await at('limit').inputValue(),'160')
  await click('limit-300')
  await mode({tier:'Terra'})
  await ok()
  assert.equal((await saved()).maxTurns,300)
  console.log('通过  200 手棋谱结算并恢复，新局默认 160 手，可切换至 300 手')
  const late=record(old.actions.slice(0,-1),old.maxTurns)
  await load(late,{tier:'Luna',level:'standard',human:'1'})
  const position=await match()
  assert.equal(position.state.turn,262)
  assert.equal(position.state.maxTurns,300)
  assert.equal(score(position.state.board).winner,WHITE)
  await snap('endgame')
  const end=await request('Luna','standard',()=>click('primary'))
  assert.deepEqual(end.actions.slice(-2),[PASS,PASS])
  assert.equal(end.state.terminal,'passes')
  await el('#popup[open]').waitFor()
  assert.match(await at('dialog-body').innerText(),/双方连续停着/)
  assert.match(await at('dialog-title').innerText(),/白方胜 14 分/)
  await snap('score')
  await ok()
  await click('undo')
  await ok()
  assert.deepEqual((await saved()).actions,late.actions)
  await load(late,watch)
  await snap('watch')
  await page.setViewportSize({width:390,height:844})
  await snap('mobile')
  await click('new')
  assert.equal(await at('limit').inputValue(),'160')
  await mode({tier:'Astra',human:'2',level:'deep'})
  await snap('setup')
  await dismiss()
  console.log('通过  262 手实战局面，真人黑停、AI 白跟停、264 手计分、终局悔棋')
  await page.setViewportSize({width:1366,height:850})
  const dead=JSON.parse(readFileSync('示例棋谱/08-终局十四子判死.json','utf8'))
  const claim={...dead,maxTurns:300,actions:[...dead.actions,PASS]}
  await load(claim,{...watch,white:'Luna',level:'standard'})
  await at('ai-step').waitFor()
  const claimed=await request('Luna','standard',()=>click('ai-step'))
  assert.equal(claimed.state.terminal,'passes')
  assert.deepEqual(matchResult(claimed).total.slice(1),[55,66])
  assert.deepEqual(score(claimed.state.board).total.slice(1),[70,51])
  await el('#popup[open]').waitFor()
  await snap('dead-detail')
  await ok()
  await click('analysis-score')
  await click('analysis-liberties')
  await snap('dead')
  await click('analysis-liberties')
  await click('analysis-score')
  console.log('通过  真实 AI 按判死后的分数跟停，白方 66 比 55 获胜')
  if(kind==='candidates'){
    const demo=JSON.parse(readFileSync('示例棋谱/10-白方是否认输.json','utf8'))
    await load(demo,{...watch,white:'Sol',level:'standard'})
    await at('ai-step').waitFor()
    const start=await match()
    assert.ok(start.autoResign)
    const [response]=await Promise.all([page.waitForResponse(host+'api/move',{timeout:60000}),click('ai-step')])
    const body=await response.json()
    assert.equal(response.status(),200,JSON.stringify(body))
    assert.ok(shouldResign(start,body.assessment),JSON.stringify(body.assessment))
    await el('#popup[open]').waitFor()
    const stopped=await match()
    assert.equal(stopped.resigned,WHITE)
    assert.deepEqual(stopped.assessment,body.assessment)
    assert.deepEqual(stopped.actions,start.actions)
    await snap('concede')
    await ok()
    await page.reload()
    await at('end-info').waitFor()
    assert.equal((await match()).resigned,WHITE)
    await click('undo')
    await ok()
    await at('ai-step').waitFor()
    assert.equal((await match()).autoResign,false)
    assert.equal((await match()).state.turn,193)
    await request('Sol','standard',()=>click('ai-step'))
    assert.equal((await match()).state.turn,194)
    console.log('通过  真实 Sol 认输、重载、撤销认输与续弈',body.assessment)
  }
  if (process.env.CHIQI_M6_FULL_WATCH==='1') {
    // A full game through the browser, with a deliberate
    // midgame pause and page reload. Do not accelerate any in-game timers.
    await page.setViewportSize({width:1366,height:850})
    await click('new')
    await mode(watch)
    const limit=160
    assert.equal(await at('limit').inputValue(),String(limit))
    await at('auto-resign').uncheck()
    await ok()
    for (const target of [50,100,150,limit]) {
      await page.waitForFunction(n=>document.querySelectorAll('.record-row').length>=n||
        document.getElementById('end-info').offsetWidth||
        document.getElementById('ai-retry').offsetWidth,target,{timeout:360000})
      const live=await match()
      assert.equal(live.state.maxTurns,limit)
      assert.ok(!(await at('ai-retry').isVisible()),await at('hint').innerText())
      console.log('完整观战　'+live.state.turn+' 手　'+live.actions.length+' 个动作')
      if(live.state.terminal) break
      assert.ok(live.state.turn<limit,'达到手数上限后未结算')
      if(target===100){
        await click('ai-pause')
        await at('ai-step').waitFor()
        const before=(await saved()).actions
        await page.reload()
        await at('ai-step').waitFor()
        await delay(1200)
        assert.deepEqual((await saved()).actions,before)
        await snap('watch100')
        await click('ai-pause')
      }
    }
    await el('#popup[open]').waitFor()
    await snap('watch-final')
    await ok()
    const [gameFile]=await Promise.all([page.waitForEvent('download'),click('export')])
    const raw=readFileSync(await gameFile.path(),'utf8')
    const done=restoreMatch(raw),fields=auditGame(done.actions,limit).fields
    assert.equal(done.state.maxTurns,limit)
    assert.equal(done.rules,'rescue')
    assert.deepEqual(done.actions,(await saved()).actions)
    assert.equal(done.state.terminal,fields.reason)
    assert.equal(done.state.turn,fields.turns)
    assert.deepEqual(score(done.state.board).total.slice(1),[fields.blackScore,fields.whiteScore])
    writeFileSync(join(out,prefix+'watch-game.json'),raw)
    console.log('通过  完整观战、暂停重载、导出和独立判局　'+JSON.stringify(fields)+'　结算 '+matchResult(done).total.slice(1).join('∶'))
  }
  assert.deepEqual(errors,[])
  writeFileSync(join(out,prefix+'results.json'),JSON.stringify({catalog,report},null,2)+'\n')
  console.log('通过  基础交互含 '+report.length+' 次真实 '+device.toUpperCase()+' 推理')
} catch(error) {
  if(page) {
    console.error(await page.locator('#hint').textContent({timeout:500}).catch(()=>''),errors)
    await page.screenshot({path:join(out,prefix+'failure.png')}).catch(()=>{})
  }
  throw error
} finally {
  child.stdin.end()
  await browser?.close()
  const timer=setTimeout(()=>child.kill(),10000)
  status=await closed
  clearTimeout(timer)
}
assert.equal(status,0,'测试服务未正常退出')
