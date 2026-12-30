import { play, reward } from '../../engine/index.js'
import { encode, randomStream } from '../environment.js'
import { perspective } from '../agents.js'

// Each node stores values for its own side to play. A jump can
// leave the same player on move, including several consecutive times.
export class Tree {
  constructor(state, config, game, decision, evaluation=false) {
    this.state=state
    this.simulations=config.simulations
    this.evaluation=evaluation
    this.rng=randomStream(config.seed,game,decision)
    this.root={state,visits:0,total:0}
    this.pending=this.root
    this.path=[]
  }
  inputs() {
    const obs=encode(this.pending.state)
    this.pending.ids=obs.legal
    return obs.planes
  }
  expand(logits,value) {
    const n=this.pending
    if (!Number.isFinite(value) || Math.abs(value)>1.001) throw new Error('Invalid value')
    n.base=value
    const k=n.ids.length
    n.children=new Array(k)
    const p=n.priors=new Float64Array(k)
    let peak=-Infinity, sum=0
    for (let i=0;i<k;i++) peak=Math.max(peak,p[i]=logits[n.ids[i]])
    for (let i=0;i<k;i++) sum+=p[i]=Math.exp(p[i]-peak)
    if (!(sum>0)) throw new Error('Invalid policy')
    for (let i=0;i<k;i++) p[i]/=sum
    if (n===this.root && !this.evaluation && k>1) {
      const noise=new Float64Array(k)
      const alpha=Math.min(1,10/k)
      let norm=0
      for (let i=0;i<k;i++) norm+=noise[i]=gamma(alpha,this.rng)
      if (norm>0) for (let i=0;i<k;i++) p[i]=.75*p[i]+.25*noise[i]/norm
    }
    if (n!==this.root) this.backup(n.state.toPlay,value)
    this.select()
  }
  backup(player,value) {
    for (const n of this.path) {
      n.total+=perspective(value,player,n.state.toPlay)
      n.visits++
    }
  }
  select() {
    this.pending=null
    while (this.root.visits<this.simulations) {
      let n=this.root
      this.path=[n]
      while (n.ids) {
        const scale=1.8*Math.sqrt(n.visits+1)
        let best=-Infinity, a=0, ties=0
        for (let i=0;i<n.ids.length;i++) {
          const child=n.children[i]
          const q=child ? perspective(child.total/child.visits,child.state.toPlay,n.state.toPlay) : n.base-.03
          const score=q+scale*n.priors[i]/(1+(child?.visits??0))
          if (score>best) { best=score; a=i; ties=1 }
          else if (score===best && this.rng()<1/(++ties)) a=i
        }
        n=n.children[a]??={state:play(n.state,n.ids[a]),visits:0,total:0}
        this.path.push(n)
      }
      if (!n.state.terminal) { this.pending=n; break }
      this.backup(n.state.toPlay,reward(n.state,n.state.toPlay))
    }
  }
  result() {
    const r=this.root
    if (this.pending || r.visits!==this.simulations) throw new Error('Incomplete search')
    const counts=[]
    let best=-1, bestVisits=0, bestQ=-Infinity, weight=0
    const power=this.state.turn<40 ? 1 : this.state.turn<160 ? 1.5 : 3
    for (let i=0;i<r.ids.length;i++) {
      const c=r.children[i]
      if (!c) continue
      const id=r.ids[i], count=c.visits
      const q=perspective(c.total/count,c.state.toPlay,r.state.toPlay)
      counts.push(id,count)
      if (this.evaluation) {
        if (count>bestVisits || count===bestVisits && q>bestQ) {
          bestVisits=count; bestQ=q; best=id
        }
      } else {
        const w=count**power
        weight+=w
        if (this.rng()*weight<w) best=id
      }
    }
    return {action:best,counts}
  }
}

// Shape <= 1. Use a shape+1 draw followed by the usual power transform.
function gamma(shape,random) {
  const d=shape+2/3, c=1/Math.sqrt(9*d)
  for (;;) {
    const x=Math.sqrt(-2*Math.log(1-random()))*Math.cos(2*Math.PI*random())
    if (1+c*x<=0) continue
    const v=(1+c*x)**3
    if (Math.log(1-random())<.5*x*x+d*(1-v+Math.log(v))) {
      return d*v*(1-random())**(1/shape)
    }
  }
}
