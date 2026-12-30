import { strict as assert } from 'node:assert'
import { existsSync, mkdirSync, readFileSync } from 'node:fs'
import { resolve,join } from 'node:path'
import { pathToFileURL } from 'node:url'
import { chromium } from 'playwright-core'
import { restoreMatch } from '../engine/index.js'

const dir=resolve(process.env.CHIQI_TRAINING||'training-runs',process.argv[2]||'Luna-M3-01')
const info=JSON.parse(readFileSync(join(dir,'summary.json')))
const executablePath=[process.env.CHIQI_BROWSER,
  'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
  'C:/Program Files/Microsoft/Edge/Application/msedge.exe',
  'C:/Program Files/Google/Chrome/Application/chrome.exe','/usr/bin/chromium'
].find(p=>p&&existsSync(p))
const browser=await chromium.launch({headless:true,executablePath})
try {
  const page=await browser.newPage({viewport:{width:1280,height:970}})
  const errors=[]
  page.on('pageerror',e=>errors.push(String(e)))
  await page.route(/^https?:/,r=>{errors.push(r.request().url());return r.abort()})
  page.setDefaultTimeout(5000)
  await page.goto(pathToFileURL(join(dir,'report.html')).href)
  assert.deepEqual(errors,[])
  assert.equal(await page.locator('#waves tr').count(),info.metrics.length)
  assert.equal(await page.locator('#loss circle').count(),info.metrics.length)
  if (info.status.config.m4) {
    assert.equal(await page.locator('#m4').isVisible(),true)
    assert.equal(await page.locator('#replies tr').count(),info.metrics.filter(m=>m.winReplies!=null).length)
    assert.equal(await page.locator('#duels tr').count(),info.duels.length)
    assert.equal(await page.locator('#exam tr').count(),info.exam?.length??0)
    assert.equal(await page.locator('#source option').count(),1+info.arenas.length+info.duels.length+(info.restarts?.length??0))
    assert.ok((await page.locator('#extra').innerText()).includes(info.champion.toLocaleString('zh-CN')))
    if (info.status.config.practice) {
      const mixed=info.metrics.filter(d=>d.matches&&d.step>info.status.config.practice.step)
      assert.equal(await page.locator('#practice').isVisible(),true)
      assert.equal(await page.locator('#partners tr').count(),mixed.length)
      if (info.status.config.starts) {
        assert.equal(await page.locator('#starts').isVisible(),true)
        assert.equal(await page.locator('#depth tr').count(),mixed.length)
        const matches=info.duels.filter(a=>a.incumbent===info.status.config.closing.anchor&&a.step===info.status.latest?.step&&!a.defense)
        const pairs=matches.filter(a=>!a.fresh&&matches.some(b=>b.fresh&&b.simulations===a.simulations&&b.pairs===a.pairs))
        assert.equal(await page.locator('#h2h tr').count(),pairs.length)
        if (pairs.length) assert.ok((await page.locator('#candidate-note').innerText()).includes(info.status.latest.step.toLocaleString('zh-CN')))
        assert.doesNotMatch(await page.locator('#starts').innerText(),/undefined|NaN/)
        const sum=mixed.reduce((n,r)=>n+r.depth.roots,0)
        assert.ok((await page.locator('#depth-summary').innerText()).includes(sum.toLocaleString('zh-CN'))||!sum)
        assert.equal(sum+(info.status.pending?info.status.wave.depth.roots:0),info.status.decisions-info.status.config.practice.startDecisions)
      }
      if (info.status.config.recovery) {
        assert.equal(await page.locator('#recovery').isVisible(),true)
        assert.equal(await page.locator('#restarts tr').count(),info.restarts.length)
        assert.equal(await page.locator('#exercises tr').count(),mixed.length+(info.baseline?.length??0))
        assert.doesNotMatch(await page.locator('#recovery').innerText(),/undefined|NaN/)
        for (const [i,item] of (info.comparisons??[]).entries()) {
          await page.locator('#compare').selectOption(String(i))
          const earlier=info.restarts[item.before],later=info.restarts[item.after]
          assert.equal(later.wins-earlier.wins,item.gained.length-item.lost.length)
          assert.equal(later.simulations,earlier.simulations)
          assert.equal(await page.locator('#flips button').count(),2*(item.gained.length+item.lost.length))
          if (item.gained.length+item.lost.length) {
            const files=[]
            for (const button of await page.locator('#flips tr').first().locator('button').all()) {
              const [event]=await Promise.all([page.waitForEvent('download'),button.click()])
              const raw=readFileSync(await event.path(),'utf8')
              const {state}=restoreMatch(raw)
              assert.ok(state.terminal)
              files.push(JSON.parse(raw).actions)
            }
            assert.equal(files.length,2)
            assert.deepEqual(files[0].slice(0,120),files[1].slice(0,120))
            assert.notDeepEqual(files[0],files[1])
          }
        }
        for (const a of info.restarts) {
          assert.equal(a.games,info.restarts[0].games)
          assert.equal(a.initial,info.restarts[0].initial)
          assert.ok(a.wins<=a.games && a.whiteWins<=a.white && a.initial<=-5 && a.initial>=-30)
        }
      }
      assert.equal(await page.locator('#drills tr').count(),mixed.length+(info.baseline?.length??0))
      assert.ok((await page.locator('#practice-delta').innerText()).includes("混合") ||
                (await page.locator('#stage').innerText()).includes("混合"))
      if (info.status.config.closing) {
        assert.equal(await page.locator('#closing').isVisible(),true)
        assert.equal(await page.locator('#finishes tr').count(),info.duels.filter(a=>!a.defense).length)
        assert.equal(await page.locator('#closing-probes tr').count(),mixed.length+(info.baseline?.length??0))
        assert.doesNotMatch(await page.locator('#closing').innerText(),/undefined|NaN/)
        const phases=info.duels.filter(a=>!a.defense && a.phases?.length)
        if (phases.length) {
          assert.equal(await page.locator('#phase-match option').count(),phases.length)
          assert.equal(await page.locator('#phase-rows tr').count(),2)
          await page.locator('#phase-match').selectOption('0')
          assert.doesNotMatch(await page.locator('#phase-box').innerText(),/undefined|NaN/)
          for (const a of phases) {
            const {black,white}=a.phases.at(-1)
            assert.equal((black.margin+white.margin)/(a.pairs*2),a.meanMargin)
            assert.equal(black.ahead,a.blackWins)
            assert.equal(white.ahead,a.whiteWins)
            assert.ok(a.forcedEndings<=a.ended)
          }
        }
        for (const a of info.duels.filter(a=>!a.defense && a.lateLead!=null)) {
          assert.ok(a.converted<=a.lateLead && a.lateLead<=2*a.pairs)
          assert.ok(a.repeatPass<=a.student.avoidable && a.earlyWins<=a.ended)
          assert.ok((await page.locator('#finishes').innerText()).includes(a.converted+" / "+a.lateLead))
        }
      }
    }
  }
  mkdirSync('test-output',{recursive:true})
  await page.screenshot({path:'test-output/m3.png',fullPage:true})
  await page.locator('#metric').selectOption('outcome')
  assert.ok((await page.locator('#caption').innerText()).includes(info.metrics[0].outcome.toFixed(4)))
  if (info.status.done>10) {
    await page.locator('#next').click()
    assert.match(await page.locator('#count').innerText(),/第 2 /)
    await page.locator('#prev').click()
  }
  await page.locator('#game').fill(String(info.status.done))
  assert.equal(await page.locator('#rows tr').count(),1)
  async function download() {
    const [event]=await Promise.all([page.waitForEvent('download'),page.locator('#rows button').first().click()])
    const file=await event.path()
    const {state}=restoreMatch(readFileSync(file,'utf8'))
    assert.ok(state.terminal)
    return {file,state}
  }
  let sample=await download()
  if (info.status.config.starts && info.status.done>info.status.config.practice.start) {
    const first=info.status.config.practice.start+1
    if (first>info.status.done-2000) {
      await page.locator('#game').fill(String(first))
      assert.match(await page.locator('#rows').innerText(),/手起 .*落后/)
      const seed=JSON.parse(readFileSync(join(dir,'starts.json')))[0]
      const saved=JSON.parse(readFileSync((await download()).file,'utf8'))
      assert.deepEqual(saved.actions.slice(0,seed.offset),seed.actions)
      assert.ok(saved.actions.length>seed.offset)
    }
  }
  await page.locator('#game').fill('')
  if (info.arenas.length) {
    await page.locator('#source').selectOption('0')
    assert.ok((await page.locator('#count').innerText()).startsWith(2*info.arenas[0].pairs+' 局'))
    sample=await download()
  }
  if (info.duels?.length) {
    await page.locator('#source').selectOption(String(info.arenas.length))
    assert.ok((await page.locator('#count').innerText()).startsWith(2*info.duels[0].pairs+' 局'))
    sample=await download()
  }
  if (info.restarts?.length) {
    await page.locator('#source').selectOption(String(info.arenas.length+info.duels.length+info.restarts.length-1))
    assert.ok((await page.locator('#count').innerText()).startsWith(info.restarts.at(-1).games+' 局'))
    assert.match(await page.locator('#rows').innerText(),/落后/)
    sample=await download()
  }
  await page.setViewportSize({width:390,height:844})
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true)
  await page.screenshot({path:'test-output/m3-mobile.png'})
  await page.goto(pathToFileURL(resolve('吃棋.html')).href)
  await page.locator('#file').setInputFiles(sample.file)
  await page.locator('#dialog-buttons .primary').click()
  assert.equal(await page.locator('.record-row').count(),sample.state.turn)
  assert.deepEqual(errors,[])
  console.log('离线报告验证通过，共',info.metrics.length,'批、',info.arenas.length,'组换色赛，棋谱回放',sample.state.turn,'手')
} finally { await browser.close() }
