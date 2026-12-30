import assert from 'node:assert/strict'
import { existsSync, readFileSync, mkdirSync } from 'node:fs'
import { resolve, join } from 'node:path'
import { pathToFileURL } from 'node:url'
import { chromium } from 'playwright-core'
import {restoreMatch} from '../engine/index.js'
import {openStore} from '../ai/store.js'

const executablePath=[process.env.CHIQI_BROWSER,
  'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
  'C:/Program Files/Microsoft/Edge/Application/msedge.exe',
  'C:/Program Files/Google/Chrome/Application/chrome.exe','/usr/bin/chromium'
].find(p=>p&&existsSync(p))
const browser=await chromium.launch({executablePath,headless:true})
try {
  const page=await browser.newPage({viewport:{width:1280,height:960},acceptDownloads:true})
  const errors=[]
  page.on('pageerror',e=>errors.push(String(e)))
  await page.route(/^https?:/,r=>{errors.push(r.request().url());return r.abort()})
  page.setDefaultTimeout(3500)
  mkdirSync('test-output',{recursive:true})
  for(const name of process.argv.slice(2)) {
    const store=openStore(name)
    try {
      await page.goto(pathToFileURL(join(store.dir,'report.html')).href)
      const summary=JSON.parse(readFileSync(join(store.dir,'summary.json'),'utf8')).summary
      assert.equal(await page.locator('#ranking tr').count(),summary.ranking.length)
      await page.screenshot({path:'test-output/'+name+'.png'})
      if (summary.games>15) {
        await page.locator('#next').click()
        assert.match(await page.locator('#count').innerText(),/第 2 /)
        await page.locator('#prev').click()
      }
      await page.locator('#why').selectOption('limit')
      assert.ok((await page.locator('#count').innerText()).startsWith(summary.limits+' 局'))
      await page.locator('#why').selectOption('')
      const sample=store.row(217)?.summary?218:1
      await page.locator('#which').fill(String(sample))
      const [download]=await Promise.all([page.waitForEvent('download'),page.locator('#body button').click()])
      const path=await download.path()
      const record=restoreMatch(readFileSync(path,'utf8'))
      assert.deepEqual(record.actions,JSON.parse(store.row(sample-1).actions))
      await page.setViewportSize({width:390,height:844})
      assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true)
      await page.setViewportSize({width:1280,height:960})
      await page.goto(pathToFileURL(resolve('吃棋.html')).href)
      await page.locator('#file').setInputFiles(path)
      await page.locator('#dialog-buttons .primary').click()
      assert.equal(await page.locator('.record-row').count(),record.state.turn)
      console.log('通过筛选、翻页、下载和双人版重新导入',name,sample)
      const puzzle=join(store.dir,'game-218-turn-208.json')
      if (name==='M2-arena-500' && existsSync(puzzle)) {
        await page.locator('#file').setInputFiles(puzzle)
        await page.locator('#dialog-buttons .primary').click()
        const before=Number(await page.locator('#black-count').innerText())
        await page.locator('#coords').click()
        await page.mouse.move(1,1)
        await page.screenshot({path:'test-output/turn-208.png'})
        await page.locator('.hole[data-id="0"]').click()
        assert.equal(Number(await page.locator('#black-count').innerText())-before,95)
        assert.equal(await page.locator('.record-row').count(),209)
        console.log('双人版实走第 209 手，A1 提 95 子')
      }
    } finally { store.close() }
  }
  assert.deepEqual(errors,[])
} finally { await browser.close() }
