// The chat port. No chat endpoint exists yet; the only implementation is the development mock in
// `src/mocks/chat.ts`, which never reaches a production build (see ports/admin.ts).

export interface Citation {
  readonly contractId: string
  readonly contractNumber: string
  readonly page: number
}

export interface ChatQuestionBody {
  readonly question: string
}

export interface ContractPageText {
  readonly contractNumber: string
  readonly page: number
  readonly text: string
}

export interface ChatStreamHandlers {
  /** Called with each new piece of the assistant's answer. */
  readonly onDelta: (delta: string) => void
  /** Called once, after the text, with the citations the answer relies on. */
  readonly onCitations: (citations: Citation[]) => void
}

export interface ChatPort {
  /** Sends the question in a request body and streams the answer. */
  readonly streamAnswer: (
    body: ChatQuestionBody,
    handlers: ChatStreamHandlers,
    signal?: AbortSignal,
  ) => Promise<'done' | 'aborted'>
  /** The page a citation chip opens. The server enforces the same access as for the contract. */
  readonly getContractPage: (citation: Citation) => Promise<ContractPageText>
}

export async function loadChatPort(): Promise<ChatPort | null> {
  if (!import.meta.env.DEV) {
    return null
  }
  const mock = await import('../mocks/chat')
  return mock.mockChatPort
}
