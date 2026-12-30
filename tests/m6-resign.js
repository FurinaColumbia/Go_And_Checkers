// Intercept loopback requests in Chromium. Test the built file, or pipe a
// candidate HTML build to "node tests/m6-resign.js -" before publishing it.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { text as readText } from 'node:stream/consumers'
import { launchBrowser, controls } from './m6-ui-driver.js'
import { PASS, pointId, moveId, restoreMatch, shouldResign } from '../engine/index.js'

const html = process.argv[2]==='-' ? await readText(process.stdin) : readFileSync('吃棋.html','utf8')
const host = 'http://127.0.0.1:8731'
const levels = {fast:8,standard:32,deep:64,extreme:128}
const models = ['Luna','Terra','Sol','Astra'].map((tier,i)=>({
  tier,step:500+i,parameters:300000,experimental:false,source:'fixture',sha256:String(i+1).repeat(64)
}))
const browser = await launchBrowser()
const page = await browser.newPage({viewport:{width:1366,height:768},acceptDownloads:true})
page.setDefaultTimeout(5000)
const {at,el,click,cell,saved,ok,mode,load} = controls(page)
const errors = [], requests = []
const low = {value:-.974,chosen:-.991}
let answer = {actions:[PASS],assessment:low}
page.on('pageerror',e=>errors.push(e.message))
await page.route('**/*',async route=>{
  const req = route.request(), url = new URL(req.url())
  try {
    assert.equal(url.origin,host)
    if(url.pathname==='/') return await route.fulfill({contentType:'text/html; charset=utf-8',body:html})
    if(url.pathname==='/favicon.ico') return await route.fulfill({status:204})
    if(url.pathname==='/api/models') return await route.fulfill({json:{models,levels,kind:'champions',device:'cpu'}})
    assert.equal(url.pathname,'/api/move')
    const body = req.postDataJSON(), model = models.find(m=>m.tier===body.tier)
    assert.equal(body.sha256,model.sha256)
    assert.deepEqual(Object.keys(body.record).sort(),['actions','format','maxTurns'])
    assert.equal(restoreMatch(JSON.stringify(body.record)).state.terminal,null)
    requests.push(body.record)
    await route.fulfill({json:{...model,simulations:levels[body.level],elapsedMs:5,...answer}})
  } catch(e) {
    errors.push(e.message)
    await route.abort().catch(()=>{})
  }
})

const game = async()=>restoreMatch(JSON.stringify(await saved()))
const record = (actions,format='chiqi/2')=>({format,maxTurns:200,actions})
const moves = names=>names.split(' ').map(s=>s==='-' ? PASS : pointId(s))
const download = async()=>{
  const [f]=await Promise.all([page.waitForEvent('download'),click('export')])
  return JSON.parse(readFileSync(await f.path(),'utf8'))
}
const text = id=>at(id).innerText()
const rule = name=>el('input[name="rules"][value="'+name+'"]')
const modal = ()=>el('#popup[open]').waitFor()
const watch = {mode:'watch'}
const local = {mode:'local'}
const turn = n=>page.waitForFunction(k=>document.querySelectorAll('.record-row').length===k,n)
const noOverflow = async()=>assert.deepEqual(await page.evaluate(()=>
  [...document.querySelectorAll('#popup[open], .dialog-body, .game-card, .actions, .record-card, .scoring-line, .limits')]
    .filter(n=>n.scrollWidth>n.clientWidth+1).map(n=>n.className)),[])

try {
  await page.goto(host)
  await at('recommend').waitFor()
  await click('sound')
  assert.equal((await game()).rules,'rescue')
  assert.equal((await game()).state.maxTurns,160)
  assert.ok((await game()).autoResign)
  await click('new')
  assert.ok(await rule('rescue').isChecked())
  assert.equal(await at('limit').inputValue(),'160')
  assert.equal(await at('limit-160').getAttribute('aria-pressed'),'true')
  for(const n of [160,300,200]) {
    await click('limit-'+n)
    assert.equal(await at('limit').inputValue(),String(n))
    assert.equal(await at('limit-'+n).getAttribute('aria-pressed'),'true')
  }
  await rule('classic').check()
  assert.ok(await at('auto-resign').isDisabled())
  assert.ok(!(await at('auto-resign').isChecked()))
  await rule('rescue').check()
  assert.ok(await at('auto-resign').isChecked())
  await at('auto-resign').uncheck()
  await mode(watch)
  assert.ok(!(await at('auto-resign').isChecked()))
  await mode(local)
  assert.ok(await at('auto-toggle').isHidden())
  await mode()
  for(const [width,height] of [[320,640],[390,844],[912,665],[1366,768]]) {
    await page.setViewportSize({width,height})
    await noOverflow()
    assert.ok(await el('#dialog-buttons .primary').evaluate(n=>n.getBoundingClientRect().bottom<=innerHeight))
  }
  await click('limit-160')
  await ok()
  assert.equal((await game()).state.maxTurns,160)
  assert.equal((await game()).autoResign,false)

  // Conceding before the first placement is reversible and exportable.
  await click('resign')
  assert.equal(await text('dialog-title'),'黑方认输？')
  await el('#dialog-buttons .outline').click()
  assert.equal((await game()).resigned,0)
  await click('resign')
  await ok()
  await modal()
  assert.equal(await text('dialog-title'),'白方胜')
  assert.equal(await el('.assessment').count(),0)
  await ok()
  assert.deepEqual(await download(),{format:'chiqi/2',maxTurns:160,actions:[],resigned:1})
  await page.reload()
  await at('end-info').waitFor()
  await click('undo')
  await ok()
  assert.equal((await game()).state.terminal,null)
  assert.equal((await game()).state.turn,0)

  // Old records keep their scoring mode even after a declaration and undo.
  const legacy = record([pointId('I5')],'chiqi/1')
  await load(legacy,local)
  assert.equal((await game()).state.maxTurns,200)
  await click('resign')
  await ok()
  await modal()
  assert.equal(await text('dialog-title'),'黑方胜')
  await ok()
  const declared = await download()
  assert.equal(declared.rules,'classic')
  assert.equal(declared.resigned,2)
  await load(declared)
  await click('undo')
  await ok()
  assert.deepEqual(await download(),legacy)
  const jump = moves('I5 I6 H8 Q1')
  jump.push(moveId(pointId('I5'),pointId('I7')))
  await load(record(jump),local)
  assert.ok(await at('resign').isDisabled())
  await click('first')
  assert.ok(await at('resign').isHidden())
  await click('live')
  assert.ok(await at('resign').isDisabled())
  console.log('通过　判死与经典设置、三档手数、空盘和经典局认输、导入悔棋、连跳与回看限制')

  // A1 is unconditionally lost. The mirror setup also threatens Q1.
  const forced = moves('B1 A1 C1 - C2 - C3 - -')
  await load(record(forced.slice(0,-1)),local)
  await click('primary')
  await modal()
  assert.equal(await text('dialog-title'),'黑方胜 121 分')
  assert.deepEqual(await el('.score-grid>*').allTextContents(),
    ['棋方','原分','存子','空地','总分','黑方','119','4','117','121','白方','1','0','0','0'])
  await el('.settlement summary').click()
  assert.match(await el('.settlement').innerText(),/白方 A1.*必死/)
  await ok()
  assert.equal(await el('[data-dead]').count(),1)
  await cell('A1').click()
  assert.match(await text('hint'),/结算时移除/)
  await click('prev')
  assert.equal(await el('[data-dead]').count(),0)
  await click('live')
  assert.equal(await el('[data-dead]').count(),1)
  await load(record(forced,'chiqi/1'))
  await click('end-info')
  assert.equal(await text('dialog-title'),'黑方胜 118 分')
  assert.equal(await el('[data-dead]').count(),0)
  await ok()
  await load(record(moves('B1 A1 C1 P1 C2 O1 C3 O2 Q1 O3 - -')))
  await click('end-info')
  assert.equal(await text('dialog-title'),'双方平局')
  assert.match(await text('settlement-note'),/双方.*全部保留/)
  assert.equal(await el('[data-dead]').count(),0)
  await ok()
  console.log('通过　单气群必死、原分与结算分、回看清除标记、经典不判死及双方同时必死保留')

  // All black placements are legal. White has repeatedly passed, leaving
  // an extreme deficit. Only an actual, validated AI answer may concede.
  const deficit = length=>Array.from({length},(_,i)=>i%2 ? PASS : i/2)
  const actions = deficit(121)
  const behind = {...record(actions),autoResign:true}
  assert.ok(shouldResign(restoreMatch(JSON.stringify(behind)),low))
  await load(behind,{human:'2'})
  await click('recommend')
  await page.waitForFunction(()=>document.querySelector('#hint').innerText.includes('推荐'))
  assert.equal((await game()).resigned,0)
  assert.deepEqual((await saved()).actions,actions)
  await click('recommend')
  for (const [position,assessment] of [
    [record(actions,'chiqi/1'),low],[record(actions),low],[behind,null],
    [behind,{value:-.99,chosen:0}],[behind,{value:0,chosen:-.99}]
  ]) {
    answer={actions:[PASS],assessment}
    await load(position,watch)
    assert.ok(await at('resign').isHidden())
    await click('ai-step')
    await turn(122)
    assert.equal((await game()).resigned,0)
    assert.equal(requests.at(-1).format,position.format)
  }
  answer={actions:[0],assessment:low}
  await load(behind,watch)
  await click('ai-step')
  await at('ai-retry').waitFor()
  assert.equal((await game()).resigned,0)
  assert.deepEqual((await saved()).actions,actions)
  answer={actions:[PASS],assessment:low}
  for(const options of [watch,{human:'1'}]) {
    const previous = requests.length
    await load(behind,options)
    if (options.mode==='watch') await click('ai-step')
    await modal()
    assert.equal(requests.length,previous+1)
    assert.deepEqual(requests.at(-1),record(actions))
    assert.equal(await text('dialog-title'),'黑方胜')
    assert.match(await text('dialog-body'),/黑方 121 分，白方 0 分/)
    assert.match(await text('dialog-body'),/网络值 -0.974 · 搜索值 -0.991/)
    assert.match(await text('dialog-body'),/胜率/)
    await ok()
    assert.equal((await game()).state.turn,121)
    const concession = await download()
    assert.deepEqual(concession,{...behind,resigned:2,assessment:low})
    await page.reload()
    await at('end-info').waitFor()
    await click('prev')
    assert.doesNotMatch(await text('hint'),/搜索值/)
    await click('next')
    assert.match(await text('hint'),/搜索值 -0.991/)
    await click('live')
    await click('undo')
    await ok()
    assert.equal((await game()).autoResign,false)
    assert.equal((await game()).assessment,null)
    assert.equal((await game()).resigned,0)
    assert.deepEqual((await saved()).actions,actions)
    assert.equal(requests.length,previous+1)
    await click(options.mode==='watch' ? 'ai-step' : 'ai-pause')
    await turn(122)
    assert.equal(requests.length,previous+2)
    assert.equal((await game()).state.terminal,null)
  }
  console.log('通过　模拟估值触发 AI 认输、推荐不认输、响应校验、旧局保护、评估留档、暂停与撤销后继续')

  // The same losing assessment cannot replace the last move at the new limit.
  const last = {format:'chiqi/2',maxTurns:160,autoResign:true,actions:deficit(159)}
  await load(last,watch)
  await click('ai-step')
  await modal()
  assert.equal(requests.at(-1).maxTurns,160)
  assert.equal((await game()).state.terminal,'limit')
  assert.equal((await game()).state.turn,160)
  assert.match(await text('dialog-body'),/达到手数上限，.*160 手/)
  await ok()
  assert.deepEqual(await download(),{...last,actions:[...last.actions,PASS]})
  assert.deepEqual(errors,[])
  console.log('通过　160 手观战末手照常行棋，按上限结算并保存')
} finally {
  await browser.close()
}
