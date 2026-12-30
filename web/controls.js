const paths = {
  chip: '<rect x="5" y="5" width="14" height="14" rx="2"/><path d="M9 9h6v6H9zM9 2v3m6-3v3M9 19v3m6-3v3M2 9h3m-3 6h3M19 9h3m-3 6h3"/>',
  sparkle: '<path d="m10 4 2.1 6.9L19 13l-6.9 2.1L10 22l-2.1-6.9L1 13l6.9-2.1L10 4ZM19 2v6m-3-3h6"/>',
  play: '<path d="m6 4 13 8-13 8z"/>',
  pause: '<path d="M8 5v14M16 5v14" stroke-width="3.6"/>',
  one: '<path d="m4 5 10 7L4 19zM19 5v14"/>',
  eye: '<path d="M2 12q10-15 20 0-10 15-20 0"/><circle cx="12" cy="12" r="3"/>',
  info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v5m0-9v.4"/>',
  coords: '<path d="M10 3 6 21M18 3l-4 18M4 9h17M3 15h17"/>',
  users: '<circle cx="9" cy="8" r="3.4"/><path d="M2 20v-1a6 5 0 0 1 6-5h2a6 5 0 0 1 6 5v1m0-15a3.3 3.3 0 0 1 0 6.4M18 14a5 5 0 0 1 4 5v1"/>',
  sound: '<path d="M11 4 5.5 9H2.8v6h2.7l5.5 5zM15 8a5.5 5.5 0 0 1 0 8M18 5a10 10 0 0 1 0 14"/>',
  mute: '<path d="M11 4 5.5 9H2.8v6h2.7l5.5 5zM16 9l6 6m-6 0 6-6"/>',
  book: '<path d="M12 6C9 4 5 4 2 5v14c3-1 7-1 10 1 3-2 7-2 10-1V5c-3-1-7-1-10 1Zm0 0v14"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  flag: '<path d="M5 21V4m0 0c5-5 9 5 15 0v10c-6 5-10-5-15 0"/>',
  undo: '<path d="M8.5 4 3 9.5 8.5 15M3 9.5h11a6 6 0 1 1 0 12h-3"/>',
  pass: '<path d="m5 5 10 7-10 7zM19 5v14"/>',
  check: '<path d="m4 12 5 5L20 6"/>',
  x: '<path d="m6 6 12 12M18 6 6 18"/>',
  scroll: '<path d="M17 3H6a3 3 0 0 0-3 3v12a2.7 2.7 0 0 0 2.75 3H18M8 17v1.5A2.5 2.5 0 0 1 5.5 21m2.5-4h13v1a3 3 0 0 1-6 0M18 17V6a3 3 0 0 1 3-3h-4M8 8h5M8 12h5"/>',
  upload: '<path d="M12 15V3m-5 5 5-5 5 5M4 14v5a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-5"/>',
  download: '<path d="M12 3v12m-5-5 5 5 5-5M4 14v5a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-5"/>',
  left:'<path d="m15 5-7 7 7 7"/>',
  right:'<path d="m9 5 7 7-7 7"/>',
  first:'<path d="M5 5v14M18 5l-7 7 7 7"/>',
  last:'<path d="M19 5v14M6 5l7 7-7 7"/>'
}

export function icon(name) {
  return '<svg viewBox="0 0 24 24" class="icon" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">' + paths[name] + '</svg>'
}

export function initControls() {
  for (const node of document.querySelectorAll('[data-icon]')) node.outerHTML = icon(node.dataset.icon)
  document.getElementById('close').onclick = () => document.getElementById('popup').close()
}

let toastTimer
export function hideToast() {
  clearTimeout(toastTimer)
  document.getElementById('toast').hidden = true
}
export function toast(message, duration = 2100) {
  const t = document.getElementById('toast')
  t.textContent = message
  t.hidden = false
  clearTimeout(toastTimer)
  toastTimer = setTimeout(() => { t.hidden = true }, duration)
}

export function dialog(title, body, confirmText = '知道了', onConfirm, cancelText = '取消', wide = false) {
  hideToast()
  const pop = document.getElementById('popup')
  pop.classList.toggle('wide', wide)
  document.getElementById('dialog-title').textContent = title
  document.getElementById('dialog-body').innerHTML = body
  const buttons = document.getElementById('dialog-buttons')
  buttons.replaceChildren()
  function add(text, css, run) {
    const button = document.createElement('button')
    button.className = css
    button.textContent = text
    button.onclick = run
    buttons.append(button)
  }
  if (onConfirm && cancelText) add(cancelText, 'outline', () => pop.close())
  add(confirmText, 'primary', () => {
    if (onConfirm && onConfirm() === false) return
    pop.close()
  })
  pop.showModal()
  pop.scrollTop = 0
  document.getElementById('dialog-body').scrollTop = 0
}

let audio
export function clickSound(type, capture = false) {
  try {
    audio ||= new AudioContext()
    if (audio.state === 'suspended') audio.resume().catch(() => {})
    const t = audio.currentTime
    const tone = (at, freq, duration, amp) => {
      const osc = audio.createOscillator(), gain = audio.createGain()
      osc.frequency.setValueAtTime(freq, at)
      osc.frequency.exponentialRampToValueAtTime(freq * .74, at + duration)
      gain.gain.setValueAtTime(.0001, at)
      gain.gain.linearRampToValueAtTime(amp, at + .002)
      gain.gain.exponentialRampToValueAtTime(.0001, at + duration)
      osc.connect(gain).connect(audio.destination)
      osc.start(at)
      osc.stop(at + duration)
    }
    const f = type === 'jump' ? 610 : type === 'pass' ? 315 : 475
    tone(t,f,.095,.13)
    tone(t,f * 2.37,.04,.058)
    tone(t,f * 3.12,.018,.03)
    if (capture) {
      tone(t+.1,690,.10,.09)
      tone(t+.17,896,.16,.06)
    }
  } catch { /* A browser without Web Audio can still run the match. */ }
}
