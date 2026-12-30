// Open a generated V2 report completely offline, then send both downloads
// back through the real game loader, including adjudication on the last hand.
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {dirname,join,resolve} from 'node:path'
import {pathToFileURL} from 'node:url'
import {chromium} from 'playwright-core'
import {matchResult,restoreMatch} from '../engine/index.js'

const file=resolve(process.argv[2])
const read=name=>JSON.parse(readFileSync(join(dirname(file),name),'utf8'))
const info=read('summary.json'),{games}=read('games.json')
assert.equal(info.rules,'rescue')
const browser=await chromium.launch({headless:true,args:['--disable-gpu'],...(process.env.CHIQI_BROWSER
  ? {executablePath:process.env.CHIQI_BROWSER} : {channel:'msedge'})})
try{
  const page=await browser.newPage({viewport:{width:1220,height:880},acceptDownloads:true})
  page.setDefaultTimeout(8000)
  const errors=[],el=q=>page.locator(q)
  page.on('pageerror',e=>errors.push(e.message))
  await page.route(/^https?:/,route=>{errors.push(route.request().url());return route.abort()})
  await page.goto(pathToFileURL(file).href)
  assert.deepEqual(errors,[])
  assert.match(await el('#sub').textContent(),new RegExp('判死计分，上限 '+info.turns+' 手，关闭认输'))
  assert.match(await el('#version').textContent(),/4,096 次转移/)
  if(await el('#heading').textContent()==='训练前后对照'){
    assert.equal(info.mode,'challenge')
    assert.match(await el('#rule').textContent(),/不参与晋级/)
    assert.doesNotMatch(await page.locator('body').innerText(),/已晋级|在任|未通过/)
  }else if(info.mode==='challenge')assert.match(await el('#rule').textContent(),/判死计分晋级要求采用 160 手/)
  assert.equal(await el('.pairs button').count(),games.length)
  assert.equal(await el('#replay').isVisible(),!!games.length)
  const download=async button=>{
    const [event]=await Promise.all([page.waitForEvent('download'),el(button).click()])
    const text=readFileSync(await event.path(),'utf8')
    assert.equal(JSON.parse(text).format,'chiqi/2')
    const match=restoreMatch(text)
    assert.equal(match.rules,'rescue')
    assert.equal(match.autoResign,false)
    return match
  }
  if(games.length){
    const g=games.find(x=>x.settlement.removed.length)??games[0]
    await el('.pairs button').filter({hasText:new RegExp('^'+(g.id+1)+'$')}).click()
    assert.equal(await el('#range').inputValue(),'4')
    assert.equal(await el('#review').isVisible(),false)
    assert.deepEqual((await download('#prefix')).actions,g.actions.slice(0,4))
    await el('#swap').click()
    assert.equal(await el('#game').inputValue(),String(g.id^1))
    await el('#swap').click()
    const match=await download('#export')
    assert.deepEqual(match.actions,g.actions)
    const result=matchResult(match)
    assert.equal(result.winner,g.summary.winner)
    assert.deepEqual(result.detail.remove,g.settlement.removed)
    await el('#end').click()
    assert.equal(await el('#review').isVisible(),true)
    assert.ok((await el('#review').textContent()).includes(g.settlement.before.join(' ∶ ')))
    assert.equal(await el('#board .removed').count(),g.settlement.removed.length)
    assert.deepEqual(await el('#points b').allTextContents(),[String(g.summary.blackScore),String(g.summary.whiteScore)])
    await el('#prev').click()
    assert.equal(await el('#review').isVisible(),false)
    assert.equal(await el('#board .removed').count(),0)
  }
  for(const width of [320,390,840,1220]){
    await page.setViewportSize({width,height:760})
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth),width)
  }
  assert.deepEqual(errors,[])
  console.log('V2 offline review OK · '+info.name+' · '+games.length+' games')
}finally{
  await browser.close()
}
