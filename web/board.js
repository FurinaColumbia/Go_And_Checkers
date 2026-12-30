import { POINTS, groupAt, BLACK, JUMPS, STEPS, ACTIONS, illegalReason } from '../engine/index.js'
import { W, H, xy, drawBoard } from './art.js'

const byId = s => document.getElementById(s)
const pos = i => 'left:' + (xy[i][0] / W * 100) + '%;top:' + (xy[i][1] / H * 100) + '%'
export const sideName = color => color === BLACK ? '黑方' : '白方'
export const stoneClass = color => color === BLACK ? 'black' : 'white'
export const pointName = id => POINTS[id].name
export const pathName = list => list.map(pointName).join(' → ')
export const stone = (color, extra='') => '<span aria-hidden="true" class="stone ' + stoneClass(color) + ' ' + extra + '"></span>'

function tracePath(path) {
  if (path.length < 2) return ''
  const coords = path.map(i => xy[i].join(',')).join(' ')
  const route = '<polyline points="' + coords + '" fill="none" stroke="#fff5c6" stroke-width="6" stroke-linecap="round" stroke-linejoin="round"/>' +
    '<polyline points="' + coords + '" fill="none" stroke="#1a6a59" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/>'
  return route + path.slice(0,-1).map(i => '<circle cx="' + xy[i][0] + '" cy="' + xy[i][1] + '" r="5.7" stroke="#fff4bf" stroke-width="2" fill="#176355"/>').join('')
}

export class Board {
  constructor(choose) {
    drawBoard(byId('wood'))
    const wrap = byId('holes')
    this.nodes = POINTS.map(({ id }) => {
      const b = document.createElement('button')
      b.className = 'hole'
      b.style.cssText = pos(id)
      b.dataset.id = id
      b.dataset.name = pointName(id)
      b.tabIndex = id === 60 ? 0 : -1
      b.addEventListener('click', () => choose(id))
      b.addEventListener('focus', () => {
        const current = wrap.querySelector('[tabindex="0"]')
        if (current) current.tabIndex = -1
        b.tabIndex = 0
      })
      b.addEventListener('keydown', e => {
        const directions = { ArrowUp:[0,-1], ArrowDown:[0,1], ArrowLeft:[-1,0], ArrowRight:[1,0] }
        const d = directions[e.key]
        if (!Array.isArray(d)) return
        e.preventDefault()
        const src = POINTS[id]
        const candidates = POINTS.filter(p => d[0] ? p.y === src.y && (p.x-src.x)*d[0]>0 : p.y === src.y+d[1])
        const dist = p => Math.abs(p.x-src.x)
        const nearest = candidates.sort((a,b) => dist(a)-dist(b))[0]
        if (nearest) this.nodes[nearest.id].focus({preventScroll:true})
      })
      wrap.append(b)
      return b
    })
  }
  render(s, selected, review, result, animate) {
    const seen = new Map()
    const legal = new Map()
    const inspecting = selected !== null && s.board[selected] !== s.toPlay
    const liberty = new Set()
    if (selected !== null) {
      if (inspecting || review || result) {
        for (const p of groupAt(s.board, selected).liberties) liberty.add(p)
      } else {
        for (const id of [...STEPS[selected], ...JUMPS[selected]]) {
          if (!illegalReason(s, id)) legal.set(ACTIONS[id].to, ACTIONS[id].type)
        }
      }
    }
    const path = s.chain ?? s.last?.path ?? []
    const dest = path.at(-1)
    const showTrace = !result && (s.chain || selected === null)
    byId('traces').innerHTML = showTrace ? tracePath(path) : ''
    for (const [i, node] of this.nodes.entries()) {
      const color=s.board[i]
      node.className = 'hole'
      delete node.dataset.mark
      delete node.dataset.owner
      let label = pointName(i), contents = ''
      if (color) {
        let info = seen.get(i)
        if (!info) {
          info = groupAt(s.board,i)
          for (const m of info.members) seen.set(m,info)
        }
        contents = stone(color, 'on-board' + (animate && i === dest ? ' arrival' : ''))
        label += ' · ' + sideName(color) + ' · ' + info.liberties.length + ' 气'
        if (selected === i) {
          node.classList.add('selected')
          label += ' · 已选中'
        } else if (dest === i && !result && !s.chain) node.classList.add('latest')
        if (color !== BLACK) node.classList.add('light')
      } else if (result) {
        node.dataset.owner = result.owner[i]
        label += ' · ' + (result.owner[i] ? sideName(result.owner[i]) + '空地' : '中立')
      } else if (liberty.has(i)) {
        node.classList.add('liberty')
        label += ' · 气'
      } else if (legal.has(i)) {
        node.dataset.mark = legal.get(i)
        label += legal.get(i) === 'jump' ? ' · 可跳' : ' · 可走'
      } else if (selected === null && !review) {
        const forbidden = illegalReason(s, i)
        if (!forbidden) contents = stone(s.toPlay,'ghost')
        label += forbidden ? ' · 不可落子' : ' · 空位'
      }
      if (node.innerHTML !== contents) node.innerHTML = contents
      node.setAttribute('aria-label',label)
      node.title = label
    }
    if (animate && path.length > 1 && !matchMedia('(prefers-reduced-motion: reduce)').matches) {
      const piece = this.nodes[dest].querySelector('.on-board')
      const [x1,y1] = xy[path.at(-2)], [x2,y2] = xy[dest]
      const dx = (x1-x2) * 100 / 41, dy = (y1-y2) * 100 / 41
      const jump = !!s.chain || s.last?.type === 'jump'
      const shift = (x, y) => 'translate(' + x + '%, ' + y + '%)'
      piece.classList.remove('arrival')
      piece.parentElement.style.zIndex = '4'
      const effect = piece.animate([
        {transform:shift(dx,dy)},
        {transform:shift(dx/2,dy/2-(jump?36:3)) + (jump?' scale(1.15)':' scale(1.03)')},
        {transform:'none'}
      ], {duration:jump?245:155, easing:'ease-in-out'})
      const parent = piece.parentElement
      effect.onfinish = effect.oncancel = () => { parent.style.zIndex = '' }
    }
    if (animate && !s.chain && s.last?.captured.length) {
      for (const i of s.last.captured) {
        const echo = document.createElement('span')
        echo.className = 'echo'
        echo.style.cssText = pos(i)
        echo.innerHTML = stone(s.toPlay)
        byId('motion').append(echo)
        setTimeout(() => echo.remove(), 390)
      }
    }
    return legal
  }
}
