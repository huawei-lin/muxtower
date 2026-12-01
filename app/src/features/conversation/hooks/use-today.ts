import { useEffect, useState } from 'react'

/** Today's date in this device's zone (`toDateString`), moving on at midnight: what "Today" and
 *  "Yesterday" are said against. */
export function useToday() {
  const [today, setToday] = useState(() => new Date().toDateString())
  useEffect(() => {
    const midnight = new Date(today)
    midnight.setDate(midnight.getDate() + 1)
    const timer = setTimeout(() => setToday(new Date().toDateString()), Math.max(1000, midnight.getTime() - Date.now() + 1000))
    return () => clearTimeout(timer)
  }, [today])
  return today
}
