import { Worker } from 'node:worker_threads'
import { availableParallelism } from 'node:os'
import { lease, openStore } from './store.js'

export const DEFAULT_WORKERS = Math.max(1,Math.min(6,availableParallelism()-1))

export async function run(name, {
  config,workers=DEFAULT_WORKERS,hours,interval=3000,onProgress=()=>{},signal
}={}) {
  if (!Number.isInteger(workers) || workers<1 || workers>32) throw new Error('并行数应为 1 到 32')
  if (hours!==undefined && (!Number.isFinite(hours) || hours<=0 || hours>168)) throw new Error('可选时长应大于 0 且不超过 168 小时')
  if (!Number.isInteger(interval) || interval<50 || interval>60000) throw new Error('存档间隔应为 50 至 60000 毫秒')
  const store=openStore(name,config)
  const unlock=lease(store.dir)
  if (!unlock) { store.close(); throw new Error('本任务已在运行，不能重复启动') }
  const pool=new Set()
  const flag=new Int32Array(new SharedArrayBuffer(4))
  const cfg=store.config
  const time0=Date.now(), previous=store.meta().elapsed
  const elapsed=()=>previous+(Date.now()-time0)
  let timer, reason='', started=false
  const stop=why=>{
    if (!reason) reason=why
    Atomics.store(flag,0,1)
  }
  const pause=()=>stop('manual')
  // A time budget is opt-in for this invocation only, including after resume.
  const end=hours===undefined ? Infinity : time0+hours*3600000
  try {
    const pending=store.progress()
    if (pending.done===cfg.games) return {status:'complete',...pending}
    store.begin()
    started=true
    const unfinished=store.db.prepare('SELECT id FROM games WHERE summary IS NULL ORDER BY id').all().map(r=>r.id)
    let cursor=0, partialCursor=0, done=pending.done
    function next() {
      if (partialCursor<unfinished.length) {
        const index=unfinished[partialCursor++]
        return {index,actions:JSON.parse(store.row(index).actions)}
      }
      while (cursor<cfg.games) {
        const index=cursor++
        if (!store.row(index)) return {index,actions:[]}
      }
      return null
    }
    process.on('SIGINT',pause)
    process.on('SIGTERM',pause)
    process.on('SIGHUP',pause)
    signal?.addEventListener('abort',pause)
    if (signal?.aborted) pause()
    let lastInfo=0, lastHeartbeat=0
    await new Promise((resolve,reject)=>{
      function guard(fn) {
        return (...args)=>{
          try { fn(...args) } catch (err) { reject(err) }
        }
      }
      const tick=guard(()=>{
        const now=Date.now()
        if (now>=end) stop('time')
        if (!reason && store.pausing()) pause()
        if (now-lastHeartbeat>=3000) {
          store.flush([],elapsed())
          lastHeartbeat=now
        }
        if (now-lastInfo>=5000) {
          onProgress({done,total:cfg.games,elapsed:elapsed(),workers:pool.size,reason})
          lastInfo=now
        }
      })
      const dispatch=worker=>{
        if (Date.now()>=end) stop('time')
        const task=reason ? null : next()
        if (task) {
          worker.index=task.index
          worker.postMessage(task)
        } else {
          pool.delete(worker)
          worker.terminate().catch(reject)
          if (!pool.size) resolve()
        }
      }
      const count=Math.min(cfg.games-done,workers)
      for (let i=0;i<count;i++) {
        const worker=new Worker(new URL('./worker.js',import.meta.url),{
          workerData:{config:cfg,signal:flag.buffer,interval},execArgv:[]
        })
        pool.add(worker)
        worker.on('error',reject)
        worker.on('exit',code=>{
          if (pool.has(worker)) reject(new Error('工作线程异常退出 '+code))
        })
        worker.on('message',guard(({kind,snapshot})=>{
          if (snapshot.index!==worker.index) throw new Error('工作线程返回错误局号')
          store.flush([snapshot],elapsed())
          if (kind==='result') {
            if (snapshot.summary) done++
            else if (!reason) throw new Error('收到意外中断')
            dispatch(worker)
          }
        }))
        dispatch(worker)
      }
      timer=setInterval(tick,100)
      tick()
    })
    const status=done===cfg.games?'complete':'paused'
    store.flush([],elapsed(),status,status==='complete'?'':reason)
    return {status,reason,elapsed:elapsed(),...store.progress(),total:cfg.games}
  } catch (e) {
    stop('error')
    if (started) store.flush([],elapsed(),'interrupted',String(e.message).slice(0,400))
    throw e
  } finally {
    clearInterval(timer)
    process.off('SIGINT',pause)
    process.off('SIGTERM',pause)
    process.off('SIGHUP',pause)
    signal?.removeEventListener('abort',pause)
    await Promise.allSettled([...pool].map(worker=>worker.terminate()))
    store.close()
    unlock()
  }
}
