import { HealthIndicator } from './HealthIndicator'

export function Header() {
  return (
    <header className="header">
      <h1 className="header__title">مساعد عقود الإيجار</h1>
      <HealthIndicator />
    </header>
  )
}
