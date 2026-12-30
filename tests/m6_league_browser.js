// Exercise the actual standalone file, including downloads back through the engine.
import assert from 'node:assert/strict'
import {existsSync, readFileSync} from 'node:fs'
import {dirname, join, resolve} from 'node:path'
import {pathToFileURL} from 'node:url'
import {chromium} from 'playwright-core'
import {restoreMatch, score} from '../engine/index.js'

const file = resolve(process.argv[2])
const folder = dirname(file)
const json = name => JSON.parse(readFileSync(join(folder, name), 'utf8'))
const {games} = json('games.json')
const d = json('summary.json')
const browser = await chromium.launch({headless:true, ...(process.env.CHIQI_BROWSER
  ? {executablePath:process.env.CHIQI_BROWSER} : {channel:'msedge'})})
try {
  const page = await browser.newPage({viewport:{width:1220, height:880}, acceptDownloads:true})
  page.setDefaultTimeout(8000)
  const el = q => page.locator(q)
  const errors = []
  page.on('pageerror', e => errors.push(e.message))
  await page.route(/^https?:/, route => {
    errors.push(route.request().url())
    return route.abort()
  })
  await page.goto(pathToFileURL(file).href)
  assert.deepEqual(errors, [])
  const output = process.env.CHIQI_M6_PREVIEW
  const screenshot = async view => {
    if (output) await page.screenshot({path:join(output, d.name+'-'+view+'.png'), fullPage:true})
  }
  const download = async selector => {
    const [event] = await Promise.all([page.waitForEvent('download'), el(selector).click()])
    return restoreMatch(readFileSync(await event.path(), 'utf8'))
  }
  const width = async size => {
    await page.setViewportSize({width:size,height:760})
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth), size)
  }
  assert.equal(await el('#total').textContent(), String(games.length))
  assert.equal(await el('.pairs button').count(), games.length)
  const round = d.mode === 'round'
  const n = round ? 4 : Object.keys(d.challenges).length
  assert.equal(await el('.card').count(), n)
  assert.equal(await el('#results tbody tr').count(), n)
  assert.equal(await el('#endtable tbody tr').count(), n)
  assert.equal(await el('#meta tbody tr').count(), Object.keys(d.models).length)
  assert.equal(await el('#duels .duel').count(), round ? 6 : 2*n)
  for (const link of await el('footer a').all()) {
    assert.ok(existsSync(join(folder, await link.getAttribute('href'))))
  }
  await screenshot('desktop')
  await width(1220)
  const any = games.length > 0
  assert.equal(await el('#replay').isVisible(), any)
  assert.equal(await el('#matrix').isVisible(), any)
  if (any) {
    const passes = games.filter(g=>g.summary.reason==='passes').length
    assert.match(await el('#endtitle').textContent(), new RegExp('双停 '+passes+' 局，达到上限 '+(d.games-passes)+' 局'))
    await el('#endtitle').click()
    assert.ok(await el('#endtable').isVisible())
    const game = games[0]
    assert.equal(await el('#range').inputValue(), '4')
    assert.equal(await el('#game').inputValue(), '0')
    assert.equal(await el('#board svg').count(), 1)
    assert.equal(await el('#list button').count(), game.summary.turns+1)
    const prefix = await download('#prefix')
    assert.deepEqual(prefix.actions, game.actions.slice(0,4))
    assert.equal(prefix.state.turn, 4)
    await el('#swap').click()
    assert.equal(await el('#game').inputValue(), '1')
    assert.deepEqual((await download('#prefix')).state.board, prefix.state.board)
    await el('#swap').click()
    const full = await download('#export')
    assert.deepEqual(full.actions, game.actions)
    assert.equal(full.state.terminal, game.summary.reason)
    assert.equal(score(full.state.board).winner, game.summary.winner)
    await el('#first').click()
    assert.equal(await el('#range').inputValue(), '0')
    await el('#next').click()
    assert.equal(await el('#range').inputValue(), '1')
    await el('#prev').click()
    assert.equal(await el('#range').inputValue(), '0')
    await el('#play').click()
    await page.waitForFunction(()=>Number(document.getElementById('range').value)>0)
    await el('#end').click()
    assert.equal(await el('#range').inputValue(), String(full.state.turn))
    assert.equal(await el('#play').textContent(), '播放')
    assert.equal(await el('#list [aria-current=true]').count(), 1)
    assert.equal(await el('#points b').first().textContent(), String(game.summary.blackScore))
    assert.equal(await el('#points b').last().textContent(), String(game.summary.whiteScore))
    if (game.audit.maxTake > 0) {
      await el('#swing').click()
      assert.equal(await el('#range').inputValue(), String(game.audit.maxTakeTurn))
    }
    if (full.state.turn >= 120) {
      await el('#mid').click()
      assert.equal((await download('#prefix')).state.turn, 120)
    }
    const count = await el('#match option').count()
    await el('#match').selectOption(String(count-1))
    await el('#game').selectOption(String(games.length-1))
    assert.deepEqual((await download('#export')).actions, games.at(-1).actions)
    await el('.pairs button').first().click()
    assert.equal(await el('#game').inputValue(),'0')
  }
  await width(390)
  await screenshot('mobile')
  await width(320)
  await width(840)
  await width(1024)
  assert.deepEqual(errors, [])
  console.log('M6 '+d.name+' offline browser OK · '+games.length+' games')
} finally {
  await browser.close()
}
