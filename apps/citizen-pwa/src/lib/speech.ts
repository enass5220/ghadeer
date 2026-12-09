/** Hands-free alerts via the browser's built-in Web Speech API (free, works offline). */
import { getLang } from './i18n'

export const speechSupported = () => typeof window !== 'undefined' && 'speechSynthesis' in window

export function speak(text: string): void {
  if (!speechSupported()) return
  const u = new SpeechSynthesisUtterance(text)
  u.lang = getLang() === 'ar' ? 'ar' : 'en-US'
  // Some browsers ignore lang without a matching voice: pick one when installed.
  const voice = window.speechSynthesis.getVoices().find((v) => v.lang.toLowerCase().startsWith(getLang()))
  if (voice) u.voice = voice
  u.rate = 1
  u.volume = 1
  window.speechSynthesis.cancel()
  window.speechSynthesis.speak(u)
}

/**
 * iOS Safari only plays speech started from a user gesture once; after that, timed
 * announcements work. Call this from the first tap.
 */
export function unlockSpeech(): void {
  if (!speechSupported()) return
  const u = new SpeechSynthesisUtterance('')
  u.volume = 0
  window.speechSynthesis.speak(u)
}
