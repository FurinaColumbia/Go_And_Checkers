// Check the generated training report offline. Accept a release report or a live path.
import { strict as assert } from 'node:assert'
import { existsSync, mkdirSync } from 'node:fs'
import { resolve } from 'node:path'
import { pathToFileURL } from 'node:url'
import { launchBrowser } from './m6-ui-driver.js'

const live='training-runs/M6-01/report.html'
const file=process.argv[2]||(existsSync(live)?live:'ai/m6/results/report.html')
const browser=await launchBrowser()
const errors=[]
mkdirSync('test-output',{recursive:true})
try {
  const page=await browser.newPage({offline:true})
  page.on('pageerror',e=>errors.push(e.message))
  await page.goto(pathToFileURL(resolve(file)).href)
  for(const width of [1360,768,390,320]){
    await page.setViewportSize({width,height:910})
    assert.equal(await page.locator('article').count(),4)
    assert.equal(await page.locator('#probes tbody tr').count(),4)
    assert.equal(await page.locator('#field option').count(),10)
    for(let i=9;i>=0;i--){
      await page.selectOption('#field',String(i))
      const values=await page.evaluate(()=>({
        width:document.documentElement.scrollWidth,
        invalid:/undefined|NaN|Infinity/.test(document.body.innerText+document.getElementById('plot').innerHTML),
        stages:document.querySelectorAll('#schedule tbody tr').length,
        points:document.querySelectorAll('#plot circle').length
      }))
      assert.equal(values.width,width)
      assert.equal(values.invalid,false)
      assert.equal(values.points,values.stages)
    }
    if(width===1360||width===390)
      await page.screenshot({path:'test-output/m6-report-'+width+'.png',fullPage:true})
  }
  assert.deepEqual(errors,[])
  console.log('四档训练报告通过，离线 4 种宽度、10 个指标、图表点数与更新记录一致')
}finally{
  await browser.close()
}
