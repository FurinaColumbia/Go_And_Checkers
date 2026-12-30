import assert from 'node:assert/strict'
import { existsSync, readFileSync, mkdirSync } from 'node:fs'
import { resolve, join } from 'node:path'
import { pathToFileURL } from 'node:url'
import { chromium } from 'playwright-core'
import {
  pointId, restoreMatch, serializeMatch, advance, newMatch, legalActions, score
} from '../engine/index.js'

const executablePath = [
  process.env.CHIQI_BROWSER,
  'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
  'C:/Program Files/Microsoft/Edge/Application/msedge.exe',
  'C:/Program Files/Google/Chrome/Application/chrome.exe',
  '/usr/bin/chromium', '/usr/bin/google-chrome',
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
].find(p => p && existsSync(p))
if (!executablePath) throw new Error('请设置 CHIQI_BROWSER 为本机 Edge 或 Chrome 的可执行文件路径')
const output = resolve('test-output')
mkdirSync(output, { recursive: true })
const browser = await chromium.launch({
  executablePath, headless: true, args:['--disable-background-networking','--disable-sync','--no-first-run']
})
const page = await browser.newPage({ viewport: { width: 1366, height: 768 },acceptDownloads:true })
const errors = []
const network = []
page.on('pageerror', e => errors.push(e.message))
await page.route(/^https?:/, route => { network.push(route.request().url()); return route.abort() })
page.setDefaultTimeout(4000)
const at = id => page.locator('#'+id)
const click = id => at(id).click()
const text = id => at(id).innerText()
const cell = key => page.locator('.hole[data-id="' + pointId(key) + '"]')
const moves = async (...keys) => { for (const k of keys) await cell(k).click() }
const ok = () => page.locator('#dialog-buttons .primary').click()
const snap = async name => {
  await page.mouse.move(2,2)
  await page.waitForTimeout(375)
  await page.screenshot({path:join(output,name+'.png'),fullPage:true})
}
const start = async (limit=300) => {
  await click('new')
  await at('limit').fill(String(limit))
  await ok()
  assert.equal(await page.locator('.on-board').count(),0)
}
const inFile = async data => at('file').setInputFiles({
  name:'test.json',mimeType:'application/json',buffer:Buffer.from(data)
})
const noOverflow = async () => {
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),true)
}
try {
  await page.goto(pathToFileURL(resolve('吃棋.html')).href)
  assert.equal(await page.locator('.hole').count(),121)
  assert.equal(await text('turn-label'),'黑方行棋')
  await snap('opening')
  await click('coords')
  assert.equal(await cell('I5').evaluate(n=>getComputedStyle(n,'::before').content),'"I5"')
  await snap('coordinates')
  await click('coords')
  await click('sound')
  await click('sound')
  await click('sound')
  await click('rules')
  assert.match(await text('dialog-body'),/提子不另加分/)
  await ok()
  await moves('I5','I6','H8','Q1','I5')
  assert.equal(await page.locator('.on-board').count(),4)
  const rect=await cell('I5').locator('.on-board').boundingBox()
  assert.ok(rect && rect.width>26 && Math.abs(rect.width-rect.height)<1)
  assert.equal(await cell('I7').getAttribute('data-mark'),'jump')
  assert.equal(await cell('I4').getAttribute('data-mark'),'step')
  assert.match(await text('hint'),/5 气/)
  await snap('selection')
  await moves('I7')
  assert.equal(await text('turn-label'),'黑方连跳')
  assert.equal(await cell('I5').getAttribute('data-mark'),null)
  assert.equal(await cell('G9').getAttribute('data-mark'),'jump')
  await page.reload()
  assert.equal(await text('primary'),'结束连跳')
  await moves('I5')
  assert.match(await text('toast'),/不能返回/)
  await click('primary')
  assert.equal(await text('turn-label'),'白方行棋')
  await click('undo')
  await ok()
  assert.equal(await page.locator('.record-row').count(),4)
  await moves('I5','I7','G9')
  assert.equal(await page.locator('.record-row').count(),5)
  assert.match(await text('records'),/连跳/)
  assert.ok(await cell('G9').locator('.on-board.black').isVisible())
  const [download] = await Promise.all([page.waitForEvent('download'),click('export')])
  const saved = readFileSync(await download.path(),'utf8')
  const replay=restoreMatch(saved)
  assert.equal(replay.state.turn,5)
  assert.equal(replay.actions.length,6)
  await click('first')
  assert.equal(await page.locator('.on-board').count(),0)
  await moves('C1')
  assert.equal(await page.locator('.on-board').count(),0)
  await click('next')
  assert.equal(await page.locator('.on-board').count(),1)
  await page.locator('.record-row').last().click()
  assert.equal(await text('primary'),'返回对局')
  assert.ok(await at('next').isDisabled())
  await click('live')
  assert.equal(await page.locator('.on-board').count(),4)
  await moves('I6','I5')
  assert.equal(await page.locator('.record-row').count(),6)
  assert.ok(await cell('I5').locator('.on-board.white').isVisible())
  await inFile('{"format":"chiqi/1","maxTurns":300,"actions":[0,0]}')
  await page.waitForFunction(() => document.querySelector('#toast').innerText.includes('棋谱格式'))
  assert.equal(await page.locator('.record-row').count(),6)
  await inFile(saved)
  await ok()
  assert.equal(await page.locator('.record-row').count(),5)
  await click('primary')
  await click('primary')
  assert.match(await text('dialog-body'),/双方连续停着/)
  await ok()
  assert.equal(await page.locator('[data-owner]').count(),117)
  await click('end-info')
  await ok()
  await click('undo')
  await ok()
  assert.equal(await text('primary'),'停着结算')
  console.log('通过　落子、移动、连跳、停跳、悔棋、自动恢复、回看、导出导入和双停')

  await start()
  await moves('B1','Q1','B2','A1')
  assert.match(await text('toast'),/无气/)
  assert.equal(await page.locator('.on-board').count(),3)
  await start()
  await moves('B1','A1','C2','Q1','C3','P1','E9','O1','F9','O2','F9','D4')
  assert.equal(await text('turn-label'),'黑方连跳')
  await moves('B2')
  assert.equal(await text('turn-label'),'白方行棋')
  assert.equal(await text('black-count'),'1')
  assert.equal(await cell('A1').locator('.on-board').count(),0)
  await click('undo')
  await ok()
  assert.ok(await cell('F9').locator('.on-board').isVisible())
  assert.ok(await cell('A1').locator('.on-board').isVisible())
  assert.equal(await text('black-count'),'0')
  await start(2)
  await moves('I5','I6')
  assert.match(await text('dialog-body'),/达到手数上限/)
  assert.equal(await text('dialog-title'),'双方平局')
  await ok()
  await start()
  await moves('I5','Q1','I5','I6')
  await click('primary')
  await moves('I6','I5')
  assert.match(await text('toast'),/重现历史盘面/)
  assert.equal(await page.locator('.record-row').count(),4)
  console.log('通过　禁止自杀、连跳途中提子停手、撤销提子、手数上限、平局和禁全局重复')

  let m=newMatch()
  let seed=42
  while (!m.state.terminal) {
    seed=(Math.imul(seed,1664525)+1013904223)>>>0
    const ids=legalActions(m.state)
    m=advance(m,ids[Math.floor(seed/4294967296*ids.length)])
  }
  assert.equal(m.state.turn,300)
  await inFile(serializeMatch(m))
  await ok()
  assert.equal(await page.locator('.record-row').count(),300)
  const final=score(m.state.board)
  assert.equal(await page.locator('.on-board').count(),final.stones[1]+final.stones[2])
  assert.equal(await page.locator('[data-owner="0"]').count(),final.neutral)
  await click('end-info')
  assert.match(await text('dialog-body'),/300 手/)
  await snap('result')
  await ok()
  await click('prev')
  assert.equal(await text('turn-label'),'第 299 手')
  await snap('review')
  await click('live')
  await start()
  await moves('I5','I6','H8','Q1','I5','I7')
  for (const [width,height] of [[1440,900],[1024,768],[912,665],[768,1024],[390,844],[320,640]]) {
    await page.setViewportSize({width,height})
    await noOverflow()
    const stone=await cell('I7').locator('.on-board').boundingBox()
    assert.ok(stone.width>16)
    await page.waitForFunction(() => {
      const box=document.getElementById('records').getBoundingClientRect()
      const row=document.querySelector('.record-row.active').getBoundingClientRect()
      return box.bottom+1>=row.bottom && box.top-1<=row.top
    })
    if (width === 390) await snap('mobile')
  }
  await moves('G9')
  assert.equal(await text('turn-label'),'白方行棋')
  assert.deepEqual(errors,[])
  assert.deepEqual(network,[])
  console.log('通过　300 手棋谱核验、6 种窗口宽度、无页面异常、无外部网络请求')
} finally {
  await browser.close()
}
