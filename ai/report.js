import { readFileSync, writeFileSync, renameSync, existsSync, openSync, closeSync, writeSync } from 'node:fs'
import { join } from 'node:path'
import { isDeepStrictEqual } from 'node:util'
import { BLACK, WHITE, RECORD_FORMAT, restoreMatch } from '../engine/index.js'
import { game } from './games.js'
import { version } from './store.js'

export const names={random:'随机',greedy:'贪心',heuristic:'局面启发式',uct:'UCT',mcts:'引导式 MCTS'}
const round=x=>Math.round(x*100)/100
const pct=(n,d)=>d?round(n*100/d):0

export function aggregate(config, games) {
  const tally=new Map(), pairings=new Map()
  const result={
    games:0,blackWins:0,whiteWins:0,draws:0,limits:0,passes:0,sweeps:0,
    turns:0,decisions:0,checks:0,captures:0,margin:0,chains:0,jumpTurns:0,hops:0,longest:0,
    actions:{place:0,step:0,jump:0,stop:0,pass:0}
  }
  const row=()=>({games:0,wins:0,draws:0,losses:0,margin:0,blackGames:0,blackWins:0,whiteWins:0})
  function update(table,key,winner,side,margin) {
    if (!table.has(key)) table.set(key,row())
    const stat=table.get(key)
    stat.games++
    stat.margin+=margin
    if (side===BLACK) stat.blackGames++
    if (!winner) stat.draws++
    else if (winner===side) {
      stat.wins++
      stat[side===BLACK?'blackWins':'whiteWins']++
    } else stat.losses++
  }
  for (const g of games) {
    result.games++
    if (g.blackScore===121 || g.whiteScore===121) result.sweeps++
    const delta=g.blackScore-g.whiteScore
    result[g.winner===BLACK?'blackWins':g.winner===WHITE?'whiteWins':'draws']++
    result[g.reason==='limit'?'limits':'passes']++
    for (const field of ['turns','decisions','checks']) result[field]+=g[field]
    result.captures+=g.blackCaptures+g.whiteCaptures
    result.margin+=Math.abs(delta)
    result.chains+=g.multi
    result.jumpTurns+=g.jumps
    result.hops+=g.hopTotal
    result.longest=Math.max(result.longest,g.longest)
    for (const field of Object.keys(result.actions)) result.actions[field]+=g.counts[field]
    if (config.mode==='arena') {
      update(tally,g.black,g.winner,BLACK,delta)
      update(tally,g.white,g.winner,WHITE,-delta)
      const forward=config.players.indexOf(g.black)<config.players.indexOf(g.white)
      const key=forward?[g.black,g.white]:[g.white,g.black]
      update(pairings,key.join('/'),g.winner,forward?BLACK:WHITE,forward?delta:-delta)
    }
  }
  function lines(table) {
    return [...table].map(([name,x])=>({
      name,...x,scorePct:pct(x.wins+x.draws/2,x.games),
      meanMargin:round(x.margin/x.games),
      blackWinPct:pct(x.blackWins,x.blackGames),whiteWinPct:pct(x.whiteWins,x.games-x.blackGames)
    }))
  }
  return {...result,
    meanTurns:round(result.turns/(result.games||1)),meanCaptures:round(result.captures/(result.games||1)),
    meanMargin:round(result.margin/(result.games||1)),limitPct:pct(result.limits,result.games),
    meanHops:round(result.hops/(result.jumpTurns||1)),
    ranking:lines(tally).sort((a,b)=>b.scorePct-a.scorePct),
    pairings:lines(pairings)
  }
}

// Verification is independent of the stored result: replay every decision
// with play(), repeat the scheduled mask audits and rederive all statistics.
export function verify(store) {
  if (store.meta().version!==version()) throw new Error('引擎或策略版本不同，不能按本版本复核')
  if (store.db.prepare('PRAGMA integrity_check').get().integrity_check!=='ok') throw new Error('SQLite 完整性检查失败')
  let completed=0, partial=0, decisions=0
  for (const row of store.db.prepare('SELECT * FROM games ORDER BY id').iterate()) {
    const actions=JSON.parse(row.actions)
    const check=game(store.config,row.id,actions,{verifyOnly:true})
    if (actions.length!==row.decisions || check.turn!==row.turn ||
        !isDeepStrictEqual(check.summary,JSON.parse(row.summary))) throw new Error('棋谱复核失败，局号 '+(row.id+1))
    decisions+=row.decisions
    if (row.summary) completed++
    else partial++
  }
  if (store.meta().status==='complete' && completed!==store.config.games) throw new Error('完赛总数与计划不符')
  return {completed,partial,decisions}
}

export function exportGame(store, number, turn) {
  if (!Number.isInteger(number) || number<1) throw new Error('局号从 1 开始')
  const row=store.row(number-1)
  if (!row) throw new Error('本局尚未存档')
  const record={format:RECORD_FORMAT,maxTurns:store.config.maxTurns,actions:JSON.parse(row.actions)}
  let suffix=''
  if (turn!==undefined) {
    if (!Number.isInteger(turn) || turn<0 || turn>row.turn) throw new Error('手数超出棋谱')
    const match=restoreMatch(JSON.stringify(record))
    record.actions.length=match.ends[turn]
    suffix='-turn-'+turn
  }
  const path=join(store.dir,'game-'+number+suffix+'.json')
  saveFile(path,JSON.stringify(record))
  return path
}

function saveFile(path, contents) {
  const tmp=path+'.'+process.pid+'.tmp'
  writeFileSync(tmp,contents)
  renameSync(tmp,path)
}

export function report(store) {
  const status=store.status(), config=store.config
  // Stream long experiments to CSV. Keep a bounded interactive sample so
  // pausing after many hours never requires loading all replays into memory.
  const compact=[], records=[]
  const columns=['number','round','black','white','winner','blackScore','whiteScore','neutral','blackCaptures','whiteCaptures','turns','decisions','reason','jumps','multi','longest','checks']
  const csv=join(store.dir,'games.csv'), tmp=csv+'.'+process.pid+'.tmp'
  const fd=openSync(tmp,'w')
  function* rows() {
    let buffer=columns.join(',')+'\r\n', bytes=0
    for (const r of store.db.prepare('SELECT id,summary,actions FROM games WHERE summary IS NOT NULL ORDER BY id').iterate()) {
      const g={number:r.id+1,...JSON.parse(r.summary)}
      buffer+=columns.map(k=>g[k]).join(',')+'\r\n'
      if (buffer.length>65536) { writeSync(fd,buffer); buffer='' }
      if (compact.length<5000 && bytes<8_000_000) {
        compact.push([g.number,g.black,g.white,g.blackScore,g.whiteScore,g.turns,g.reason,g.multi,g.longest,g.blackCaptures+g.whiteCaptures])
        records.push(JSON.parse(r.actions))
        bytes+=r.actions.length
      }
      yield g
    }
    if (buffer) writeSync(fd,buffer)
  }
  let summary
  try { summary=aggregate(config,rows()) } finally { closeSync(fd) }
  renameSync(tmp,csv)
  const data={status,summary,version:store.meta().version}
  saveFile(join(store.dir,'summary.json'),JSON.stringify(data,null,2))
  const template=readFileSync(new URL('./report.html',import.meta.url),'utf8')
  const path=join(store.dir,'audit.json')
  const audit=existsSync(path)?JSON.parse(readFileSync(path,'utf8')):null
  const checked=audit?.version===data.version && audit?.independent?.games===summary.games
  const payload=JSON.stringify({...data,games:compact,names,records,checked}).replaceAll('<','\\u003c')
  saveFile(join(store.dir,'report.html'),template.replace('/* RUN_DATA */',()=>payload))
  return summary
}
