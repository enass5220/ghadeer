/** Browser notifications for confirmed floods (free Notification API, no push server). */

export const notifySupported = () => typeof window !== 'undefined' && 'Notification' in window

/** Ask once from a tap; true when notifications may be shown. */
export async function enableNotifications(): Promise<boolean> {
  if (!notifySupported()) return false
  if (Notification.permission === 'granted') return true
  return (await Notification.requestPermission()) === 'granted'
}

/**
 * Show a notification while the app is open or in the background. Through the service
 * worker where there is one (Android Chrome allows no other way), else directly.
 * shortcut: no Web Push, so nothing arrives while the app is fully closed; add a push
 * service (VAPID + subscriptions table) if drivers need that.
 */
export async function notify(title: string, body: string, tag: string): Promise<void> {
  if (!notifySupported() || Notification.permission !== 'granted') return
  const options = { body, tag, icon: '/icon.svg' }
  try {
    const reg = await navigator.serviceWorker?.getRegistration()
    if (reg) return await reg.showNotification(title, options)
    new Notification(title, options)
  } catch {
    // a notification is a bonus: the in-app pop-up and voice alert still run
  }
}
