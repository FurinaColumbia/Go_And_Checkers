// Run against the built single-file board, or pass the path of a temporary build.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { pathToFileURL } from 'node:url'
import {
  advance, groupAt, matchResult, moveId, newMatch, PASS, pointId, resign, restoreMatch, score, serializeMatch
} from '../engine/index.js'
import { launchBrowser, controls } from './m6-ui-driver.js'

const html = resolve(process.argv[2] || '吃棋.html')
const browser = await launchBrowser()
const page = await browser.newPage({viewport:{width:1366,height:768},reducedMotion:'reduce'})
page.setDefaultTimeout(5000)
const problems = []
page.on('pageerror', e => problems.push(e.message))
const {at,el,click,cell,saved,load} = controls(page)
const panel = () => at('analysis-detail').innerText()
const count = query => el(query).count()
const points = query => el(query).evaluateAll(nodes => nodes.map(n => +n.dataset.id))
const enter = m => load(JSON.parse(serializeMatch(m)))
const current = async () => restoreMatch(JSON.stringify(await saved())).state
const air = () => click('analysis-liberties')
const area = () => click('analysis-score')

async function checkArea(result) {
  const rows = await el('.area-summary tbody tr').evaluateAll(rows =>
    rows.map(row => [...row.querySelectorAll('td')].map(d => Number(d.textContent))))
  assert.deepEqual(rows,[1,2].map(c => [result.stones[c],result.territory[c],result.total[c]]))
  assert.ok((await panel()).includes('中立 ' + result.neutral))
  assert.ok((await panel()).includes(result.winner ? (result.winner===1?'黑':'白')+'方领先 '+result.margin+' 分' : '平分'))
}
async function checkGroup(s, name) {
  const g = groupAt(s.board,pointId(name))
  const ordered = ids => ids.slice().sort((a,b) => a-b)
  assert.deepEqual(await points('.hole[data-liberty]'), ordered(g.liberties))
  assert.deepEqual(await points('.hole[data-group]'), ordered(g.members))
  assert.equal(await cell(name).locator('.on-board').getAttribute('data-air'),String(g.liberties.length))
}
async function checkLayout() {
  for (const [width,height] of [[1440,900],[1024,768],[890,620],[768,1024],[390,844],[320,640]]) {
    await page.setViewportSize({width,height})
    const issues = await page.evaluate(() => {
      const found = []
      if (document.documentElement.scrollWidth > innerWidth) found.push('scroll')
      const cells = [...document.querySelectorAll('.hole')].map(n=>n.getBoundingClientRect())
      for (const n of document.querySelectorAll('#analysis-tools,#analysis-detail>*')) {
        const box = n.getBoundingClientRect()
        if (box.left < 0 || box.right > innerWidth + 1 || n.scrollWidth > n.clientWidth + 1) found.push(n.className || n.id)
        if (cells.some(r => r.right>box.left && r.left<box.right && r.top<box.bottom && r.bottom>box.top)) found.push('棋位重叠 '+n.className)
      }
      return found
    })
    assert.deepEqual(issues,[],width+'×'+height+' '+issues)
  }
  await page.setViewportSize({width:1366,height:768})
}
try {
  await page.goto(pathToFileURL(html).href)
  assert.ok(await at('analysis-detail').isHidden())
  assert.equal(await count('[data-owner],[data-air],[data-atari]'),0)
  await air()
  await area()
  await checkArea(score(newMatch().state.board))
  await cell('I5').click()
  assert.equal((await current()).maxTurns,160)
  assert.equal(await cell('I5').locator('.on-board').getAttribute('data-air'),'6')
  assert.match(await panel(),/仅一方有子/)
  assert.equal(await count('[data-owner="1"]'),120)
  await checkLayout()
  for (const name of ['I6','H8','Q1','I5']) await cell(name).click()
  await checkGroup(await current(),'I5')
  assert.equal(await cell('I4').getAttribute('data-mark'),'step')
  assert.equal(await cell('I7').getAttribute('data-mark'),'jump')
  await click('coords')
  assert.equal(await cell('I5').evaluate(n=>getComputedStyle(n,'::before').content),'"I5"')
  assert.equal(await cell('I5').locator('.on-board').evaluate(n=>getComputedStyle(n,'::after').content),'"5"')
  await cell('I7').click()
  const chain = await current()
  assert.ok(chain.chain)
  await checkGroup(chain,'I7')
  await checkArea(score(chain.board))
  assert.match(await panel(),/连跳中试算/)
  await area()
  await air()
  assert.equal(await count('[data-owner],[data-air],[data-liberty],[data-group]'),0)
  assert.equal(await cell('G9').getAttribute('data-mark'),'jump')
  await cell('G9').click()
  assert.equal((await current()).turn,5)
  await click('coords')
  await air()
  await area()

  // White's sole stone A1 is trapped at the tip. In this position B2 is
  // its only liberty, C1 blocks the jump and C2/C3 close all other escapes.
  const trap = (rules,maxTurns) => ['B1','A1','C1',null,'C2',null,'C3'].reduce(
    (m,p) => advance(m,p ? pointId(p) : PASS),newMatch({rules,maxTurns}))
  const captured = trap('rescue',7), result = matchResult(captured)
  assert.deepEqual(result.detail.remove,[pointId('A1')])
  await enter(captured)
  await checkArea(result)
  assert.deepEqual(await points('[data-dead]'),[pointId('A1')])
  assert.equal(await count('[data-owner="1"]'),result.territory[1])
  assert.equal(await count('.on-board[data-air]'),2)
  assert.match(await cell('A1').getAttribute('aria-label'),/打吃.*结算死子.*黑方空地/)
  assert.match(await panel(),/原盘黑 119、白 1/)
  await cell('B1').click()
  await checkGroup(captured.state,'B1')
  await checkLayout()
  await click('prev')
  await checkArea(score(captured.frames[6].board))
  assert.equal(await count('[data-dead]'),0)
  assert.doesNotMatch(await panel(),/终局|红叉|移除/)
  await cell('A1').click()
  await checkGroup(captured.frames[6],'A1')
  await click('live')
  assert.equal(await count('[data-dead]'),1)
  assert.deepEqual((await saved()).actions,captured.actions)

  const classic = trap('classic',7)
  await enter(classic)
  await checkArea(score(classic.state.board))
  assert.equal(await count('[data-dead]'),0)
  assert.equal(await count('[data-atari]'),1)
  assert.match(await panel(),/经典规则/)
  const savedGroup = advance(advance(newMatch({rules:'rescue',maxTurns:2}),pointId('A1')),pointId('B1'))
  assert.equal(matchResult(savedGroup).detail.groups[0].status,'saved')
  await enter(savedGroup)
  assert.equal(await count('[data-dead]'),0)
  const surrendered = resign(trap('rescue',9))
  await enter(surrendered)
  await checkArea(score(surrendered.state.board))
  assert.equal(await count('[data-dead]'),0)
  assert.match(await panel(),/认输.*仅供参考/)
  await click('prev')
  assert.doesNotMatch(await panel(),/认输|终局/)
  await click('live')
  await area()
  assert.equal(await count('[data-owner]'),0)
  // A deterministic concession with a recorded evaluation. Neither number
  // belongs in the analysis panel when stepping back from the declaration.
  let losing = newMatch({rules:'rescue',autoResign:true,maxTurns:200})
  for (let i = 0; i < 60; i++) losing = advance(advance(losing,i),PASS)
  await enter(resign(advance(losing,60),{value:-.98,chosen:-.95}))
  assert.equal((await current()).maxTurns,200)
  await area()
  assert.match(await panel(),/网络值 -0\.980 · 搜索值 -0\.950/)
  await click('prev')
  assert.doesNotMatch(await panel(),/认输|网络值|搜索值/)

  // An intercepted local recommendation verifies both tools without a running AI.
  const levels = {fast:8,standard:32,deep:64,extreme:128}
  const models = ['Luna','Terra','Sol','Astra'].map((tier,i) =>
    ({tier,step:0,parameters:100,experimental:false,sha256:String(i+1).repeat(64)}))
  const host = 'http://127.0.0.1:8731'
  const expected = [['I5','I7'],['I7','G9']].map(([a,b])=>moveId(pointId(a),pointId(b)))
  await page.route('**/*',route=>{
    const req = route.request(), url = new URL(req.url())
    if (url.origin !== host) return route.abort()
    if (url.pathname === '/') return route.fulfill({body:readFileSync(html),contentType:'text/html; charset=utf-8'})
    if (url.pathname === '/api/models') return route.fulfill({json:{levels,models,device:'cpu'}})
    if (url.pathname === '/api/move') {
      const {level,tier} = req.postDataJSON()
      return route.fulfill({json:{...models.find(m=>m.tier===tier),actions:expected,simulations:levels[level]}})
    }
    return route.fulfill({status:204})
  })
  await page.goto(host+'/')
  await at('recommend').waitFor()
  const first = ['I5','I6','H8','Q1'].map(pointId)
  await load({format:'chiqi/1',maxTurns:300,actions:first},{mode:'play'})
  await click('recommend')
  await el('#suggestion circle').first().waitFor()
  const trace = await at('suggestion').innerHTML()
  await air()
  await area()
  assert.equal(await at('suggestion').innerHTML(),trace)
  assert.deepEqual((await saved()).actions,first)
  assert.deepEqual(problems,[])
  console.log('通过　看气、打吃、点目、选组实气、连跳、回看、经典与判死计分、认输、推荐和六种窗口')
} finally {
  await browser.close()
}
