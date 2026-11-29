import { useEffect, useRef } from 'react'

/** A deferred editor blur must never close triggers after its composer unmounts. */
export function useBlurCloseTimer() {
  const timer = useRef<number | null>(null)

  useEffect(
    () => () => {
      if (timer.current !== null) {
        window.clearTimeout(timer.current)
      }
    },
    []
  )

  return timer
}
