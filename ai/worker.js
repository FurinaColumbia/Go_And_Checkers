import { parentPort, workerData } from 'node:worker_threads'
import { game } from './games.js'

const { config, signal, interval } = workerData
const flag = new Int32Array(signal)
const cancelled = () => Atomics.load(flag,0) !== 0
const send = (kind,snapshot) => parentPort.postMessage({kind,snapshot})
parentPort.on('message', ({index,actions}) => {
  const result=game(config,index,actions,{
    cancelled,interval,checkpoint: snapshot=>send('checkpoint',snapshot)
  })
  send('result',result)
})
