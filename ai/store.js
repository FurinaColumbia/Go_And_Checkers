import { DatabaseSync } from 'node:sqlite'
import { existsSync, mkdirSync, readFileSync } from 'node:fs'
import { join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { createHash } from 'node:crypto'

export const RUNS = resolve(process.env.CHIQI_RUNS || fileURLToPath(new URL('../ai-runs/',import.meta.url)))
export const version = () => {
  const hash = createHash('sha256')
  for (const file of ['../engine/board.js','../engine/game.js','environment.js','agents.js','games.js']) {
    hash.update(readFileSync(new URL(file,import.meta.url),'utf8').replaceAll('\r\n','\n'))
  }
  return hash.digest('hex')
}

export function directory(name) {
  if (typeof name!=='string' || !/^[a-zA-Z0-9_\u4e00-\u9fff-]{1,64}$/.test(name) ||
      /^(nul|con|prn|aux|com\d|lpt\d)$/i.test(name)) throw new Error('任务名限中文、字母、数字、下划线和短横线')
  return join(RUNS,name)
}

// A separate SQLite file holds an OS-backed write lock for the lifetime of
// the runner. Closing or killing the process always releases it, even on reboot.
export function lease(dir) {
  const db=new DatabaseSync(join(dir,'owner.sqlite'))
  try { db.exec('BEGIN IMMEDIATE') }
  catch (e) {
    db.close()
    if (e.errcode===5) return null
    throw e
  }
  return () => db.close()
}

export function openStore(name, config) {
  const dir=directory(name)
  if (config) {
    mkdirSync(RUNS,{recursive:true})
    if (existsSync(dir)) throw new Error('同名任务已存在，请选择继续或换一个任务名')
    mkdirSync(dir)
  }
  const filename=join(dir,'run.sqlite')
  if (!config && !existsSync(filename)) throw new Error('找不到任务 '+name)
  const db=new DatabaseSync(filename)
  try {
    db.exec('PRAGMA busy_timeout=5000; PRAGMA synchronous=FULL;')
    if (config) {
      db.exec(`
        PRAGMA journal_mode=WAL;
        BEGIN IMMEDIATE;
        CREATE TABLE run(
          id INTEGER PRIMARY KEY CHECK(id=1), config TEXT NOT NULL, version TEXT NOT NULL,
          status TEXT NOT NULL, pause INTEGER DEFAULT 0, reason TEXT DEFAULT '',
          created INTEGER, updated INTEGER, elapsed INTEGER DEFAULT 0, sessions INTEGER DEFAULT 0
        );
        CREATE TABLE games(
          id INTEGER PRIMARY KEY, actions TEXT NOT NULL, turn INTEGER NOT NULL,
          summary TEXT, decisions INTEGER NOT NULL
        );
      `)
      const now=Date.now()
      db.prepare("INSERT INTO run(id,config,version,status,created,updated) VALUES(1,?,?,'ready',?,?)")
        .run(JSON.stringify(config),version(),now,now)
      db.exec('COMMIT')
    }
    const meta=db.prepare('SELECT * FROM run WHERE id=1')
    const info=meta.get()
    if (!info) throw new Error('任务信息不完整')
    const cfg=JSON.parse(info.config)
    const saved=db.prepare(`INSERT INTO games(id,actions,turn,summary,decisions) VALUES(?,?,?,?,?)
      ON CONFLICT(id) DO UPDATE SET actions=excluded.actions,turn=excluded.turn,
        summary=excluded.summary,decisions=excluded.decisions
      WHERE games.summary IS NULL AND excluded.decisions>=games.decisions`)
    const progress=db.prepare(`SELECT COUNT(summary) AS done,
      COUNT(*)-COUNT(summary) AS pending, COALESCE(SUM(decisions),0) AS decisions FROM games`)
    const pause=db.prepare('SELECT pause FROM run WHERE id=1')
    const row=db.prepare('SELECT * FROM games WHERE id=?')
    const finish=db.prepare('UPDATE run SET updated=?,elapsed=?,status=?,reason=? WHERE id=1')
    function transaction(fn) {
      db.exec('BEGIN IMMEDIATE')
      try {
        fn()
        db.exec('COMMIT')
      } catch (e) {
        db.exec('ROLLBACK')
        throw e
      }
    }
    return {
      dir, config:cfg, db,
      meta:()=>meta.get(),
      row:id=>row.get(id),
      progress:()=>progress.get(),
      status() {
        const {status,reason,created,updated,elapsed,sessions}=meta.get()
        let actual=status
        if (status==='running') {
          const release=lease(dir)
          if (release) { release(); actual='interrupted' }
        }
        return {name,status:actual,reason,created,updated,elapsed,sessions,config:cfg,...progress.get()}
      },
      begin() {
        if (info.version!==version()) throw new Error('规则或选手代码已变动，禁止混合不同版本的结果。请保留原任务并用新名字启动。')
        db.prepare("UPDATE run SET pause=0,status='running',reason='',updated=?,sessions=sessions+1 WHERE id=1").run(Date.now())
      },
      requestPause:()=>db.prepare("UPDATE run SET pause=1 WHERE status='running'").run().changes,
      pausing:()=>Boolean(pause.get().pause),
      flush(rows,elapsed,status='running',reason='') {
        transaction(()=>{
          for (const r of rows) {
            const result=saved.run(r.index,JSON.stringify(r.actions),r.turn,r.summary?JSON.stringify(r.summary):null,r.actions.length)
            if (result.changes!==1) throw new Error('重复或回退写入，第 '+(r.index+1)+' 局')
          }
          finish.run(Date.now(),elapsed,status,reason)
        })
      },
      close:()=>db.close()
    }
  } catch (e) {
    db.close()
    throw e
  }
}
