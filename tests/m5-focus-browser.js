import assert from 'node:assert/strict'
import {mkdirSync,readFileSync,existsSync} from 'node:fs'
import {join,resolve,dirname} from 'node:path'
import {pathToFileURL} from 'node:url'
import {chromium} from 'playwright-core'
import {restoreMatch} from '../engine/index.js'

const file=resolve(process.argv[2]||'training-runs/M5-03/report.html')
const url=pathToFileURL(file).href
const browser=await chromium.launch({headless:true,...(process.env.CHIQI_BROWSER?
  {executablePath:process.env.CHIQI_BROWSER}:{channel:'msedge'})})
try{
  const page=await browser.newPage({viewport:{width:1220,height:880},acceptDownloads:true})
  const errors=[]
  page.on('pageerror',e=>errors.push(e.message))
  await page.route(/^https?:/,route=>{errors.push(route.request().url());return route.abort()})
  page.setDefaultTimeout(6000)
  const el=q=>page.locator(q)
  const record=async q=>{
    const [file]=await Promise.all([page.waitForEvent('download'),el(q).click()])
    return restoreMatch(readFileSync(await file.path(),'utf8')).state
  }
  await page.goto(url)
  assert.deepEqual(errors,[])
  assert.equal(await el('.tile').count(),3)
  assert.equal(await el('#bands .match').count(),2)
  assert.equal(await el('#trajectory tbody tr').count(),6)
  for(const [topic,n] of Object.entries({emergency:45,white:40,restart:36})){
    await el('[data-topic="'+topic+'"]').click()
    assert.equal(await el('#cells button').count(),n)
    assert.equal(await el('[data-topic][aria-pressed=true]').count(),1)
    const id=await el('#cells button').first().getAttribute('data-id')
    await el('#cells button').first().click()
    assert.equal(await el('#kind').inputValue(),topic)
    assert.equal(await el('#case').inputValue(),id)
  }
  assert.equal(await el('#diagram svg').count(),1)
  let witness=false
  for(const [kind,num] of Object.entries({white298:1,critical:48,threat:195,exact:420,restart:36,white:40,emergency:45})){
    await el('#kind').selectOption(kind)
    assert.equal(await el('#case option').count(),num)
    if(num>1){
      const first=await el('#case').inputValue()
      await el('#next').click()
      assert.notEqual(await el('#case').inputValue(),first)
      await el('#prev').click()
      assert.equal(await el('#case').inputValue(),first)
    }
    if(kind==='white298')assert.match(await el('#analysis').textContent(),/F1 走至 G1/)
    const t=await record('#prefix')
    if(kind==='restart' || kind==='white'){
      assert.equal(t.turn,kind==='restart'?120:121)
      const a=await record('[data-choice="0"]')
      const b=await record('[data-choice="2"]')
      assert.ok(a.terminal && b.terminal)
      for(const g of [a,b])assert.deepEqual(g.history.slice(0,t.history.length),t.history)
    }else{
      for(const id of [0,1,3]){
        await el('[data-choice="'+id+'"]').click()
        const moved=await record('#line')
        assert.equal(moved.turn,t.turn+1)
        assert.equal(moved.chain,null)
        if((kind==='threat'||kind==='emergency') && await el('#threat').isVisible()){
          const branch=await record('#threat')
          assert.equal(branch.turn,t.turn+2)
          assert.deepEqual(branch.history.slice(0,-1),moved.history)
          witness=true
        }
      }
    }
  }
  assert.ok(witness)
  await el('[data-topic="white"]').click()
  await el('#cells button').nth(1).click()
  assert.match(await el('#analysis').textContent(),/第 124 手/)
  assert.match(await el('#analysis').textContent(),/第 151 手/)
  await el('#mark').click()
  assert.equal(await el('#mark').getAttribute('aria-pressed'),'true')
  assert.equal((await record('#markfile')).turn,151)
  await el('#mark').click()
  assert.equal(await el('#cost tbody tr').count(),5)
  assert.equal(await el('#depth tbody tr').count(),7)
  await el('#costcase').click()
  assert.equal(await el('#case').inputValue(),'937')
  assert.match(await el('#analysis').textContent(),/64 次/)
  assert.match(await el('#analysis').textContent(),/E1 走至 E2/)
  await el('[data-choice="4"]').click()
  assert.equal((await record('#line')).turn,299)
  await el('details summary').click()
  assert.equal(await el('#deepall tbody tr').count(),7)
  assert.ok(!/undefined|NaN/.test(await el('body').innerText()))
  for(const href of await el('a').evaluateAll(nodes=>nodes.map(n=>n.getAttribute('href')))){
    assert.ok(existsSync(join(dirname(file),href)),href)
  }
  await el('[data-topic="emergency"]').click()
  await el('#jump').click()
  mkdirSync('test-output',{recursive:true})
  await page.screenshot({path:'test-output/m5-focus.png',fullPage:true})
  for(const width of [390,340,820]){
    await page.setViewportSize({width,height:850})
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth),width)
    await el('#kind').selectOption('white298')
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth),width)
  }
  assert.deepEqual(errors,[])
  console.log('M5-03 desktop, phone, local links, topic selection, shared positions and replay exports OK')
}finally{
  await browser.close()
}
