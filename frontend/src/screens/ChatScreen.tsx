import {
  useEffect,
  useId,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
  type SyntheticEvent,
} from 'react'
import { Link } from 'react-router'

import { statusLabel } from '../components/contractStatus'
import { StatusBadge } from '../components/ContractStatusBadge'
import { ChatResultView, contractsLabel } from '../components/ChatResults'
import {
  CHAT_MAX_IN_FLIGHT,
  CHAT_MAX_TURN_CHARS,
  trimHistory,
  type ChatOutcome,
  type ChatPort,
  type ChatResult,
  type ChatTurn,
  type Citation,
  type StoredMessage,
} from '../ports/chat'
import { formatDay, formatNumber } from '../utils/format'
import { useCoarsePointer } from '../utils/pointer'

type AnswerState = 'streaming' | 'done' | 'stopped' | 'incomplete' | 'failed'

interface UserMessage {
  readonly id: string
  readonly role: 'user'
  readonly text: string
}

interface AssistantMessage {
  readonly id: string
  readonly role: 'assistant'
  readonly text: string
  readonly citations: readonly Citation[]
  /** Tool results (P-19), each with the text length when it arrived: shown where it arrived. */
  readonly results: readonly { readonly at: number; readonly result: ChatResult }[]
  /** A `results` event did not match its shape: it was dropped and a neutral note is shown. */
  readonly resultDropped: boolean
  readonly state: AnswerState
  /** A neutral sentence chosen by the screen; never text from the server. */
  readonly problem: string | null
  readonly requestId: string | null
  /** The question it answers: given back to the input when the user cancels while waiting. */
  readonly question: string
  /** When the question was sent (Date.now()): for the elapsed indicator only. */
  readonly sentAt: number
  /** Asked with saving on (P-24). */
  readonly save: boolean
  /** What the user must know about saving this answer; null when there is nothing to say. */
  readonly saveNote: string | null
  /** For an answer of a reopened conversation: when it was given. */
  readonly answeredAt: string | null
}

/** A reopened answer that rests on contracts the user may no longer read: only that is shown. */
interface HiddenMessage {
  readonly id: string
  readonly role: 'hidden'
}

type DisplayMessage = UserMessage | AssistantMessage | HiddenMessage

const PROBLEM = {
  forbidden: 'لا يمكن استخدام المحادثة بهذا الحساب.',
  invalid: 'السؤال طويل جدًا. اختصره ثم حاول مرة أخرى.',
  limited: 'وصلت للحد المسموح من الأسئلة، حاول مرة أخرى بعد قليل.',
  unavailable: 'المساعد غير متاح حالياً.',
  error: 'تعذّر إنشاء الإجابة. حاول مرة أخرى.',
  interrupted: 'انقطعت الإجابة؛ النص أعلاه غير مكتمل.',
  stopped: 'أُوقفت الإجابة؛ النص أعلاه غير مكتمل.',
  conversationGone: 'هذه المحادثة لم تعد موجودة. أرسل سؤالك مرة أخرى لبدء محادثة جديدة.',
  conversationLimit:
    'بلغت الحد الأقصى للمحادثات المحفوظة. احذف محادثة أو لا تحفظ هذه المحادثة',
  // Why it was not sent stands beside the field (CONVERSATION_FULL), with the way out.
  conversationFull: 'لم يُرسل هذا السؤال.',
} as const

const RESULT_DROPPED = 'تعذّر عرض جزء من النتائج.'

// P-24: what is saved, said plainly.
export const DO_NOT_SAVE = 'لا تحفظ هذه المحادثة'
export const WILL_SAVE = 'الحفظ مفعّل: تُحفظ المحادثة بعد أول إجابة، وتبقى ٩٠ يومًا من آخر رسالة.'
export const IS_SAVED = 'هذه المحادثة محفوظة، وتبقى ٩٠ يومًا من آخر رسالة.'
export const IS_NOT_SAVED = 'هذه المحادثة غير محفوظة، وتختفي عند مغادرة الصفحة.'
export const STARTS_ANOTHER =
  'سؤالك التالي يبدأ محادثة محفوظة جديدة لا يرى المساعد فيها ما سبق، وتبقى ٩٠ يومًا من آخر رسالة.'
export const NOT_SAVED = 'لم تُحفظ هذه المحادثة'
export const ANSWER_NOT_SAVED = 'هذا السؤال وإجابته غير محفوظين.'
export const CONVERSATION_FULL = 'اكتملت هذه المحادثة. ابدأ محادثة جديدة'
export const HIDDEN_ANSWER = 'هذا الرد يستند إلى عقود لم تعد ضمن صلاحياتك'
export const VALUES_AS_OF = 'القيم كما كانت في تاريخ الرد'
/** The sources of a reopened answer carry the status read now, not the one of its date. */
export const STATUS_IS_CURRENT = 'حالة العقد بجانب المرجع هي حالته عند فتح المحادثة'
export const PRIVACY_HINT = 'يُرسل نص السؤال في متن الطلب فقط، ولا يُوضع في عنوان الصفحة.'

export const ENTER_HINT = 'Enter للإرسال، وShift + Enter لسطر جديد.'
// While an answer is on its way Enter does not send, so the hint must not say it does.
export const ENTER_WAITS_HINT =
  'Enter لا يرسل قبل اكتمال الإجابة؛ زر «إرسال» يرسل، وShift + Enter لسطر جديد.'

// Two questions before the first answer would make two saved conversations: the second waits.
export const FIRST_ANSWER_HINT = 'لا يُرسل سؤال ثانٍ قبل اكتمال الإجابة الأولى.'

// The server reports no progress steps before the first event, so the waiting state claims none:
// only that the question was received and how long the wait has been.
export const RECEIVED = 'استُلم سؤالك، بانتظار الإجابة…'
export const ELAPSED_AFTER_SECONDS = 3

/** Sent, and nothing arrived yet: no text, no result, no citation. */
function isWaiting(message: AssistantMessage): boolean {
  return (
    message.state === 'streaming' &&
    message.text === '' &&
    message.results.length === 0 &&
    message.citations.length === 0 &&
    !message.resultDropped
  )
}

/** Whole seconds since `since`, counted once a second while `active`. */
function useElapsedSeconds(since: number, active: boolean): number {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    if (!active) {
      return
    }
    const timer = window.setInterval(() => {
      setNow(Date.now())
    }, 1000)
    return () => {
      window.clearInterval(timer)
    }
  }, [active])
  return Math.max(0, Math.floor((now - since) / 1000))
}

const CLEARED = { text: '', citations: [], results: [], resultDropped: false } as const

/** The earlier turns worth sending: questions with a complete answer, and those answers. */
function historyOf(messages: readonly DisplayMessage[]): ChatTurn[] {
  const turns: ChatTurn[] = []
  messages.forEach((message, index) => {
    const answer = messages[index + 1]
    if (message.role === 'user' && answer?.role === 'assistant' && answer.state === 'done') {
      turns.push({ role: 'user', content: message.text })
      turns.push({ role: 'assistant', content: answer.text })
    }
  })
  return turns
}

/** A reopened conversation as the screen shows it. */
function reopened(stored: readonly StoredMessage[]): DisplayMessage[] {
  return stored.map((message, index): DisplayMessage => {
    const id = `stored-${String(index)}`
    if (message.role === 'user') {
      return { id, role: 'user', text: message.text }
    }
    if (message.hidden) {
      return { id, role: 'hidden' }
    }
    return {
      id,
      role: 'assistant',
      text: message.text,
      citations: message.citations,
      // Where each result arrived is not stored: all are shown before the text.
      results: message.results.flatMap((result) => (result === null ? [] : [{ at: 0, result }])),
      resultDropped: message.results.includes(null),
      state: 'done',
      problem: null,
      requestId: null,
      question: '',
      sentAt: 0,
      save: true,
      saveNote: null,
      answeredAt: message.createdAt,
    }
  })
}

/** What a finished request leaves on its answer. */
function settle(message: AssistantMessage, outcome: ChatOutcome): AssistantMessage {
  // Only a complete answer is stored: any other one, and its question, are not (P-24).
  const end = { ...message, requestId: null, saveNote: message.save ? ANSWER_NOT_SAVED : null }
  switch (outcome.kind) {
    case 'done':
      return {
        ...end,
        state: 'done',
        problem: null,
        saveNote: outcome.saved.kind === 'notSaved' ? NOT_SAVED : null,
      }
    case 'aborted':
      return { ...end, state: 'stopped', problem: PROBLEM.stopped }
    case 'interrupted':
      return {
        ...end,
        state: 'incomplete',
        problem: PROBLEM.interrupted,
        requestId: outcome.requestId ?? null,
      }
    case 'error':
      // An answer that did not parse is not shown at all.
      return {
        ...end,
        ...CLEARED,
        state: 'failed',
        problem: PROBLEM.error,
        requestId: outcome.requestId ?? null,
      }
    case 'unauthorized':
      return { ...end, ...CLEARED, state: 'failed', problem: PROBLEM.error }
    case 'limited':
      return {
        ...end,
        ...CLEARED,
        state: 'failed',
        saveNote: null,
        problem:
          outcome.retryAfterSeconds === undefined
            ? PROBLEM.limited
            : `وصلت للحد المسموح من الأسئلة، حاول مرة أخرى بعد ${formatNumber(outcome.retryAfterSeconds)} ثانية`,
      }
    case 'conversationGone':
    case 'conversationLimit':
    case 'conversationFull':
      return {
        ...end,
        ...CLEARED,
        state: 'failed',
        saveNote: null,
        problem: PROBLEM[outcome.kind],
      }
    case 'forbidden':
    case 'invalid':
    case 'unavailable':
      return { ...end, ...CLEARED, state: 'failed', problem: PROBLEM[outcome.kind] }
  }
}

/** Refused before an answer: the question is given back to the input. No automatic retry. */
const GIVEN_BACK: readonly ChatOutcome['kind'][] = [
  'limited',
  'conversationGone',
  'conversationLimit',
  'conversationFull',
]

interface ChatScreenProps {
  /** Null while it loads. */
  readonly port: ChatPort | null
  /** The saved conversation the next question continues; null when there is none. */
  readonly conversationId: string | null
  /** The messages of a reopened conversation. */
  readonly stored?: readonly StoredMessage[]
  /** A reopened conversation with no room for another question. */
  readonly storedFull?: boolean
  /** A question carried over from a conversation that was full. */
  readonly draft: string
  readonly focusInput: boolean
  /** An answer was saved in this conversation, or the conversation can no longer be continued. */
  readonly onConversation: (id: string | null) => void
  /** Leaves this conversation for a new one, taking the typed question along. */
  readonly onNew: (draft: string) => void
  readonly onSessionEnded: () => void
}

/**
 * One conversation. Questions go in a POST body, never into the address; what is shown lives in
 * this component's state only (no storage), so it is gone when the user logs out or leaves it.
 * The answer is rendered as plain text nodes; citation chips open a panel with the cited passage.
 */
export function ChatScreen({
  port,
  conversationId,
  stored = [],
  storedFull = false,
  draft,
  focusInput,
  onConversation,
  onNew,
  onSessionEnded,
}: ChatScreenProps) {
  const inputId = useId()
  const saveStatusId = useId()
  const hintId = useId()
  const inputRef = useRef<HTMLTextAreaElement>(null)
  const nextId = useRef(0)
  const controllers = useRef(new Map<string, AbortController>())
  // Answers cancelled while waiting: their request ends as aborted and leaves nothing behind.
  const cancelled = useRef(new Set<string>())
  const panelTrigger = useRef<HTMLButtonElement | null>(null)
  const [messages, setMessages] = useState<DisplayMessage[]>(() => reopened(stored))
  const [question, setQuestion] = useState(draft)
  const [save, setSave] = useState(true)
  const [conversationFull, setConversationFull] = useState(storedFull)
  // The conversation shown was not saved to its end: the next question starts another one.
  const [detached, setDetached] = useState(false)
  // Raised when the page leaves a saved conversation: an answer asked before that, and still on
  // its way, no longer decides which conversation the next question continues.
  const generation = useRef(0)
  // One node per result (unique key), so the same text twice, or two results arriving in one
  // chunk, are each announced. Cleared when a new question is sent.
  const announced = useRef(0)
  const [announcements, setAnnouncements] = useState<readonly { key: number; text: string }[]>([])
  const [selected, setSelected] = useState<{ answerId: string; citation: Citation } | null>(null)
  const inFlight = messages.filter(
    (message) => message.role === 'assistant' && message.state === 'streaming',
  ).length
  const generating = messages.some(
    (message) => message.role === 'assistant' && message.state === 'streaming' && !isWaiting(message),
  )
  const full = inFlight >= CHAT_MAX_IN_FLIGHT
  // Until the first answer has brought the conversation's ID, a second question would start a
  // second conversation.
  const firstAnswer = save && conversationId === null && inFlight > 0
  // Saving is chosen before the first question; a question that led to no answer, or a greeting,
  // starts nothing, so the choice stays open after it.
  const canChoose =
    conversationId === null &&
    !detached &&
    !messages.some((message) => message.role === 'assistant' && !message.save && message.state === 'done')
  // On a touch device Enter keeps making a new line: the keyboard there has no Shift + Enter.
  const touch = useCoarsePointer()
  // A send that fills the limit disables the field, so the focus cannot stay there; it is given
  // back when the field is usable again, unless the user has put it somewhere else meanwhile.
  const refocus = useRef(false)

  useEffect(() => {
    if (full || !refocus.current) {
      return
    }
    refocus.current = false
    const active = document.activeElement
    if (active === null || active === document.body) {
      inputRef.current?.focus()
    }
  }, [full])

  useEffect(() => {
    if (focusInput) {
      inputRef.current?.focus()
    }
  }, [focusInput])

  useEffect(() => {
    const open = controllers.current
    return () => {
      for (const controller of open.values()) {
        controller.abort()
      }
    }
  }, [])

  function makeId(): string {
    nextId.current += 1
    return `message-${String(nextId.current)}`
  }

  function updateAnswer(id: string, update: (message: AssistantMessage) => AssistantMessage) {
    setMessages((current) =>
      current.map((message) =>
        message.id === id && message.role === 'assistant' ? update(message) : message,
      ),
    )
  }

  /**
   * Cancel while nothing arrived yet: abort the request, take the question and its empty answer
   * off the list, and give the question back to the input (unless the user typed another).
   */
  function cancel(answerId: string) {
    cancelled.current.add(answerId)
    controllers.current.get(answerId)?.abort()
    // Read from the list as rendered; the two updaters below stay pure (no value passes from one
    // to the other).
    const index = messages.findIndex((message) => message.id === answerId)
    const answer = messages[index]
    if (answer?.role === 'assistant') {
      const gone = new Set([answerId, messages[index - 1]?.id])
      const text = answer.question
      setMessages((current) => current.filter((message) => !gone.has(message.id)))
      setQuestion((current) => (current === '' ? text : current))
    }
    inputRef.current?.focus()
  }

  function closePanel() {
    setSelected(null)
    // Return the keyboard focus to the chip that opened the panel.
    panelTrigger.current?.focus()
  }

  async function send(event: SyntheticEvent<HTMLFormElement>) {
    event.preventDefault()
    const text = question.trim()
    if (text === '' || full || firstAnswer || conversationFull || port === null) {
      return
    }
    setQuestion('')
    if (inFlight + 1 < CHAT_MAX_IN_FLIGHT) {
      // The field stays usable after this question: keep the focus there for the next one, also
      // when the button was pressed.
      inputRef.current?.focus()
    } else {
      refocus.current = true
    }
    setAnnouncements([])
    const answerId = makeId()
    setMessages((current) => [
      ...current,
      { id: makeId(), role: 'user', text },
      {
        id: answerId,
        role: 'assistant',
        text: '',
        citations: [],
        results: [],
        resultDropped: false,
        state: 'streaming',
        problem: null,
        requestId: null,
        question: text,
        sentAt: Date.now(),
        save,
        saveNote: null,
        answeredAt: null,
      },
    ])

    const controller = new AbortController()
    controllers.current.set(answerId, controller)
    const askedIn = generation.current
    const outcome = await port.streamAnswer(
      save
        ? { save: true, question: text, conversationId }
        : { save: false, turns: trimHistory(historyOf(messages), text) },
      {
        onDelta: (delta) => {
          if (!controller.signal.aborted) {
            updateAnswer(answerId, (message) => ({ ...message, text: message.text + delta }))
          }
        },
        onCitations: (citations) => {
          if (!controller.signal.aborted) {
            updateAnswer(answerId, (message) => ({ ...message, citations }))
          }
        },
        onResults: (result) => {
          if (controller.signal.aborted) {
            return
          }
          if (result === null) {
            updateAnswer(answerId, (message) => ({ ...message, resultDropped: true }))
            return
          }
          updateAnswer(answerId, (message) => ({
            ...message,
            results: [...message.results, { at: message.text.length, result }],
          }))
          const text = contractsLabel(
            result.tool === 'count_contracts' ? result.count : result.rows.length,
          )
          announced.current += 1
          const key = announced.current
          setAnnouncements((current) => [...current, { key, text }])
        },
      },
      controller.signal,
    )
    controllers.current.delete(answerId)
    if (cancelled.current.delete(answerId)) {
      // Cancelled while waiting: the pair is already gone and the question is back in the input.
      return
    }
    if (outcome.kind === 'unauthorized') {
      onSessionEnded()
      return
    }
    updateAnswer(answerId, (message) =>
      settle(message, controller.signal.aborted ? { kind: 'aborted' } : outcome),
    )
    if (!controller.signal.aborted) {
      if (askedIn === generation.current) {
        follow(outcome)
      }
      if (GIVEN_BACK.includes(outcome.kind)) {
        // Unless the user typed another meanwhile.
        setQuestion((current) => (current === '' ? text : current))
      }
    }
    if (!controller.signal.aborted && outcome.kind !== 'done' && outcome.kind !== 'interrupted') {
      // The answer was rejected: a panel opened from it must not keep showing its passage.
      setSelected((current) => (current?.answerId === answerId ? null : current))
    }
  }

  /** What an outcome means for the saved conversation (P-24). Nothing on the screen is lost. */
  function follow(outcome: ChatOutcome) {
    if (outcome.kind === 'done' && outcome.saved.kind === 'saved') {
      setDetached(false)
      onConversation(outcome.saved.conversationId)
    } else if (
      outcome.kind === 'conversationGone' ||
      (outcome.kind === 'done' && outcome.saved.kind === 'notSaved')
    ) {
      generation.current += 1
      setDetached(true)
      onConversation(null)
    } else if (outcome.kind === 'conversationFull') {
      setConversationFull(true)
    }
  }

  /**
   * Enter sends through the form's own submit, so the button and the key share `send` and its
   * checks. Shift + Enter, and Enter with Ctrl, Alt or Meta, are left to the browser.
   */
  function onKeyDown(event: ReactKeyboardEvent<HTMLTextAreaElement>) {
    if (
      event.key !== 'Enter' ||
      event.shiftKey ||
      event.ctrlKey ||
      event.altKey ||
      event.metaKey ||
      touch
    ) {
      return
    }
    // Enter that ends an input-method composition chooses a candidate; it is not a send.
    // eslint-disable-next-line @typescript-eslint/no-deprecated -- some browsers report a composition only as keyCode 229
    if (event.nativeEvent.isComposing || event.keyCode === 229) {
      return
    }
    // From here Enter never makes a new line: that is Shift + Enter.
    event.preventDefault()
    if (event.repeat || inFlight > 0) {
      // A key held down sends once; while an answer is on its way the text simply stays.
      return
    }
    event.currentTarget.form?.requestSubmit()
  }

  return (
    <>
      <div className="chat__messages" aria-live="polite" aria-busy={inFlight > 0}>
        {messages.length === 0 ? (
          <p className="chat__empty">اكتب سؤالًا عن العقود التي تستطيع رؤيتها.</p>
        ) : (
          <ol className="chat__list" aria-label="رسائل المحادثة">
            {messages.map((message) => (
              <li
                key={message.id}
                className={`message message--${message.role === 'user' ? 'user' : 'assistant'}`}
              >
                <p className="message__role">{message.role === 'user' ? 'أنت' : 'المساعد'}</p>
                {message.role === 'user' ? (
                  <p className="message__text">{message.text}</p>
                ) : message.role === 'hidden' ? (
                  <p className="muted">{HIDDEN_ANSWER}</p>
                ) : (
                  <Answer
                    message={message}
                    onStop={() => controllers.current.get(message.id)?.abort()}
                    onCancel={() => {
                      cancel(message.id)
                    }}
                    onOpen={(citation, trigger) => {
                      panelTrigger.current = trigger
                      setSelected({ answerId: message.id, citation })
                    }}
                  />
                )}
              </li>
            ))}
          </ol>
        )}
        {generating && (
          <p className="muted" role="status">
            جارٍ إنشاء الإجابة…
          </p>
        )}
      </div>

      <p className="visually-hidden" role="status" aria-atomic="false">
        {announcements.map((item) => (
          <span key={item.key}>{item.text} </span>
        ))}
      </p>

      <form className="chat__form" onSubmit={(event) => void send(event)}>
        <div className="chat__saving">
          {canChoose && (
            <label className="chat__save-choice">
              <input
                type="checkbox"
                checked={!save}
                disabled={inFlight > 0}
                aria-describedby={saveStatusId}
                onChange={(event) => {
                  setSave(!event.target.checked)
                }}
              />
              {DO_NOT_SAVE}
            </label>
          )}
          <p id={saveStatusId} className="muted form__hint" role="status" data-testid="chat-saving">
            {!save
              ? IS_NOT_SAVED
              : conversationId !== null
                ? IS_SAVED
                : detached
                  ? STARTS_ANOTHER
                  : WILL_SAVE}
          </p>
        </div>
        {conversationFull && (
          <div className="chat__full">
            <p className="problem" role="alert">
              {CONVERSATION_FULL}
            </p>
            <button
              type="button"
              className="button"
              onClick={() => {
                onNew(question)
              }}
            >
              ابدأ محادثة جديدة
            </button>
          </div>
        )}
        <label className="form__label" htmlFor={inputId}>
          سؤالك
        </label>
        <textarea
          id={inputId}
          ref={inputRef}
          className="form__textarea"
          rows={3}
          maxLength={CHAT_MAX_TURN_CHARS}
          value={question}
          disabled={full || port === null}
          readOnly={conversationFull}
          aria-describedby={hintId}
          onChange={(event) => {
            setQuestion(event.target.value)
          }}
          onKeyDown={onKeyDown}
        />
        <p id={hintId} className="muted form__hint">
          {full ? (
            'انتظر انتهاء إحدى الإجابتين الجاريتين قبل سؤال جديد.'
          ) : (
            <>
              {!touch && (
                <>
                  <span data-testid="chat-enter-hint">
                    {firstAnswer ? FIRST_ANSWER_HINT : inFlight > 0 ? ENTER_WAITS_HINT : ENTER_HINT}
                  </span>{' '}
                </>
              )}
              {touch && firstAnswer && <>{FIRST_ANSWER_HINT} </>}
              {PRIVACY_HINT}
            </>
          )}
        </p>
        <button
          type="submit"
          className="button button--primary"
          disabled={
            full || firstAnswer || conversationFull || port === null || question.trim() === ''
          }
        >
          إرسال
        </button>
      </form>

      {selected !== null && <CitationPanel citation={selected.citation} onClose={closePanel} />}
    </>
  )
}

interface AnswerProps {
  readonly message: AssistantMessage
  readonly onStop: () => void
  readonly onCancel: () => void
  readonly onOpen: (citation: Citation, trigger: HTMLButtonElement) => void
}

type Segment =
  | { readonly kind: 'text'; readonly text: string; readonly last: boolean }
  | { readonly kind: 'result'; readonly result: ChatResult }

/** Text and results in arrival order: a result follows the text streamed before it (§5). */
function segments(message: AssistantMessage): Segment[] {
  const out: Segment[] = []
  let from = 0
  for (const { at, result } of message.results) {
    if (at > from) {
      out.push({ kind: 'text', text: message.text.slice(from, at), last: false })
      from = at
    }
    out.push({ kind: 'result', result })
  }
  const rest = message.text.slice(from)
  if (rest !== '' || message.state === 'streaming') {
    out.push({ kind: 'text', text: rest, last: true })
  }
  return out
}

function Answer({ message, onStop, onCancel, onOpen }: AnswerProps) {
  if (isWaiting(message)) {
    return <Waiting sentAt={message.sentAt} onCancel={onCancel} />
  }
  return (
    <>
      {segments(message).map((segment, index) =>
        segment.kind === 'result' ? (
          <ChatResultView key={index} result={segment.result} />
        ) : (
          <p key={index} className="message__text">
            {segment.text}
            {segment.last && message.state === 'streaming' && (
              <span className="message__cursor" aria-hidden="true">
                ▍
              </span>
            )}
          </p>
        ),
      )}
      {message.resultDropped && <p className="muted">{RESULT_DROPPED}</p>}
      {message.citations.length > 0 && (
        <ul className="citation-list" aria-label="مراجع الإجابة">
          {message.citations.map((citation, index) => (
            <li key={`${citation.contractId}-${String(citation.page)}-${String(index)}`}>
              {citation.page === null ? (
                // A contract a tool returned: no page to show, so the chip opens the contract.
                <Link
                  className="citation"
                  to={`/contracts/${citation.contractId}`}
                  aria-label={`فتح العقد ${citation.contractNumber}${spokenStatus(citation)}`}
                >
                  <span dir="ltr" className="citation__number">
                    {citation.contractNumber}
                  </span>{' '}
                  {citation.status !== null && <StatusBadge status={citation.status} />}
                </Link>
              ) : (
                <CitationChip citation={citation} page={citation.page} onOpen={onOpen} />
              )}
            </li>
          ))}
        </ul>
      )}
      {message.state === 'streaming' && (
        <button type="button" className="button" onClick={onStop}>
          إيقاف
        </button>
      )}
      {message.answeredAt !== null && (
        <p className="muted message__note">
          {VALUES_AS_OF}: {formatDay(message.answeredAt)}
          {message.citations.some((citation) => citation.status !== null) && <> — {STATUS_IS_CURRENT}</>}
        </p>
      )}
      {message.problem !== null && (
        <p className="problem" role="alert">
          {message.problem}
          {message.requestId !== null && (
            <>
              {' '}
              رقم الطلب: <span dir="ltr">{message.requestId}</span>
            </>
          )}
        </p>
      )}
      {message.saveNote !== null && <p className="muted message__note">{message.saveNote}</p>}
    </>
  )
}

/**
 * Shown at once when the question is sent, until the first event. The list around it is a polite
 * live region, so «استُلم سؤالك…» is announced once; the seconds are visible only (aria-hidden),
 * so a screen reader is not interrupted every second.
 */
function Waiting({ sentAt, onCancel }: { readonly sentAt: number; readonly onCancel: () => void }) {
  const seconds = useElapsedSeconds(sentAt, true)
  return (
    <div className="chat__waiting">
      <p className="message__text">{RECEIVED}</p>
      {seconds >= ELAPSED_AFTER_SECONDS && (
        <p className="muted" aria-hidden="true" data-testid="chat-elapsed">
          مضى {formatNumber(seconds)} ثانية
        </p>
      )}
      <button type="button" className="button" onClick={onCancel}>
        إلغاء السؤال
      </button>
    </div>
  )
}

/** The status in the spoken name of a source, in the place where it is seen: after the number. */
function spokenStatus(citation: Citation): string {
  return citation.status === null ? '' : `، ${statusLabel(citation.status)}`
}

function CitationChip({
  citation,
  page,
  onOpen,
}: {
  readonly citation: Citation
  readonly page: number
  readonly onOpen: (citation: Citation, trigger: HTMLButtonElement) => void
}) {
  return (
    <button
      type="button"
      className="citation"
      aria-label={`عرض العقد ${citation.contractNumber}${spokenStatus(citation)}، صفحة ${formatNumber(page)}`}
      onClick={(event) => {
        onOpen(citation, event.currentTarget)
      }}
    >
      <span dir="ltr" className="citation__number">
        {citation.contractNumber}
      </span>{' '}
      {citation.status !== null && <StatusBadge status={citation.status} />}{' '}
      <span className="citation__page">صفحة {formatNumber(page)}</span>
    </button>
  )
}

function CitationPanel({ citation, onClose }: { citation: Citation; onClose: () => void }) {
  const closeRef = useRef<HTMLButtonElement>(null)

  useEffect(() => {
    closeRef.current?.focus()
  }, [citation])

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
    <aside className="contract-panel" role="region" aria-labelledby="contract-panel-title">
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
        {citation.status !== null && <StatusBadge status={citation.status} />}
        <span>{citation.cityName}</span>
        {citation.page !== null && <span>صفحة {formatNumber(citation.page)}</span>}
      </p>
      {citation.snippet === null ? (
        <p className="muted">نص المقطع لا يُحفظ مع المحادثة.</p>
      ) : (
        <p className="contract-panel__text">{citation.snippet}</p>
      )}
      <Link to={`/contracts/${citation.contractId}`}>فتح العقد</Link>
    </aside>
  )
}
