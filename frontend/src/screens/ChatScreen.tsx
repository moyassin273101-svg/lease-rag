import { useEffect, useId, useRef, useState, type SyntheticEvent } from 'react'

import { MockBadge } from '../components/MockBadge'
import { NotAvailable } from '../components/NotAvailable'
import { loadChatPort, type ChatPort, type Citation, type ContractPageText } from '../ports/chat'
import { usePort } from '../ports/usePort'
import { formatNumber } from '../utils/format'

interface DisplayMessage {
  readonly id: string
  readonly role: 'user' | 'assistant'
  readonly text: string
  readonly citations: readonly Citation[]
  readonly streaming: boolean
  readonly failed: boolean
}

const MAX_QUESTION_LENGTH = 1000

/**
 * Chat shell. The question goes into a POST body, never into the address; the answer rendering
 * accepts text in pieces so a streaming endpoint can be connected without redesigning the view.
 * Citations are chips that open a contract page panel. The data is a local mock for now.
 */
export function ChatScreen() {
  const inputId = useId()
  const hintId = useId()
  const nextId = useRef(0)
  const activeStream = useRef<AbortController | null>(null)
  const panelTrigger = useRef<HTMLButtonElement | null>(null)
  const [messages, setMessages] = useState<DisplayMessage[]>([])
  const [question, setQuestion] = useState('')
  const [streaming, setStreaming] = useState(false)
  const [selected, setSelected] = useState<Citation | null>(null)
  const chat = usePort(loadChatPort)
  const port = chat.state === 'ready' ? chat.port : null

  useEffect(
    () => () => {
      activeStream.current?.abort()
    },
    [],
  )

  function makeId(): string {
    nextId.current += 1
    return `message-${String(nextId.current)}`
  }

  function updateMessage(id: string, update: (message: DisplayMessage) => DisplayMessage) {
    setMessages((current) => current.map((message) => (message.id === id ? update(message) : message)))
  }

  function closePanel() {
    setSelected(null)
    // Return the keyboard focus to the chip that opened the panel.
    panelTrigger.current?.focus()
  }

  async function send(event: SyntheticEvent<HTMLFormElement>) {
    event.preventDefault()
    const text = question.trim()
    if (text === '' || streaming || port === null) {
      return
    }
    setQuestion('')
    setStreaming(true)
    const assistantId = makeId()
    setMessages((current) => [
      ...current,
      { id: makeId(), role: 'user', text, citations: [], streaming: false, failed: false },
      { id: assistantId, role: 'assistant', text: '', citations: [], streaming: true, failed: false },
    ])

    const controller = new AbortController()
    activeStream.current = controller
    try {
      const outcome = await port.streamAnswer(
        { question: text },
        {
          onDelta: (delta) => {
            updateMessage(assistantId, (message) => ({ ...message, text: message.text + delta }))
          },
          onCitations: (citations) => {
            updateMessage(assistantId, (message) => ({ ...message, citations }))
          },
        },
        controller.signal,
      )
      if (outcome === 'done') {
        updateMessage(assistantId, (message) => ({ ...message, streaming: false }))
      }
    } catch {
      updateMessage(assistantId, (message) => ({
        ...message,
        streaming: false,
        failed: true,
      }))
    } finally {
      activeStream.current = null
      if (!controller.signal.aborted) {
        setStreaming(false)
      }
    }
  }

  return (
    <section className="panel chat" aria-labelledby="chat-title">
      <div className="panel__head">
        <h2 id="chat-title" className="panel__title">
          المحادثة
        </h2>
        {chat.state !== 'unavailable' && <MockBadge label="المحادثة والمراجع" />}
      </div>
      {chat.state === 'unavailable' && <NotAvailable what="المحادثة" />}

      <div className="chat__messages" aria-live="polite" aria-busy={streaming}>
        {messages.length === 0 ? (
          <p className="chat__empty">اكتب سؤالًا عن العقود التي تستطيع رؤيتها.</p>
        ) : (
          <ol className="chat__list" aria-label="رسائل المحادثة">
            {messages.map((message) => (
              <li key={message.id} className={`message message--${message.role}`}>
                <p className="message__role">{message.role === 'user' ? 'أنت' : 'المساعد'}</p>
                <p className="message__text">
                  {message.text}
                  {message.streaming && (
                    <span className="message__cursor" aria-hidden="true">
                      ▍
                    </span>
                  )}
                </p>
                {message.citations.length > 0 && (
                  <ul className="citation-list" aria-label="مراجع الإجابة">
                    {message.citations.map((citation) => (
                      <li key={`${citation.contractId}-${String(citation.page)}`}>
                        <button
                          type="button"
                          className="citation"
                          aria-label={`عرض العقد ${citation.contractNumber}، صفحة ${formatNumber(
                            citation.page,
                          )}`}
                          onClick={(event) => {
                            panelTrigger.current = event.currentTarget
                            setSelected(citation)
                          }}
                        >
                          <span dir="ltr" className="citation__number">
                            {citation.contractNumber}
                          </span>
                          <span className="citation__page">
                            صفحة {formatNumber(citation.page)}
                          </span>
                        </button>
                      </li>
                    ))}
                  </ul>
                )}
                {message.failed && (
                  <p className="problem" role="alert">
                    تعذّر إنشاء الإجابة. حاول مرة أخرى.
                  </p>
                )}
              </li>
            ))}
          </ol>
        )}
        {streaming && (
          <p className="muted" role="status">
            جارٍ إنشاء الإجابة…
          </p>
        )}
      </div>

      <form className="chat__form" onSubmit={(event) => void send(event)}>
        <label className="form__label" htmlFor={inputId}>
          سؤالك
        </label>
        <textarea
          id={inputId}
          className="form__textarea"
          rows={3}
          maxLength={MAX_QUESTION_LENGTH}
          value={question}
          disabled={streaming || port === null}
          aria-describedby={hintId}
          onChange={(event) => {
            setQuestion(event.target.value)
          }}
        />
        <p id={hintId} className="muted form__hint">
          يُرسل نص السؤال في متن الطلب فقط، ولا يُوضع في عنوان الصفحة. الإجابة الحالية تجريبية.
        </p>
        <button type="submit" className="button button--primary" disabled={streaming || port === null || question.trim() === ''}>
          إرسال
        </button>
      </form>

      {selected !== null && port !== null && (
        <ContractPagePanel port={port} citation={selected} onClose={closePanel} />
      )}
    </section>
  )
}

interface ContractPagePanelProps {
  readonly port: ChatPort
  readonly citation: Citation
  readonly onClose: () => void
}

function ContractPagePanel({ port, citation, onClose }: ContractPagePanelProps) {
  const closeRef = useRef<HTMLButtonElement>(null)
  const [page, setPage] = useState<ContractPageText | 'loading' | 'error'>('loading')

  useEffect(() => {
    let active = true
    setPage('loading')
    port.getContractPage(citation).then(
      (value) => {
        if (active) {
          setPage(value)
        }
      },
      () => {
        if (active) {
          setPage('error')
        }
      },
    )
    return () => {
      active = false
    }
  }, [port, citation])

  useEffect(() => {
    closeRef.current?.focus()
  }, [])

  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === 'Escape') {
        onClose()
      }
    }
    document.addEventListener('keydown', onKeyDown)
    return () => {
      document.removeEventListener('keydown', onKeyDown)
    }
  }, [onClose])

  return (
    <aside
      className="contract-panel"
      role="region"
      aria-labelledby="contract-panel-title"
      aria-busy={page === 'loading'}
    >
      <div className="panel__head">
        <h3 id="contract-panel-title" className="admin__subtitle">
          صفحة العقد
        </h3>
        <button ref={closeRef} type="button" className="button" onClick={onClose}>
          إغلاق
        </button>
      </div>
      <p className="contract-panel__meta">
        <span dir="ltr" className="table__code">
          {citation.contractNumber}
        </span>
        <span>صفحة {formatNumber(citation.page)}</span>
      </p>
      <MockBadge label="نص صفحة العقد" />
      {page === 'loading' && (
        <p className="muted" role="status">
          جارٍ التحميل…
        </p>
      )}
      {page === 'error' && (
        <p className="problem" role="alert">
          تعذّر تحميل الصفحة.
        </p>
      )}
      {typeof page === 'object' && <p className="contract-panel__text">{page.text}</p>}
    </aside>
  )
}
