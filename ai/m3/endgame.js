import { PASS, play, reward } from '../../engine/index.js'

// Optional inference rule. Only a proven immediate win, never a static
// estimate, can replace the neural search. Keep raw league games intact.
export function winningPass(s) {
  if (s.terminal || s.chain || s.passStreak!==1) return null
  const end=play(s,PASS)
  return end.terminal==='passes' && reward(end,s.toPlay)===1 ? PASS : null
}
