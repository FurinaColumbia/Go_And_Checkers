// Verify the already generated offline artifact. No league, service or GPU.
import assert from 'node:assert/strict'
import {execFileSync} from 'node:child_process'
import {readFileSync} from 'node:fs'
import {fileURLToPath} from 'node:url'
import {restoreMatch,matchResult} from '../engine/index.js'
import {launchBrowser} from './m6-ui-driver.js'

const here=new URL('../ai/m6/',import.meta.url)
execFileSync(process.execPath,[fileURLToPath(new URL('live_compare.js',here)),'--check'])
const {games}=JSON.parse(readFileSync(new URL('live-games.json',here)))
const expected=games.map(g=>{
  const m=restoreMatch(JSON.stringify(g.record)), r=matchResult(m)
  return {
    turn:'第 '+m.state.turn+' 手',board:m.state.board.join(''),removed:r.detail?.remove.length??0,
    score:'黑 '+r.total[1]+' ∶ '+r.total[2]+' 白',
    winner:'最终'+['平局','黑胜','白胜'][r.winner]+(m.resigned?' · 认输':r.margin?' '+r.margin+' 分':'')
  }
})
const browser=await launchBrowser()
try {
  const page=await browser.newPage({offline:true,acceptDownloads:true,viewport:{width:1366,height:768}})
  page.setDefaultTimeout(6000)
  const errors=[]
  page.on('pageerror',e=>errors.push(e.message))
  page.on('console',m=>{if(m.type()==='error')errors.push(m.text())})
  page.on('request',r=>{if(/^https?:/.test(r.url()))errors.push(r.url())})
  const at=id=>page.locator('#'+id)
  const click=id=>at(id).click()
  const text=id=>at(id).innerText()
  const turn=()=>at('ply').inputValue()
  const pair=()=>at('pair').inputValue()
  const count=()=>at('pair').locator('option').count()
  const board=k=>at('board'+k).locator('.point').evaluateAll(nodes=>nodes.map(n=>n.dataset.side).join(''))
  await page.goto(new URL('局长对照.html',here).href)
  assert.deepEqual(errors,[])
  assert.equal(await count(),48)
  assert.equal(await turn(),'160')
  assert.match(await text('different'),/23\s*\/\s*48/)
  assert.match(await text('early'),/48\s*\/\s*48/)
  assert.match(await text('recount'),/2 局结果会改变/)
  assert.match(await text('outcomes'),/16\.81.*14\.33/s)
  assert.match(await text('outcomes'),/48 \/ 0 \/ 0.*48 \/ 0 \/ 0/s)
  assert.match(await text('motion'),/511 \/ 960.*765 \/ 960.*144 \/ 960.*300 \/ 960/s)
  assert.match(await text('motion'),/474 \/ 511.*747 \/ 765/s)
  assert.ok(await at('filter').locator('[value="resign"]').isDisabled())
  await click('first')
  assert.equal(await turn(),'20')
  assert.notEqual(await board(160),await board(200))
  await click('diff')
  assert.equal(await at('diff').getAttribute('aria-pressed'),'true')
  assert.equal(await at('board160').locator('.different').count(),2)
  assert.equal(await at('board200').locator('.different').first().evaluate(n=>getComputedStyle(n).opacity),'1')
  await click('prev')
  assert.equal(await board(160),await board(200))
  await click('next')
  assert.equal(await turn(),'20')
  await click('cut')
  const held=await board(160)
  await click('end')
  assert.equal(await turn(),'200')
  assert.equal(await board(160),held)
  assert.match(await text('held'),/停在第 160 手/)
  await click('opening')
  assert.equal(await board(160),'0'.repeat(121))
  assert.ok(await at('prev').isDisabled())
  await click('trend')
  assert.ok(Math.abs(Number(await turn())-102)<=1)
  await at('ply').fill('199')
  await click('play')
  await page.waitForFunction(()=>document.getElementById('ply').value==='200')
  assert.equal(await text('play'),'播放')

  // Exercise every option against the source engine, not just the two
  // default boards. Re-rendering is synchronous in this self-contained page.
  const displayed=await page.evaluate(()=>{
    const rows=[], select=document.getElementById('pair')
    for(const value of Array.from(select.options,o=>o.value)) {
      select.value=value
      select.dispatchEvent(new Event('change'))
      for(const limit of [160,200]) {
        const n=document.getElementById('game'+limit)
        rows.push({
          turn:n.querySelector('.clock b').textContent.replace('停在 ','第 '),
          board:Array.from(n.querySelectorAll('.point'),el=>el.dataset.side).join(''),
          removed:n.querySelectorAll('.cross').length,
          score:n.querySelector('.score b').textContent,winner:n.querySelector('.outcome').textContent
        })
      }
    }
    return rows
  })
  assert.deepEqual(displayed,expected)
  await click('nextPair')
  assert.equal(await pair(),'1')
  await click('priorPair')
  assert.equal(await pair(),'48')
  await click('showChanged')
  assert.equal(await count(),23)
  await click('swap')
  assert.equal(await pair(),'2')
  assert.equal(await count(),48)
  await click('showCut')
  assert.equal(await count(),2)
  assert.equal(await pair(),'10')
  assert.match(await text('pairNote'),/71 ∶ 50/)
  await click('nextPair')
  assert.equal(await pair(),'11')
  assert.match(await text('pairNote'),/59 ∶ 60/)
  await at('filter').selectOption('back')
  assert.match(await text('boards'),/折返/)
  await at('filter').selectOption('dead')
  assert.equal(await count(),27)
  await at('filter').selectOption('verdict')
  assert.equal(await count(),2)
  assert.equal(await pair(),'12')
  assert.match(await text('boards'),/改为/)
  await click('nextPair')
  assert.equal(await pair(),'32')
  assert.equal(await page.locator('.cross').count(),4)
  await at('ply').fill('4')
  assert.equal(await page.locator('.cross').count(),0)
  assert.equal(await board(160),await board(200))
  for(const limit of [160,200]) {
    const [file]=await Promise.all([page.waitForEvent('download'),click('export'+limit)])
    const raw=readFileSync(await file.path(),'utf8')
    const g=games.find(v=>v.number===32 && v.record.maxTurns===limit)
    assert.deepEqual(JSON.parse(raw),g.record)
    const replay=restoreMatch(raw)
    assert.ok(replay.state.terminal && replay.autoResign)
    assert.equal(matchResult(replay).winner,g.summary.winner)
  }
  await click('end')
  await page.locator('summary').click()
  for(const width of [1440,981,850,781,768,390,320]) {
    await page.setViewportSize({width,height:860})
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth),width)
    const left=await at('board160').boundingBox(), right=await at('board200').boundingBox()
    assert.ok(left.x+left.width<=right.x && Math.abs(left.y-right.y)<2)
    if(width<=390) {
      await click('zoom')
      const expanded=await at('board160').boundingBox()
      assert.ok(expanded.width>1.8*left.width)
      assert.ok(expanded.y+expanded.height<=(await at('board200').boundingBox()).y)
      await click('zoom')
    }
  }
  assert.doesNotMatch(await page.locator('body').innerText(),/NaN|undefined|Infinity/)
  assert.deepEqual(errors,[])
  console.log('离线手数对照通过，核对 96 局盘面、计分和判死，配对筛选、同步滑条、差异、折线、双谱导出和 7 种窗口。')
} finally {
  await browser.close()
}
