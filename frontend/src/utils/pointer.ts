import { useEffect, useState } from 'react'

const COARSE = '(pointer: coarse)'

function query(): MediaQueryList | null {
  // Not every environment has matchMedia (the unit tests' DOM has none): then the pointer is fine.
  return typeof window.matchMedia === 'function' ? window.matchMedia(COARSE) : null
}

/** Whether the main pointer is a finger (a touch device), following changes while mounted. */
export function useCoarsePointer(): boolean {
  const [coarse, setCoarse] = useState(() => query()?.matches ?? false)
  useEffect(() => {
    const media = query()
    if (media === null) {
      return
    }
    const onChange = (event: MediaQueryListEvent) => {
      setCoarse(event.matches)
    }
    media.addEventListener('change', onChange)
    return () => {
      media.removeEventListener('change', onChange)
    }
  }, [])
  return coarse
}
