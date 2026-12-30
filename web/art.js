import { POINTS, NEIGHBORS } from '../engine/index.js'

export const W = 740, H = 850
const cx = W / 2, cy = 415
const pitch = 50, rowHeight = pitch * Math.sqrt(3) / 2
export const xy = POINTS.map(p => [cx + p.x * pitch / 2, cy + p.y * rowHeight])
const corners = [0, 18, 22, 64, 110, 106, 120, 102, 98, 56, 10, 14]

function randomGenerator(seed) {
  return () => (seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0) / 4294967296
}

export function backdrop() {
  const rnd = randomGenerator(121)
  const c = document.createElement('canvas')
  c.width = c.height = 240
  const ctx = c.getContext('2d')
  const image = ctx.createImageData(240, 240)
  for (let i = 0; i < 240 * 240; i++) {
    const v = 104 + 39 * rnd() + 20 * rnd() + 10 * ((i + Math.floor(i / 240)) % 2)
    image.data.set([v, v, v, 255], i * 4)
  }
  ctx.putImageData(image, 0, 0)
  document.querySelector('#fabric').style.backgroundImage = 'url(' + c.toDataURL() + ')'
  let waves = ''
  for (let i = 0; i < 33; i++) {
    const a = i * 6
    waves += '<path d="M-20 ' + (585+a) + ' Q117 ' + (585+a*.6) + ' 188 ' + (762+a*.9) + ' T690 ' + (896+a) + '"/>'
    waves += '<path d="M1460 ' + (332-a) + ' Q1310 ' + (300-a*.5) + ' 1294 ' + (190-a*.74) + ' T1070 ' + (57-a) + '"/>'
  }
  document.querySelector('#ornament').innerHTML = '<g stroke="currentColor" fill="none" stroke-width=".8">' + waves + '</g>'
}

// A continuous maple surface. Layered fibers and long, uneven growth rings
// avoid seams at the joints of the six arms. Generated once per page load.
function grain(ctx, scale) {
  const layer = document.createElement('canvas')
  const w = layer.width = W * scale, h = layer.height = H * scale
  const g = layer.getContext('2d')
  const image = g.createImageData(w, h)
  const data = image.data, rnd = randomGenerator(2769)
  const fibers = Float32Array.from({ length: 8192 }, () => 2 * rnd() - 1)
  function noise(t) {
    t += 4096
    const n = Math.floor(t)
    return fibers[n & 8191] + (fibers[(n+1) & 8191] - fibers[n & 8191]) * (t - n)
  }
  for (let j = 0, k = 0; j < h; j++) {
    const y = j / scale
    const drift = 5 * Math.sin(y * .008)
    const edge = .019 * y
    for (let i = 0; i < w; i++, k += 4) {
      const x = i / scale
      const u = x + drift + y * .048 + 4.2 * Math.sin(y * .014 + x * .038) + 1.1 * Math.sin(y * .033 - x * .064)
      const v = u + 4 * noise(u*.032) + .65 * noise(u*.14)
      const ring = Math.pow(Math.abs(Math.cos(.185 * v)), 14)
      const grainValue = 7 * noise(u * .038) + 3.8 * noise(v * .21) + 4 * noise(u * .93)
        + 3.8 * noise(u * 2.6) - ring * 7 + (rnd() - .5) * 15 - edge
      data[k] = 238 + grainValue * .74
      data[k+1] = 192 + grainValue
      data[k+2] = 126 + grainValue * 1.22
      data[k+3] = 255
    }
  }
  g.putImageData(image, 0, 0)
  ctx.drawImage(layer, 0, 0, W, H)
}

function star(offset, shift = 0) {
  const k = 1 + offset / (rowHeight * 4)
  const points = corners.map(id => [cx + (xy[id][0]-cx)*k, cy + (xy[id][1]-cy)*k + shift])
  const path = new Path2D()
  points.forEach(([x,y], i) => {
    const d = (i % 2 ? 7 : Math.max(10, 13 + offset * .48)) / (pitch * 4 * k)
    const [px,py] = points[(i+11)%12], [nx,ny] = points[(i+1)%12]
    const a = x + (px-x)*d, b = y + (py-y)*d
    if (i === 0) path.moveTo(a,b)
    else path.lineTo(a,b)
    path.quadraticCurveTo(x,y,x+(nx-x)*d,y+(ny-y)*d)
  })
  path.closePath()
  return path
}

export function drawBoard(canvas) {
  const scale = 2
  canvas.width = W * scale
  canvas.height = H * scale
  const ctx = canvas.getContext('2d')
  ctx.scale(scale, scale)
  function fill(path, paint) {
    ctx.fillStyle = paint
    ctx.fill(path)
  }
  function stroke(path, paint, width) {
    ctx.strokeStyle = paint
    ctx.lineWidth = width
    ctx.stroke(path)
  }
  function gradient(x,y,x2,y2,colors) {
    const gr = ctx.createLinearGradient(x,y,x2,y2)
    colors.forEach((color, i) => gr.addColorStop(i/(colors.length-1), color))
    return gr
  }
  for (let shift = 11; shift >= 0; shift--) {
    const color = shift === 11 ? '#4b2714' : shift === 8 ? '#703817' : shift >= 6 ? '#935024' : '#a96332'
    fill(star(28, shift), color)
  }
  fill(star(28), gradient(180,0,550,790,['#fff0b4','#e8b36e','#8d4820']))
  ctx.save()
  ctx.clip(star(25))
  grain(ctx, scale)
  fill(star(25), gradient(0,0,400,800,['#fff3ba44','#fdf4c109','#93411116']))
  ctx.save()
  ctx.clip(star(15))
  const tint = ['#f0ad1a91','#b84130a8','#237966bb','#efa81691','#be4234ab','#207760b8']
  for (let i = 0; i < 6; i++) {
    ctx.save()
    ctx.translate(cx,cy)
    ctx.rotate(i*Math.PI/3)
    ctx.fillStyle = tint[i]
    ctx.fillRect(-160,-440,320,440 - 4.5 * rowHeight)
    ctx.restore()
  }
  ctx.restore()
  stroke(star(24.5), '#fff0b999', 2)
  stroke(star(17,1.4), '#fff2caa6', 1.7)
  stroke(star(17), '#73411da1', 1.5)
  stroke(star(14), '#87461c73', .85)
  ctx.restore()
  const grid = new Path2D()
  for (const [id, list] of NEIGHBORS.entries()) {
    for (const n of list) if (n>id) {
      grid.moveTo(...xy[id])
      grid.lineTo(...xy[n])
    }
  }
  ctx.save()
  ctx.translate(.45,1.25)
  stroke(grid,'#fff4bf77',1.65)
  ctx.restore()
  stroke(grid,'#663b20b8',1.75)
  function disc(x,y,r,color) {
    const path = new Path2D()
    path.arc(x,y,r,0,2*Math.PI)
    fill(path,color)
  }
  for (const [x,y] of xy) {
    disc(x,y+.55,16.3,gradient(x-5,y-16,x+6,y+16,['#a26933','#e6be82','#fff4c7']))
    disc(x,y,15.15,gradient(x,y-15,x,y+15,['#532d13','#b67c42','#dda96a']))
    const hollow = ctx.createRadialGradient(x+2,y+5,4,x,y,14.7)
    hollow.addColorStop(0,'#f3cf93')
    hollow.addColorStop(.58,'#edc488')
    hollow.addColorStop(.87,'#dba767')
    hollow.addColorStop(1,'#b5773e')
    disc(x,y+.85,14.12,hollow)
    disc(x,y,14.45,gradient(x-4,y-14,x+3,y+15,['#52270077','#73390512','#ffd39209','#ffefad41']))
  }
}
