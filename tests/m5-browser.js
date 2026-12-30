import assert from 'node:assert/strict'
import {mkdirSync,readFileSync} from 'node:fs'
import {resolve} from 'node:path'
import {pathToFileURL} from 'node:url'
import {chromium} from 'playwright-core'
import {restoreMatch} from '../engine/index.js'

const label=process.argv[2] || 'M5-01'
const url=pathToFileURL(resolve('training-runs',label,'report.html')).href
const browser=await chromium.launch({headless:true,...(process.env.CHIQI_BROWSER ?
  {executablePath:process.env.CHIQI_BROWSER}:{channel:'msedge'})})
try {
  const page=await browser.newPage({viewport:{width:1280,height:920},acceptDownloads:true})
  const errors=[]
  page.on('pageerror',e=>errors.push(e.message))
  await page.route(/^https?:/,route=>{errors.push(route.request().url());return route.abort()})
  page.setDefaultTimeout(4000)
  const get=s=>page.locator(s)
  const record=async s=>{
    const [file]=await Promise.all([page.waitForEvent('download'),get(s).click()])
    return restoreMatch(readFileSync(await file.path(),'utf8')).state
  }
  await page.goto(url)
  assert.deepEqual(errors,[])
  assert.equal(await get('.tile').count(),3)
  assert.equal(await get('#diagram svg').count(),1)
  assert.equal(await get('#sets span').count(),40)
  assert.match(await get('#analysis').textContent(),/F1 走至 G1/)
  assert.equal((await record('#prefix')).turn,297)
  assert.equal((await record('#line')).turn,298)
  for(const name of ['initial','warm','time','final']){
    await get('[data-stage="'+name+'"]').click()
    assert.equal(await get('[aria-pressed=true][data-stage]').getAttribute('data-stage'),name)
    assert.ok((await get('#sub').innerText()).includes(({initial:'第 0 步',warm:'教师目标',time:'为限',final:'独立生成'})[name]))
    assert.deepEqual(errors,[])
    for(const [kind,n] of Object.entries({critical:30,exact:283,threat:75,risk:29,restart:36})){
      await get('#kind').selectOption(kind)
      assert.equal(await get('#case option').count(),n)
      const first=await get('#case').inputValue()
      await get('#next').click()
      assert.notEqual(await get('#case').inputValue(),first)
      await get('#prev').click()
      assert.equal(await get('#case').inputValue(),first)
      if (name==='final') {
        if (kind==='restart'){
          const a=await record('[data-choice="0"]'), b=await record('[data-choice="1"]')
          assert.ok(a.terminal && b.terminal)
          assert.deepEqual(a.history.slice(0,121),b.history.slice(0,121))
        } else {
          const t=await record('#prefix')
          await get('[data-choice="0"]').click()
          assert.equal((await record('#line')).turn,t.turn+1)
        }
      }
    }
  }
  await get('#kind').selectOption('white298')
  mkdirSync('test-output',{recursive:true})
  await page.screenshot({path:'test-output/m5.png',fullPage:true})
  for (const width of [390,340,820]){
    await page.setViewportSize({width,height:850})
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth),width)
  }
  assert.deepEqual(errors,[])
  console.log('M5 desktop/mobile, all four stages, offline boards and chiqi/1 download replays OK')
} finally {
  await browser.close()
}
