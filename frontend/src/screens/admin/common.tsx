// Shared pieces of the admin screens: loading through the admin port, the messages for refused
// requests, and the confirmation step for actions that take something away.
import { useCallback, useEffect, useId, useLayoutEffect, useRef, useState } from 'react'

import type { ApiResult } from '../../api/client'
import { MockBadge } from '../../components/MockBadge'
import { loadAdminPort, type AdminPort } from '../../ports/admin'

export type AdminData<T> =
  | { readonly state: 'loading' }
  | { readonly state: 'ready'; readonly port: AdminPort; readonly data: T }
  /** 403 or 404: one neutral view; the reason is not shown. */
  | { readonly state: 'denied' }
  | { readonly state: 'limited' }
  | { readonly state: 'error'; readonly requestId: string | null }

type Failure = Exclude<ApiResult<unknown>, { kind: 'ok' }>

/**
 * Loads one piece of data through the admin port. `read` must be stable (a module-level
 * function). `reload()` fetches again, for example after a change succeeded. A 401 ends the
 * session: the shell then shows the login screen.
 */
export function useAdminData<T>(
  read: (port: AdminPort, signal: AbortSignal) => Promise<ApiResult<T>>,
  onSessionEnded: () => void,
): { readonly data: AdminData<T>; readonly reload: () => void } {
  const [data, setData] = useState<AdminData<T>>({ state: 'loading' })
  const [round, setRound] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    const { signal } = controller
    // A function, so each check reads the flag again after an await.
    const stopped = (): boolean => signal.aborted
    void (async () => {
      const port = await loadAdminPort().catch(() => null)
      if (stopped()) {
        return
      }
      if (port === null) {
        setData({ state: 'error', requestId: null })
        return
      }
      const result = await read(port, signal)
      if (stopped()) {
        return
      }
      if (result.kind === 'ok') {
        setData({ state: 'ready', port, data: result.data })
      } else if (result.kind === 'unauthorized') {
        onSessionEnded()
      } else if (result.kind === 'forbidden' || result.kind === 'notFound') {
        setData({ state: 'denied' })
      } else if (result.kind === 'limited') {
        setData({ state: 'limited' })
      } else {
        setData({
          state: 'error',
          requestId: result.kind === 'error' ? (result.requestId ?? null) : null,
        })
      }
    })()
    return () => {
      controller.abort()
    }
  }, [read, onSessionEnded, round])

  // Back to loading at once: no form stays usable with the data from before the change.
  const reload = useCallback(() => {
    setData({ state: 'loading' })
    setRound((count) => count + 1)
  }, [])
  return { data, reload }
}

/** The loading, refused, and error states of an admin list. Nothing for `ready`. */
export function AdminLoadStatus<T>({ data, what }: { data: AdminData<T>; what: string }) {
  switch (data.state) {
    case 'loading':
      return (
        <p className="muted" role="status">
          جارٍ التحميل…
        </p>
      )
    case 'denied':
      return (
        <p className="problem" role="alert">
          لا تملك صلاحية عرض {what}.
        </p>
      )
    case 'limited':
      return (
        <p className="problem" role="alert">
          حاولت كثيرًا، انتظر قليلًا ثم أعد المحاولة.
        </p>
      )
    case 'error':
      return (
        <div className="problem" role="alert">
          <p>تعذّر تحميل {what}.</p>
          {data.requestId !== null && (
            <p>
              رقم الطلب: <code dir="ltr">{data.requestId}</code>
            </p>
          )}
        </div>
      )
    case 'ready':
      return null
  }
}

export function SampleBadge({ data, label }: { data: AdminData<unknown>; label: string }) {
  return data.state === 'ready' && data.port.mock ? <MockBadge label={label} /> : null
}

export interface FailureTexts {
  /** 403: no permission, or a change to one's own account. */
  readonly forbidden?: string
  /** 409. The server body names nothing; neither does this text. */
  readonly conflict?: string
  /** 422. Never repeats what was typed. */
  readonly invalid?: string
  /** 404: the object is gone or out of reach. */
  readonly notFound?: string
}

/** The message for a refused change. A 401 is handled by the caller (it ends the session). */
export function failureText(result: Failure, texts: FailureTexts = {}): string {
  switch (result.kind) {
    case 'forbidden':
      return texts.forbidden ?? 'لا تملك صلاحية تنفيذ هذا الإجراء.'
    case 'notFound':
      return texts.notFound ?? 'العنصر غير موجود أو لا تملك صلاحية الوصول إليه.'
    case 'conflict':
      return texts.conflict ?? 'تعارض التغيير مع بيانات موجودة.'
    case 'invalid':
      return texts.invalid ?? 'القيمة المدخلة غير صالحة.'
    case 'limited':
      return 'حاولت كثيرًا، انتظر قليلًا ثم أعد المحاولة.'
    case 'unauthorized':
    case 'error':
      return 'تعذّر تنفيذ الإجراء. حاول مرة أخرى.'
  }
}

/**
 * The outcome of a change. A change reloads the list, which removes the row and the button that
 * had focus, so focus moves here instead of falling to the page: a keyboard user continues from
 * the message, and a screen reader reads it. `round` changes with every outcome.
 */
export function DoneNotice({ message, round }: { message: string | null; round: number }) {
  const ref = useRef<HTMLParagraphElement>(null)
  // A layout effect: focus moves in the same commit that removes the button that had it, so it
  // never rests on the page in between (a passive effect runs in a later task; a test, or a
  // keyboard user, could meet focus on <body> there).
  useLayoutEffect(() => {
    if (round > 0) {
      ref.current?.focus()
    }
  }, [round])
  if (message === null) {
    return null
  }
  return (
    <p ref={ref} className="notice" role="status" tabIndex={-1}>
      {message}
    </p>
  )
}

interface ConfirmStepProps {
  readonly question: string
  readonly confirmLabel: string
  readonly onConfirm: () => void
  readonly onCancel: () => void
}

/**
 * Returns focus to the button that opened a confirmation step or an edit form, once the row is
 * back in its idle state (the button is rendered again, so focus would otherwise fall to the
 * page). `remember` is called by the opening button's click handler.
 */
export function useFocusReturn<E extends HTMLElement>(idle: boolean) {
  const container = useRef<E>(null)
  const opener = useRef<string | null>(null)
  // In the commit that renders the idle row again (see DoneNotice for why not a passive effect).
  useLayoutEffect(() => {
    if (!idle || opener.current === null) {
      return
    }
    const label = opener.current
    opener.current = null
    const buttons = container.current?.querySelectorAll<HTMLElement>('button[aria-label]') ?? []
    for (const button of buttons) {
      if (button.getAttribute('aria-label') === label) {
        button.focus()
        return
      }
    }
  }, [idle])
  const remember = useCallback((event: { currentTarget: HTMLElement }) => {
    opener.current = event.currentTarget.getAttribute('aria-label')
  }, [])
  /** Focus goes elsewhere (a dialog outside the row): do not move it back on the next idle. */
  const forget = useCallback(() => {
    opener.current = null
  }, [])
  return { container, remember, forget }
}

/**
 * Asks before an action that takes something away (deactivating a user or a city). Focus moves
 * to the confirm button and stays inside the step (Tab and Shift+Tab cycle); Escape cancels.
 */
export function ConfirmStep({ question, confirmLabel, onConfirm, onCancel }: ConfirmStepProps) {
  const questionId = useId()
  const confirmRef = useRef<HTMLButtonElement>(null)
  // In the commit that shows the step, so focus never rests on the removed opener.
  useLayoutEffect(() => {
    confirmRef.current?.focus()
  }, [])
  return (
    <div
      className="confirm"
      role="alertdialog"
      aria-labelledby={questionId}
      onKeyDown={(event) => {
        if (event.key === 'Escape') {
          event.preventDefault()
          onCancel()
          return
        }
        if (event.key === 'Tab') {
          const buttons = [...event.currentTarget.querySelectorAll('button')]
          const first = buttons[0]
          const last = buttons[buttons.length - 1]
          if (event.shiftKey && document.activeElement === first) {
            event.preventDefault()
            last?.focus()
          } else if (!event.shiftKey && document.activeElement === last) {
            event.preventDefault()
            first?.focus()
          }
        }
      }}
    >
      <p id={questionId}>{question}</p>
      <div className="row-actions">
        <button ref={confirmRef} type="button" className="button button--danger" onClick={onConfirm}>
          {confirmLabel}
        </button>
        <button type="button" className="button" onClick={onCancel}>
          إلغاء
        </button>
      </div>
    </div>
  )
}
