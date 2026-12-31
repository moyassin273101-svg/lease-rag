// Typed stand-in for POST /api/chat, used only by a development server started with
// VITE_CHAT_MOCK=1. No request leaves the browser: the answer is produced locally in pieces.
//
// All text and citations below are synthetic (CLAUDE.md rule 15): no real contract number and no
// text from a real contract.

import type {
  ChatOutcome,
  ChatPort,
  ChatRequest,
  ChatStreamHandlers,
  Citation,
  ConversationsPort,
} from '../ports/chat'

const MOCK_ANSWER =
  'بحسب البيانات التجريبية، تنص عقود الإيجار على تجديد تلقائي ما لم يخطر أحد الطرفين الآخر قبل ' +
  'انتهاء المدة [1]. والصفحة الثانية من العقد الرابع تتضمن شرط الزيادة السنوية [2]. ' +
  'هذه إجابة تجريبية ولا تُستخدم في قرار فعلي.'

const MOCK_CITATIONS: readonly Citation[] = [
  {
    contractId: '00000000-0000-4000-8000-000000001001',
    contractNumber: 'SYN-1001',
    cityName: 'الرياض',
    status: 'active',
    page: 4,
    snippet: 'مقتطف تجريبي من الصفحة الرابعة؛ لا يحتوي أي نص من عقد حقيقي.',
  },
  {
    contractId: '00000000-0000-4000-8000-000000001004',
    contractNumber: 'SYN-1004',
    cityName: 'جدة',
    status: 'expired',
    page: 2,
    snippet: 'مقتطف تجريبي: شرط الزيادة السنوية كما يعرضه نموذج الصفحة.',
  },
]

// One fixed sample conversation. The mock keeps nothing the user types, not even in memory.
const MOCK_CONVERSATION = '00000000-0000-4000-8000-00000000c001'
const MOCK_DATE = '2026-12-30T09:00:00Z'

const mockConversations: ConversationsPort = {
  list: () =>
    Promise.resolve({
      kind: 'ok',
      data: {
        items: [{ id: MOCK_CONVERSATION, title: 'محادثة تجريبية', lastMessageAt: MOCK_DATE }],
        nextCursor: null,
        total: 1,
        maxConversations: 200,
      },
    }),
  open: (id) =>
    Promise.resolve(
      id === MOCK_CONVERSATION
        ? {
            kind: 'ok',
            data: {
              id,
              full: false,
              messages: [
                { role: 'user', text: 'سؤال تجريبي' },
                {
                  role: 'assistant',
                  hidden: false,
                  text: MOCK_ANSWER,
                  createdAt: MOCK_DATE,
                  results: [],
                  citations: MOCK_CITATIONS.map((citation) => ({ ...citation, snippet: null })),
                },
              ],
            },
          }
        : { kind: 'notFound' },
    ),
  remove: () => Promise.resolve({ kind: 'ok', data: true }),
  removeAll: () => Promise.resolve({ kind: 'ok', data: true }),
}

async function streamMockAnswer(
  request: ChatRequest,
  handlers: ChatStreamHandlers,
  signal: AbortSignal,
): Promise<ChatOutcome> {
  if (!request.save && request.turns.at(-1)?.role !== 'user') {
    return { kind: 'invalid' }
  }
  const words = MOCK_ANSWER.split(' ')
  const wordsPerChunk = 4
  for (let index = 0; index < words.length; index += wordsPerChunk) {
    await new Promise((resolve) => setTimeout(resolve, 40))
    if (signal.aborted) {
      return { kind: 'aborted' }
    }
    const part = words.slice(index, index + wordsPerChunk).join(' ')
    handlers.onDelta(index + wordsPerChunk < words.length ? `${part} ` : part)
  }
  handlers.onCitations([...MOCK_CITATIONS])
  return {
    kind: 'done',
    saved: request.save
      ? { kind: 'saved', conversationId: request.conversationId ?? MOCK_CONVERSATION }
      : { kind: 'none' },
  }
}

export const mockChatPort: ChatPort = {
  mock: true,
  streamAnswer: streamMockAnswer,
  conversations: mockConversations,
}
