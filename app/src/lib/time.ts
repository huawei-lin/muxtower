/** "now", "4m", "2h", "3d", "5w": how long ago `iso` was, short enough for a list row. */
export function ago(iso: string | null | undefined, now = Date.now()): string {
  if (!iso) return ''
  const minutes = Math.floor((now - Date.parse(iso)) / 60_000)
  if (!(minutes >= 1)) return 'now'
  if (minutes < 60) return `${minutes}m`
  if (minutes < 48 * 60) return `${Math.floor(minutes / 60)}h`
  if (minutes < 14 * 1440) return `${Math.floor(minutes / 1440)}d`
  return `${Math.floor(minutes / 10080)}w`
}

/** Time left, short for the chip ("2h10m", "42m", "2d") or long ("2h 10m", "2d 4h"). */
export function timeLeft(until: number, now: number, long = false) {
  const minutes = Math.max(0, Math.round((until - now) / 60_000))
  const d = Math.floor(minutes / 1440)
  const h = Math.floor((minutes % 1440) / 60)
  const m = minutes % 60
  if (d) return long && h ? `${d}d ${h}h` : `${d}d`
  if (h) return long ? `${h}h ${String(m).padStart(2, '0')}m` : `${h}h${String(m).padStart(2, '0')}m`
  return `${m}m`
}

/** A reset's exact time, in this device's zone: "14:10" today, "tomorrow 09:00", "Fri 09:00" within the
 *  week, else "Dec 3, 09:00". */
export function clockAt(when: number, now: number) {
  const time = new Date(when).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' })
  const days = Math.round((new Date(when).setHours(0, 0, 0, 0) - new Date(now).setHours(0, 0, 0, 0)) / 86_400_000)
  if (days <= 0) return time
  if (days === 1) return `tomorrow ${time}`
  if (days < 7) return `${new Date(when).toLocaleDateString('en-GB', { weekday: 'short' })} ${time}`
  return `${new Date(when).toLocaleDateString('en-US', { month: 'short', day: 'numeric' })}, ${time}`
}
