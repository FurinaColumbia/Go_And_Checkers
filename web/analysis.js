import { BLACK, WHITE, POINTS, score } from '../engine/index.js'
import { review } from '../engine/settlement.js'
import { pointName, sideName, stone } from './board.js'

const airIcon = '<circle cx="10" cy="10" r="4"/><path d="M10 1v2m0 14v2M2.2 5.5l1.8 1m12 7 1.8 1m0-9-1.8 1m-12 7-1.8 1"/>'
const scoreIcon = '<path d="M7 2H3v4m10-4h4v4M3 14v4h4m10-4v4h-4"/><rect x="7" y="7" width="6" height="6" rx="1"/>'
function toggle(id, name, title, icon) {
  return '<button type="button" class="small outline" aria-pressed="false" aria-controls="analysis-detail holes" id="analysis-' +
    id + '" title="' + title + '"><svg aria-hidden="true" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round">' +
    icon + '</svg>' + name + '</button>'
}

// Use a real stone near the centre, even for concave or hollow groups.
function representative(members) {
  if (members.length === 1) return members[0]
  let x = 0, y = 0
  for (const i of members) { x += POINTS[i].x; y += POINTS[i].y }
  x /= members.length
  y /= members.length
  const dist = i => (POINTS[i].x - x) ** 2 + 3 * (POINTS[i].y - y) ** 2
  return members.reduce((a,b) => dist(b) < dist(a) ? b : a)
}

function airSummary(danger, selected, group, removed) {
  const status = group
    ? pointName(selected) + ' · ' + sideName(group.color) + ' ' + group.members.length + ' 子，共 ' + group.liberties.length + ' 气'
    : '每组标一次气数'
  return '<div class="air-summary"><div class="atari"><span><i>1</i>气打吃</span>' +
    '<span>' + stone(BLACK) + '黑 ' + danger[BLACK] + ' 组</span><span>' + stone(WHITE) + '白 ' + danger[WHITE] + ' 组</span></div>' +
    '<div>' + status + '</div><div class="analysis-note">' + (removed ? '原盘气数，红叉为结算死子' :
      group ? '金圈标出整组的气' : '点棋子查看整组的气') + '</div></div>'
}

function scoreSummary(s, area, detail, resigned, assessment) {
  const ended = !!s.terminal && !resigned
  const heading = resigned ? '认输时盘面' : ended ? '终局计分' : s.chain ? '连跳中试算' : '盘面试算'
  const lead = area.winner ? sideName(area.winner) + '领先 ' + area.margin + ' 分' : '平分'
  const row = (c, name) => '<tr><th scope="row">' + stone(c) + name + '</th><td>' + area.stones[c] +
    '</td><td>' + area.territory[c] + '</td><td>' + area.total[c] + '</td></tr>'
  let note = ''
  if (detail?.remove.length) {
    const before = detail.before.total
    note = '原盘黑 ' + before[BLACK] + '、白 ' + before[WHITE] + '。移除红叉标出的 ' + detail.remove.length + ' 子后重新点目。'
  } else if (detail?.contested) note = '双方均有必死棋群，按原盘计分。'
  else if (detail?.groups.some(g => g.status === 'unknown')) note = '未能判定的棋群保留。'
  else if (resigned) {
    note = sideName(resigned) + '认输，盘面分仅供参考。'
    if (assessment) note += '<br>网络值 ' + assessment.value.toFixed(3) + ' · 搜索值 ' + assessment.chosen.toFixed(3)
  } else if (ended && !detail) note = '经典规则按原盘计分。'
  else if (!ended && Boolean(area.stones[BLACK]) !== Boolean(area.stones[WHITE])) note = '场上仅一方有子，全部空地暂归该方。'
  return '<div class="area-summary"><div class="area-head"><span>' + heading + '</span><strong>' + lead + '</strong></div>' +
    '<table aria-label="存子加独占空地等于面积分"><thead><tr><th scope="col">棋方</th><th scope="col">存子</th>' +
    '<th scope="col">目数</th><th scope="col">面积分</th></tr></thead><tbody>' +
    row(BLACK,'黑') + row(WHITE,'白') + '</tbody></table>' +
    '<div class="area-key"><span>独占空地</span><span>中立 ' + area.neutral + '</span></div>' +
    '<div class="analysis-note">目数是空地，已计入面积。</div></div>' +
    (note ? '<div class="area-note">' + note + '</div>' : '')
}

export function initAnalysis(board) {
  const tools = document.getElementById('analysis-tools')
  const panel = document.getElementById('analysis-detail')
  panel.hidden = true
  tools.innerHTML = toggle('liberties','看气','显示棋群气数和打吃，选中棋子查看所有实气',airIcon) +
    toggle('score','点目','标出占地，按当前盘面计算目数与面积分',scoreIcon)
  const airButton = document.getElementById('analysis-liberties')
  const areaButton = document.getElementById('analysis-score')
  let showAir = false, showArea = false, previous = ''
  let state, match
  airButton.onclick = () => {
    showAir = !showAir
    airButton.setAttribute('aria-pressed',String(showAir))
    paint()
  }
  areaButton.onclick = () => {
    showArea = !showArea
    areaButton.setAttribute('aria-pressed',String(showArea))
    paint()
  }

  function paint() {
    const s = state
    const selected = board.selected
    const group = showAir && board.groups.get(selected)
    const liberties = new Set(group?.liberties)
    const badges = new Map(), danger = [0,0,0]
    if (showAir) {
      for (const g of new Set(board.groups.values())) {
        badges.set(g === group ? selected : representative(g.members), g.liberties.length)
        if (g.liberties.length === 1) danger[g.color]++
      }
    }

    // A replay frame or an unfinished jump must never inherit a future verdict.
    const resigned = s.terminal === 'resign' ? match.resigned : 0
    const detail = !s.chain && s.terminal && !resigned && match.rules === 'rescue'
      ? board.result?.detail ?? review(s) : null
    const removed = new Set(detail?.remove)
    const area = detail?.after ?? (showArea ? board.result ?? score(s.board) : null)
    for (const [i, node] of board.nodes.entries()) {
      const g = board.groups.get(i)
      let label = board.labels[i]
      const urgent = showAir && g?.liberties.length === 1
      node.toggleAttribute('data-atari',urgent)
      node.toggleAttribute('data-group',!!group && g === group)
      if (g) {
        const piece = node.firstElementChild
        if (badges.has(i)) piece.dataset.air = badges.get(i)
        else delete piece.dataset.air
        if (urgent) label += ' · 打吃'
        if (removed.has(i)) {
          node.dataset.owner = area.owner[i]
          label += ' · 结算死子，移除后为' + (area.owner[i] ? sideName(area.owner[i]) + '空地' : '中立空位')
        }
      } else {
        if (!board.result) {
          // Walk/jump indicators always take priority over a preview square.
          if (showArea && !node.dataset.mark && !node.classList.contains('liberty')) node.dataset.owner = area.owner[i]
          else delete node.dataset.owner
          if (showArea) label += ' · ' + (area.owner[i] ? sideName(area.owner[i]) + '空地' : '中立空位')
        }
        if (liberties.has(i)) label += ' · 所选棋群的气'
      }
      node.toggleAttribute('data-dead',removed.has(i))
      node.toggleAttribute('data-liberty',liberties.has(i))
      if (node.title !== label) {
        node.title = label
        node.setAttribute('aria-label',label)
      }
    }
    const summary = (showAir ? airSummary(danger,selected,group,removed.size) : '') +
      (showArea ? scoreSummary(s,area,detail,resigned,match.assessment) : '')
    if (previous !== summary) {
      panel.hidden = !summary
      panel.innerHTML = previous = summary
    }
  }
  return (s,m) => {
    state = s
    match = m
    paint()
  }
}
