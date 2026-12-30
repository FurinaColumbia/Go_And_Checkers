import { existsSync, readdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { createInterface } from 'node:readline/promises'
import { parseArgs } from 'node:util'
import { ACTIONS, POINTS, restoreMatch } from '../engine/index.js'
import { search } from './agents.js'
import { configuration } from './games.js'
import { independentAudit } from './audit.js'
import { exportGame, report, verify, names } from './report.js'
import { RUNS, openStore } from './store.js'
import { run, DEFAULT_WORKERS } from './runner.js'

const labels={ready:'准备就绪',running:'运行中',paused:'已暂停',interrupted:'已中断，可恢复',complete:'已完成'}
const say=console.log
function duration(ms) {
  const total=Math.floor(ms/1000)
  return [Math.floor(total/3600),Math.floor(total/60)%60,total%60].map(n=>String(n).padStart(2,'0')).join(':')
}
function read(name,fn) {
  const store=openStore(name)
  try { return fn(store) } finally { store.close() }
}
function showStatus(s) {
  say(s.name+'　'+labels[s.status]+'　完局 '+s.done+'/'+s.config.games+'　局中存档 '+s.pending+'　累计 '+duration(s.elapsed))
}
function list() {
  const rows=[]
  if (existsSync(RUNS)) for (const name of readdirSync(RUNS)) {
    if (!existsSync(join(RUNS,name,'run.sqlite'))) continue
    try { rows.push(read(name,s=>s.status())) }
    catch (e) { console.error(name,e.message) }
  }
  return rows.sort((a,b)=>b.updated-a.updated)
}

function createReport(name) {
  read(name,store=>{
    const r=report(store)
    say('已完成 '+r.games+' 局，平均 '+r.meanTurns+' 手，上限结束 '+r.limitPct+'%')
    for (const row of r.ranking) say(names[row.name]+'  '+row.wins+' 胜 '+row.draws+' 平 '+row.losses+' 负　得分率 '+row.scorePct+'%')
    say('离线报告　'+join(store.dir,'report.html'))
  })
}
function check(name) {
  read(name,store=>{
    const progress=store.status()
    if (progress.status==='running') throw new Error('请等任务暂停或完成后再复核')
    const replays=verify(store)
    const independent=independentAudit(store)
    const audit={version:store.meta().version,replays,independent}
    writeFileSync(join(store.dir,'audit.json'),JSON.stringify(audit,null,2))
    report(store)
    say('通过逐动作复核和独立全盘判定',audit)
  })
}

async function execute(name,opts) {
  const pause=new AbortController()
  const listener=line=>{
    if (['p','pause','暂停'].includes(line.trim().toLowerCase())) {
      say('正在保存各对局，请等待安全退出。')
      pause.abort()
    }
  }
  if (process.stdin.isTTY) {
    process.stdin.setEncoding('utf8')
    process.stdin.on('data',listener)
    process.stdin.resume()
  }
  try {
    const budget=opts.hours===undefined ? '不限时' : '本次最多运行 '+opts.hours+' 小时'
    say('任务 '+name+'　'+budget+'　'+(opts.workers??DEFAULT_WORKERS)+' 个工作线程')
    say('输入 P 后回车或按 Ctrl+C 保存暂停。看到“已暂停”后可关机。')
    const result=await run(name,{
      ...opts,signal:pause.signal,
      onProgress:p=>say('['+duration(p.elapsed)+'] '+p.done+'/'+p.total+' 局　'+(p.reason?'正在暂停':'运行中'))
    })
    say(labels[result.status]+'　完局 '+result.done+'　局中存档 '+result.pending)
    if (result.status!=='complete') say('下次继续　node ai/cli.js resume '+name)
    createReport(name)
  } finally {
    if (process.stdin.isTTY) {
      process.stdin.off('data',listener)
      process.stdin.pause()
    }
  }
}

function requestPause(name) {
  read(name,s=>{
    if (s.status().status!=='running') return showStatus(s.status())
    if (s.requestPause()) say('已请求暂停。请等待原窗口显示“已暂停”，或用 status 确认。')
  })
}

async function menu() {
  const rl=createInterface({input:process.stdin,output:process.stdout})
  const ask=async (label,fallback)=> (await rl.question(label+' ['+fallback+'] ')).trim() || fallback
  try {
    say('\n  吃棋  /  AI 实验室     M1 至 M6\n')
    const rows=list()
    rows.forEach((s,i)=>{process.stdout.write('  '+(i+1)+'. ');showStatus(s)})
    say('\n  1  继续任务     2  新建竞技     3  环境测试\n  4  暂停任务     5  生成报告     6  导出棋谱')
    say((process.env.CHIQI_LAB
      ? '  7  M3–M5 旧训练任务\n  8  四档训练与续训       9  四档竞技和固定题诊断'
      : '  神经网络训练请打开 四档训练.cmd')+'     0  退出\n')
    const action=await ask('选择功能',rows.some(r=>r.status!=='complete')?'1':'2')
    if (action==='0') return
    // Hand the console back to the launcher before Python opens stdin.
    if (['7','8','9'].includes(action) && process.env.CHIQI_LAB) { process.exitCode=66+Number(action); return }
    if (!['1','2','3','4','5','6'].includes(action)) throw new Error('功能编号无效')
    const fresh=action==='2'||action==='3'
    let name,config
    if (fresh) {
      name=await ask('任务名',(action==='2'?'arena':'random')+'-'+Date.now())
      config=action==='2'?configuration({
        mode:'arena',pairs:Number(await ask('每组选手的开局对数（5 个选手共 20 × 对数 局）','25')),
        simulations:Number(await ask('每次搜索模拟数','32')),
        seed:Number(await ask('随机种子',String(Date.now()>>>0)))
      }):configuration({games:Number(await ask('随机局数','1000')),seed:Date.now()>>>0})
    } else {
      if (!rows.length) throw new Error('尚无任务')
      const first=rows.findIndex(s=>s.status!=='complete')
      const i=Number(await ask('上方的任务序号',String(action==='1'&&first>=0?first+1:1)))-1
      if (!rows[i]) throw new Error('任务序号无效')
      name=rows[i].name
      if (action==='4') return requestPause(name)
      if (action==='5') return createReport(name)
      if (action==='6') {
        const n=Number(await ask('局号','1'))
        return say(read(name,s=>exportGame(s,n)))
      }
      if (rows[i].status==='complete') return createReport(name)
    }
    const workers=Number(await ask('工作线程数',String(DEFAULT_WORKERS)))
    rl.close()
    return await execute(name,{config,workers})
  } finally { rl.close() }
}

function analyze(path,opts) {
  const {state}=restoreMatch(readFileSync(path,'utf8'))
  if (state.terminal) throw new Error('棋局已结束')
  const details=search(state,opts)
  const actionName=id=>{
    const a=ACTIONS[id]
    if (a.type==='pass') return '停一手'
    if (a.type==='stop') return '结束连跳'
    const end=POINTS[a.to].name
    return a.from<0?'落子 '+end:POINTS[a.from].name+(a.type==='step'?' 走到 ':' 跳到 ')+end
  }
  say('第 '+(state.turn+1)+' 手　'+(state.toPlay===1?'黑方':'白方')+'　建议 '+actionName(details.action))
  say('模拟 '+details.simulations+' 次，最深 '+details.depth+' 个决策')
  for (const p of details.policy.filter(x=>x.visits).sort((a,b)=>b.visits-a.visits||b.q-a.q).slice(0,5)) {
    say(actionName(p.action)+'　访问 '+p.visits+'　价值 '+p.q.toFixed(3))
  }
}

const help=`吃棋 AI 实验室
  node ai/cli.js menu
  node ai/cli.js run env01 --mode random --games 1000
  node ai/cli.js run arena01 --mode arena --pairs 25 --simulations 32
  node ai/cli.js resume arena01 --workers 6
  node ai/cli.js pause arena01
  node ai/cli.js status [任务名]
  node ai/cli.js report 任务名
  node ai/cli.js verify 任务名
  node ai/cli.js export 任务名 局号 [--turn 截取到第几手]
  node ai/cli.js analyze 棋谱.json --simulations 128
  启动和恢复默认不限时。只想限时运行一次时可加 --hours 小时数。
  可选参数和训练接口见 ai/README.md`

async function main() {
  const [cmd,...args]=process.argv.slice(2)
  if (!cmd || ['help','--help','-h'].includes(cmd)) return say(help)
  if (cmd==='menu') return menu()
  const controls=['hours','workers','checkpoint']
  const params=['simulations','rollout']
  let allowed=[]
  if (cmd==='run') allowed=[...controls,...params,'mode','seed','games','players','pairs','max-turns','opening','audit-every']
  if (cmd==='resume') allowed=controls
  if (cmd==='export') allowed=['turn']
  if (cmd==='analyze') allowed=[...params,'agent']
  const {positionals,values:v}=parseArgs({
    args,allowPositionals:true,options:Object.fromEntries(allowed.map(key=>[key,{type:'string'}]))
  })
  const [name,n]=positionals
  if (positionals.length!==(cmd==='export'?2:1) && !(cmd==='status'&&!positionals.length)) throw new Error(help)
  if (cmd==='status') return name?read(name,s=>showStatus(s.status())):list().forEach(showStatus)
  if (cmd==='pause') return requestPause(name)
  if (cmd==='report') return createReport(name)
  if (cmd==='verify') return check(name)
  if (cmd==='export') return say(read(name,s=>exportGame(s,Number(n),v.turn===undefined?undefined:Number(v.turn))))
  const num=k=>v[k]===undefined?undefined:Number(v[k])
  const searchOpts={simulations:num('simulations'),rolloutSteps:v.rollout==='full'?'full':num('rollout')}
  if (cmd==='analyze') return analyze(name,{...searchOpts,agent:v.agent})
  if (cmd!=='run' && cmd!=='resume') throw new Error(help)
  const opts={hours:num('hours'),workers:num('workers'),interval:num('checkpoint')===undefined?undefined:Math.round(num('checkpoint')*1000)}
  if (cmd==='run') {
    if (v.mode==='arena' && v.games!==undefined) throw new Error('竞技局数由 --pairs 和 --players 决定')
    if ((v.mode??'random')==='random' && ['pairs','players','opening',...params].some(k=>v[k]!==undefined)) throw new Error('竞技参数需要 --mode arena')
    opts.config=configuration({
      ...searchOpts,mode:v.mode,seed:num('seed'),maxTurns:num('max-turns'),opening:num('opening'),
      auditEvery:num('audit-every'),games:num('games'),pairs:num('pairs'),players:v.players?.split(',')
    })
  }
  return execute(name,opts)
}
main().catch(e=>{console.error('操作失败　'+e.message);process.exitCode=1})
