import { useCallback, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { useNavigate, useParams } from 'react-router'

import { ConversationList } from '../components/ConversationList'
import { MockBadge } from '../components/MockBadge'
import { loadChatPort, type ChatPort, type StoredConversation } from '../ports/chat'
import { usePort } from '../ports/usePort'
import { ChatScreen } from './ChatScreen'

/** The conversation on the screen. A new `key` is a new conversation: nothing is carried over. */
interface View {
  readonly key: number
  /** The saved conversation to read and show; null for one that starts empty. */
  readonly load: string | null
  /** The saved conversation the next question continues. */
  readonly held: string | null
  /** The last saved conversation shown here, also after it could no longer be continued. */
  readonly shown: string | null
  readonly draft: string
  readonly focusInput: boolean
}

function nextView(current: View, id: string | null, draft = '', focusInput = false): View {
  return { key: current.key + 1, load: id, held: id, shown: id, draft, focusInput }
}

const addressOf = (id: string | null): string => (id === null ? '/chat' : `/chat/${id}`)

/**
 * The chat page: the user's saved conversations beside the one that is open (P-24). The address
 * holds the ID of the open conversation and nothing else of it. An ID is no proof of access: the
 * server answers 404 for a conversation that is not the caller's. Everything read stays in the
 * state of this page, so logging out or leaving the page clears it.
 */
export function ChatPage({ onSessionEnded }: { onSessionEnded: () => void }) {
  const address = useParams()['conversationId'] ?? null
  const navigate = useNavigate()
  const chat = usePort(loadChatPort)
  const port = chat.state === 'ready' ? chat.port : null
  const titleRef = useRef<HTMLHeadingElement>(null)
  // Raised when the list on the server has changed.
  const [listRound, setListRound] = useState(0)
  const [view, setView] = useState<View>({
    key: 0,
    load: address,
    held: address,
    shown: address,
    draft: '',
    focusInput: false,
  })

  // The address changed (a link of the list, the menu, or the browser's back button). It also
  // changes after a new conversation has got its ID: that one is on the screen already.
  const [seen, setSeen] = useState(address)
  if (address !== seen) {
    setSeen(address)
    if (address !== view.held) {
      setView(nextView(view, address))
    }
  }

  // For the callbacks that run after a request: the address of now, not of when it was sent.
  const latestAddress = useRef(address)
  useLayoutEffect(() => {
    latestAddress.current = address
  }, [address])

  const refreshList = useCallback(() => {
    setListRound((round) => round + 1)
  }, [])

  function goTo(id: string | null, replace: boolean) {
    if (latestAddress.current !== id) {
      void navigate(addressOf(id), { replace })
    }
  }

  function startNew(draft = '') {
    setView((current) => nextView(current, null, draft, true))
    goTo(null, false)
  }

  function follow(id: string | null) {
    setView((current) => ({ ...current, held: id, shown: id ?? current.shown }))
    goTo(id, true)
    refreshList()
  }

  /** After a deletion: `id`, or every saved conversation (null), no longer exists. */
  function removed(id: string | null) {
    setView((current) =>
      current.shown !== null && (id === null || current.shown === id)
        ? nextView(current, null)
        : current,
    )
    if (id === null || latestAddress.current === id) {
      goTo(null, true)
    }
    refreshList()
  }

  const screenProps = {
    port,
    conversationId: view.held,
    draft: view.draft,
    focusInput: view.focusInput,
    onConversation: follow,
    onNew: startNew,
    onSessionEnded,
  }

  return (
    <div className="chat-page">
      <ConversationList
        port={port}
        round={listRound}
        openId={view.held}
        onOpen={() => {
          // On a narrow screen the pressed link disappears with the list.
          titleRef.current?.focus()
        }}
        onNew={() => {
          startNew()
        }}
        onRemoved={removed}
        onSessionEnded={onSessionEnded}
      />
      <section className="panel chat" aria-labelledby="chat-title">
        <div className="panel__head">
          <h2 id="chat-title" ref={titleRef} className="panel__title" tabIndex={-1}>
            المحادثة
          </h2>
          {port?.mock === true && <MockBadge label="المحادثة والمراجع" />}
        </div>
        {view.load === null ? (
          <ChatScreen key={view.key} {...screenProps} />
        ) : (
          <OpenConversation
            key={view.key}
            port={port}
            id={view.load}
            onGone={refreshList}
            onNew={() => {
              startNew()
            }}
            onSessionEnded={onSessionEnded}
          >
            {(conversation) => (
              <ChatScreen
                {...screenProps}
                stored={conversation.messages}
                storedFull={conversation.full}
              />
            )}
          </OpenConversation>
        )}
      </section>
    </div>
  )
}

type Opened =
  | { readonly state: 'loading' }
  | { readonly state: 'ready'; readonly conversation: StoredConversation }
  | { readonly state: 'gone' }
  | { readonly state: 'limited' }
  | { readonly state: 'error' }

const OPEN_PROBLEM = {
  gone: 'هذه المحادثة غير موجودة أو حُذفت.',
  limited: 'طلبات كثيرة. حاول فتح المحادثة مرة أخرى بعد قليل.',
  error: 'تعذّر فتح المحادثة.',
} as const

interface OpenConversationProps {
  readonly port: ChatPort | null
  readonly id: string
  readonly onGone: () => void
  readonly onNew: () => void
  readonly onSessionEnded: () => void
  readonly children: (conversation: StoredConversation) => ReactNode
}

/** Reads one saved conversation once, then shows it. */
function OpenConversation({ port, id, onGone, onNew, onSessionEnded, children }: OpenConversationProps) {
  const [opened, setOpened] = useState<Opened>({ state: 'loading' })
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    if (port === null) {
      return
    }
    const controller = new AbortController()
    void port.conversations.open(id, controller.signal).then((result) => {
      if (controller.signal.aborted) {
        return
      }
      if (result.kind === 'ok') {
        setOpened({ state: 'ready', conversation: result.data })
      } else if (result.kind === 'unauthorized') {
        onSessionEnded()
      } else if (result.kind === 'notFound') {
        setOpened({ state: 'gone' })
        onGone()
      } else {
        setOpened({ state: result.kind === 'limited' ? 'limited' : 'error' })
      }
    })
    return () => {
      controller.abort()
    }
  }, [port, id, attempt, onGone, onSessionEnded])

  if (opened.state === 'ready') {
    return children(opened.conversation)
  }
  if (opened.state === 'loading') {
    return (
      <p className="muted" role="status">
        جارٍ فتح المحادثة…
      </p>
    )
  }
  return (
    <div className="chat__full">
      <p className="problem" role="alert">
        {OPEN_PROBLEM[opened.state]}
      </p>
      {opened.state === 'gone' ? (
        <button type="button" className="button" onClick={onNew}>
          ابدأ محادثة جديدة
        </button>
      ) : (
        <button
          type="button"
          className="button"
          onClick={() => {
            setOpened({ state: 'loading' })
            setAttempt((count) => count + 1)
          }}
        >
          إعادة المحاولة
        </button>
      )}
    </div>
  )
}
