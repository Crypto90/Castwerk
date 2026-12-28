import { useEffect, useState } from 'react'
import { useStore } from './store'

/** What a sheet is about. `now` looks it up again, because somebody else can remove it, or take away the role for it, at any moment.
 *  The sheet then closes and `why` is the reason. Without one Shell has said it already, see useLosses. */
export function useOpened<T>(now: (opened: T) => T | undefined, why: (opened: T) => string | false): [T | undefined, (item?: T) => void] {
  const { say } = useStore()
  const [opened, open] = useState<T>()
  const shown = opened && now(opened)
  useEffect(() => {
    if (!opened || shown) return
    open(undefined)
    const reason = why(opened)
    if (reason) say(reason, true)
  })
  return [shown, open]
}
