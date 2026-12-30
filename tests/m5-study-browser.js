import assert from 'node:assert/strict'
import {mkdirSync,readFileSync,existsSync} from 'node:fs'
import {join,resolve,dirname} from 'node:path'
import {pathToFileURL} from 'node:url'
import {chromium} from 'playwright-core'
import {restoreMatch} from '../engine/index.js'

const file=resolve(process.argv[2]||'training-runs/M5-02/report.html')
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
  for(const [set,den] of [['standard','283'],['extra','137'],['all','420']]){
    await el('[data-pool="'+set+'"]').click()
    assert.ok((await el('#cards').innerText()).includes(den))
    assert.equal(await el('[data-pool][aria-pressed=true]').count(),1)
  }
  assert.equal(await el('#diagram svg').count(),1)
  await el('#mode').selectOption('ablate')
  assert.equal(await el('#case').inputValue(),'609')
  assert.match(await el('#analysis').textContent(),/-75/)
  assert.equal((await record('#prefix')).turn,297)
  await el('#mode').selectOption('final')
  for(const [kind,num] of Object.entries({white298:1,critical:48,threat:195,exact:420,restart:36})){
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
    if(kind==='restart'){
      const a=await record('[data-choice="0"]')
      const b=await record('[data-choice="2"]')
      assert.ok(a.terminal && b.terminal)
      assert.deepEqual(a.history.slice(0,121),b.history.slice(0,121))
    }else{
      const t=await record('#prefix')
      for(const id of [0,2]){
        await el('[data-choice="'+id+'"]').click()
        const moved=await record('#line')
        assert.equal(moved.turn,t.turn+1)
        assert.equal(moved.chain,null)
        if(kind==='threat' && await el('#threat').isVisible()){
          const branch=await record('#threat')
          assert.equal(branch.turn,t.turn+2)
          assert.deepEqual(branch.history.slice(0,-1),moved.history)
        }
      }
    }
  }
  for(const href of await el('a').evaluateAll(nodes=>nodes.map(n=>n.getAttribute('href')))){
    assert.ok(existsSync(join(dirname(file),href)),href)
  }
  await el('#kind').selectOption('swing')
  mkdirSync('test-output',{recursive:true})
  await page.screenshot({path:'test-output/m5-study.png',fullPage:true})
  for(const width of [390,340,820]){
    await page.setViewportSize({width,height:850})
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth),width)
    await el('#kind').selectOption('white298')
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth),width)
  }
  assert.deepEqual(errors,[])
  console.log('M5-02 desktop, phone, local links, all sets, contrast modes and replay exports OK')
}finally{
  await browser.close()
}
