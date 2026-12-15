import type { DataState } from '../ports/usePort'
import { NotAvailable } from './NotAvailable'

interface LoadStatusProps<T> {
  readonly data: DataState<T>
  /** What is being loaded, for the "not available yet" and error messages. */
  readonly what: string
}

/** The loading, not-available, and error states shared by the screens built on a port. */
export function LoadStatus<T>({ data, what }: LoadStatusProps<T>) {
  if (data.state === 'loading') {
    return (
      <p className="muted" role="status">
        جارٍ التحميل…
      </p>
    )
  }
  if (data.state === 'unavailable') {
    return <NotAvailable what={what} />
  }
  if (data.state === 'error') {
    return (
      <p className="problem" role="alert">
        تعذّر تحميل {what}.
      </p>
    )
  }
  return null
}
