import { useEffect, useState } from 'react'

import { fetchLiveness } from '../api/health'

type HealthState = 'checking' | 'ok' | 'down'

const LABELS: Record<HealthState, string> = {
  checking: 'جارٍ التحقق من الخادم…',
  ok: 'الخادم متصل',
  down: 'الخادم غير متصل',
}

export function HealthIndicator() {
  const [state, setState] = useState<HealthState>('checking')

  useEffect(() => {
    const controller = new AbortController()
    let active = true

    void fetchLiveness(controller.signal).then((isLive) => {
      if (active) {
        setState(isLive ? 'ok' : 'down')
      }
    })

    return () => {
      active = false
      controller.abort()
    }
  }, [])

  return (
    <p className={`status status--${state}`} role="status" data-state={state}>
      <span className="status__dot" aria-hidden="true" />
      {LABELS[state]}
    </p>
  )
}
