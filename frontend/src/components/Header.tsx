import type { ReactNode } from 'react'

import { HealthIndicator } from './HealthIndicator'

/** The top bar of the signed-in shell: who is signed in, their cities, logout, server status. */
export function Header({ children }: { readonly children: ReactNode }) {
  return (
    <header className="topbar">
      <h1 className="visually-hidden">مساعد عقود الإيجار</h1>
      {children}
      <HealthIndicator />
    </header>
  )
}
