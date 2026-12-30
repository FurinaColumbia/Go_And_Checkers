// Operate the same controls in the intercepted and live loopback suites.
import { existsSync } from 'node:fs'
import { chromium } from 'playwright-core'

export function launchBrowser() {
  const executablePath = [
    process.env.CHIQI_BROWSER, 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
    'C:/Program Files/Microsoft/Edge/Application/msedge.exe',
    'C:/Program Files/Google/Chrome/Application/chrome.exe','/usr/bin/chromium','/usr/bin/google-chrome'
  ].find(p=>p && existsSync(p))
  return chromium.launch({headless:true,executablePath,args:['--disable-background-networking','--disable-sync','--no-first-run']})
}

export function controls(page) {
  const at=id=>page.locator('#'+id)
  const el=id=>page.locator(id)
  const click=id=>at(id).click()
  const cell=name=>el('.hole[data-name="'+name+'"]')
  const saved=async()=>JSON.parse(await page.evaluate(()=>localStorage.getItem('chiqi.match.v1')))
  const choose=(name,value)=>el('input[name="'+name+'"][value="'+value+'"]').check()
  const ok=()=>el('#dialog-buttons .primary').click()
  const dismiss=()=>click('close')
  const mode=async ({mode='play',human='1',tier='Luna',black='Terra',white='Sol',level='standard'}={})=>{
    await choose('mode',mode)
    if (mode==='play') {await choose('human',human);await at('ai-tier').selectOption(tier)}
    if (mode==='watch') {await at('black-tier').selectOption(black);await at('white-tier').selectOption(white)}
    if (mode!=='local') await choose('level',level)
  }
  const fresh=async (options={},limit)=>{
    await click('new')
    await mode(options)
    if (limit !== undefined) await at('limit').fill(String(limit))
    await ok()
  }
  const load=async (input,options)=>{
    const [picker]=await Promise.all([page.waitForEvent('filechooser'),click('import')])
    await picker.setFiles({name:'import.json',mimeType:'application/json',buffer:Buffer.from(JSON.stringify(input))})
    await at('dialog-title').waitFor()
    if(options) await mode(options)
    await ok()
  }
  return {at,el,click,cell,saved,ok,dismiss,mode,fresh,load}
}
