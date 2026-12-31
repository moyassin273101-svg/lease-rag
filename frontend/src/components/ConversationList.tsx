import { useEffect, useId, useLayoutEffect, useRef, useState } from 'react'
import { Link } from 'react-router'

import { CONVERSATIONS_PAGE, CONVERSATIONS_PAGE_MAX } from '../api/conversations'
import type { ChatPort, ConversationSummary } from '../ports/chat'
import { ConfirmStep, DoneNotice, useFocusReturn } from '../screens/admin/common'
import { formatDay, formatNumber } from '../utils/format'

interface ConversationListProps {
  /** Null while it loads. */
  readonly port: ChatPort | null
  /** Raised when the list on the server has changed: it is read again. */
  readonly round: number
  readonly openId: string | null
  readonly onOpen: () => void
  readonly onNew: () => void
  /** One conversation is gone from the server, or every one (null). */
  readonly onRemoved: (id: string | null) => void
  readonly onSessionEnded: () => void
}

type LoadState = 'loading' | 'ready' | 'limited' | 'error'

const LOAD_PROBLEM = {
  limited: 'طلبات كثيرة. حاول تحميل المحادثات مرة أخرى بعد قليل.',
  error: 'تعذّر تحميل المحادثات المحفوظة.',
} as const

const DELETE_ALL = 'حذف كل المحادثات'

/**
 * The user's saved conversations, newest first (P-24). A title is the start of a question: it is
 * shown as text here and goes into no address. On a narrow screen the list opens and closes with
 * a button (styles.css); on a wide one it is always there.
 */
export function ConversationList({
  port,
  round,
  openId,
  onOpen,
  onNew,
  onRemoved,
  onSessionEnded,
}: ConversationListProps) {
  const bodyId = useId()
  const toggleRef = useRef<HTMLButtonElement>(null)
  const listRef = useRef<HTMLUListElement>(null)
  const [expanded, setExpanded] = useState(false)
  const [items, setItems] = useState<readonly ConversationSummary[]>([])
  const [nextCursor, setNextCursor] = useState<string | null>(null)
  const [size, setSize] = useState<{ total: number; max: number } | null>(null)
  const [state, setState] = useState<LoadState>('loading')
  const [attempt, setAttempt] = useState(0)
  // The reading from the start that ended last. While another one runs, «عرض المزيد» waits: its
  // page and cursor would belong to the list that is about to be replaced.
  const wanted = `${String(round)}-${String(attempt)}`
  const [settled, setSettled] = useState<string | null>(null)
  const [asking, setAsking] = useState(false)
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  const [done, setDone] = useState<{ message: string | null; round: number }>({
    message: null,
    round: 0,
  })
  // How many rows are shown: a list read again brings as many in one request.
  const shown = useRef(0)
  // Raised by every reading from the start: a further page of an older list is dropped.
  const reading = useRef(0)
  // The row that «عرض المزيد» brought first: it takes the focus.
  const focusRow = useRef<number | null>(null)
  const all = useFocusReturn<HTMLDivElement>(!asking && !busy)

  useEffect(() => {
    if (port === null) {
      return
    }
    const controller = new AbortController()
    reading.current += 1
    const limit = Math.min(CONVERSATIONS_PAGE_MAX, Math.max(CONVERSATIONS_PAGE, shown.current))
    void port.conversations.list(null, limit, controller.signal).then((result) => {
      if (controller.signal.aborted) {
        return
      }
      setSettled(wanted)
      if (result.kind === 'ok') {
        shown.current = result.data.items.length
        setItems(result.data.items)
        setNextCursor(result.data.nextCursor)
        setSize({ total: result.data.total, max: result.data.maxConversations })
        setState('ready')
      } else if (result.kind === 'unauthorized') {
        onSessionEnded()
      } else {
        setState(result.kind === 'limited' ? 'limited' : 'error')
      }
    })
    return () => {
      controller.abort()
      reading.current += 1
    }
  }, [port, wanted, onSessionEnded])

  useLayoutEffect(() => {
    if (focusRow.current !== null) {
      listRef.current?.querySelectorAll('a')[focusRow.current]?.focus()
      focusRow.current = null
    }
  }, [items])

  async function loadMore() {
    if (port === null || nextCursor === null) {
      return
    }
    const mine = reading.current
    setState('loading')
    const result = await port.conversations.list(nextCursor, CONVERSATIONS_PAGE)
    if (mine !== reading.current) {
      return
    }
    if (result.kind === 'ok') {
      // A conversation that moved up meanwhile is not listed twice.
      const known = new Set(items.map((item) => item.id))
      const added = result.data.items.filter((item) => !known.has(item.id))
      if (added.length > 0) {
        focusRow.current = items.length
      }
      shown.current = items.length + added.length
      setItems([...items, ...added])
      setNextCursor(result.data.nextCursor)
      setSize({ total: result.data.total, max: result.data.maxConversations })
      setState('ready')
    } else if (result.kind === 'unauthorized') {
      onSessionEnded()
    } else {
      setState(result.kind === 'limited' ? 'limited' : 'error')
    }
  }

  /** Deletes one conversation, or every one (null). */
  async function remove(id: string | null) {
    if (port === null) {
      return
    }
    setBusy(true)
    setProblem(null)
    const result = await (id === null
      ? port.conversations.removeAll()
      : port.conversations.remove(id))
    setBusy(false)
    if (result.kind === 'unauthorized') {
      onSessionEnded()
      return
    }
    // 404: it was deleted or expired before. It is gone either way.
    if (result.kind !== 'ok' && !(id !== null && result.kind === 'notFound')) {
      setProblem(
        result.kind === 'limited'
          ? 'طلبات كثيرة، ولم يُحذف شيء. حاول مرة أخرى بعد قليل.'
          : 'تعذّر الحذف. حاول مرة أخرى.',
      )
      return
    }
    setItems((current) => (id === null ? [] : current.filter((item) => item.id !== id)))
    if (id === null) {
      shown.current = 0
      setNextCursor(null)
      setSize((current) => (current === null ? null : { ...current, total: 0 }))
    }
    setDone((current) => ({
      message:
        id === null
          ? 'حُذفت كل المحادثات المحفوظة.'
          : result.kind === 'ok'
            ? 'حُذفت المحادثة.'
            : 'المحادثة غير موجودة أو حُذفت من قبل.',
      round: current.round + 1,
    }))
    onRemoved(id)
  }

  return (
    <section className="panel conversations" aria-labelledby="conversations-title">
      <div className="conversations__head">
        <h2 id="conversations-title" className="panel__title">
          المحادثات المحفوظة
        </h2>
        <button
          ref={toggleRef}
          type="button"
          className="button conversations__toggle"
          aria-expanded={expanded}
          aria-controls={bodyId}
          onClick={() => {
            setExpanded((value) => !value)
          }}
        >
          {expanded ? 'إخفاء القائمة' : 'عرض القائمة'}
        </button>
        <button
          type="button"
          className="button button--primary"
          onClick={() => {
            setExpanded(false)
            onNew()
          }}
        >
          محادثة جديدة
        </button>
      </div>
      <div
        id={bodyId}
        className={`conversations__body${expanded ? ' conversations__body--open' : ''}`}
        onKeyDown={(event) => {
          // An Escape that closed a confirmation step is already used.
          if (event.key === 'Escape' && !event.defaultPrevented && expanded) {
            setExpanded(false)
            toggleRef.current?.focus()
          }
        }}
      >
        <DoneNotice message={done.message} round={done.round} />
        {problem !== null && (
          <p className="problem" role="alert">
            {problem}
          </p>
        )}
        {state === 'ready' && items.length === 0 && (
          <p className="muted">لا توجد محادثات محفوظة.</p>
        )}
        {items.length > 0 && (
          <>
            {size !== null && (
              <p className="muted conversations__size">
                {formatNumber(size.total)} من {formatNumber(size.max)}
              </p>
            )}
            <ul ref={listRef} className="conversations__list" aria-labelledby="conversations-title">
              {items.map((item) => (
                <ConversationRow
                  key={item.id}
                  item={item}
                  open={item.id === openId}
                  busy={busy}
                  onOpen={() => {
                    setExpanded(false)
                    onOpen()
                  }}
                  onRemove={() => void remove(item.id)}
                />
              ))}
            </ul>
          </>
        )}
        {state === 'loading' && (
          <p className="muted" role="status">
            جارٍ تحميل المحادثات…
          </p>
        )}
        {(state === 'limited' || state === 'error') && (
          <>
            <p className="problem" role="alert">
              {LOAD_PROBLEM[state]}
            </p>
            <button
              type="button"
              className="button"
              onClick={() => {
                setState('loading')
                setAttempt((count) => count + 1)
              }}
            >
              إعادة تحميل القائمة
            </button>
          </>
        )}
        {state === 'ready' && nextCursor !== null && (
          <button
            type="button"
            className="button"
            disabled={settled !== wanted}
            onClick={() => void loadMore()}
          >
            عرض المزيد
          </button>
        )}
        {items.length > 0 && (
          <div ref={all.container}>
            {asking ? (
              <ConfirmStep
                question="حذف كل محادثاتك المحفوظة؟ لا يمكن التراجع عن الحذف."
                confirmLabel="نعم، احذف الكل"
                onConfirm={() => {
                  setAsking(false)
                  void remove(null)
                }}
                onCancel={() => {
                  setAsking(false)
                }}
              />
            ) : (
              <button
                type="button"
                className="button button--danger"
                aria-label={DELETE_ALL}
                disabled={busy}
                onClick={(event) => {
                  all.remember(event)
                  setAsking(true)
                }}
              >
                {DELETE_ALL}
              </button>
            )}
          </div>
        )}
      </div>
    </section>
  )
}

interface ConversationRowProps {
  readonly item: ConversationSummary
  readonly open: boolean
  readonly busy: boolean
  readonly onOpen: () => void
  readonly onRemove: () => void
}

function ConversationRow({ item, open, busy, onOpen, onRemove }: ConversationRowProps) {
  const [asking, setAsking] = useState(false)
  const { container, remember } = useFocusReturn<HTMLLIElement>(!asking && !busy)
  return (
    <li ref={container} className="conversations__item">
      <div className="conversations__row">
        <Link
          className="conversations__link"
          to={`/chat/${item.id}`}
          aria-current={open ? 'page' : undefined}
          onClick={onOpen}
        >
          <bdi className="conversations__title">{item.title}</bdi>
          <span className="conversations__date">آخر رسالة: {formatDay(item.lastMessageAt)}</span>
        </Link>
        {!asking && (
          <button
            type="button"
            className="button button--danger"
            aria-label={`حذف المحادثة: ${item.title}`}
            disabled={busy}
            onClick={(event) => {
              remember(event)
              setAsking(true)
            }}
          >
            حذف
          </button>
        )}
      </div>
      {asking && (
        <ConfirmStep
          question="حذف هذه المحادثة؟ لا يمكن التراجع عن الحذف."
          confirmLabel="نعم، احذف"
          onConfirm={() => {
            setAsking(false)
            onRemove()
          }}
          onCancel={() => {
            setAsking(false)
          }}
        />
      )}
    </li>
  )
}
