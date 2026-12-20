// Typed stand-in for POST /api/chat, used only by a development server started with
// VITE_CHAT_MOCK=1. No request leaves the browser: the answer is produced locally in pieces.
//
// All text and citations below are synthetic (CLAUDE.md rule 15): no real contract number and no
// text from a real contract.

import type { ChatOutcome, ChatPort, ChatStreamHandlers, ChatTurn, Citation } from '../ports/chat'

const MOCK_ANSWER =
  'بحسب البيانات التجريبية، تنص عقود الإيجار على تجديد تلقائي ما لم يخطر أحد الطرفين الآخر قبل ' +
  'انتهاء المدة [1]. والصفحة الثانية من العقد الرابع تتضمن شرط الزيادة السنوية [2]. ' +
  'هذه إجابة تجريبية ولا تُستخدم في قرار فعلي.'

const MOCK_CITATIONS: readonly Citation[] = [
  {
    contractId: '00000000-0000-4000-8000-000000001001',
    contractNumber: 'SYN-1001',
    cityName: 'الرياض',
    page: 4,
    snippet: 'مقتطف تجريبي من الصفحة الرابعة؛ لا يحتوي أي نص من عقد حقيقي.',
  },
  {
    contractId: '00000000-0000-4000-8000-000000001004',
    contractNumber: 'SYN-1004',
    cityName: 'جدة',
    page: 2,
    snippet: 'مقتطف تجريبي: شرط الزيادة السنوية كما يعرضه نموذج الصفحة.',
  },
]

async function streamMockAnswer(
  turns: readonly ChatTurn[],
  handlers: ChatStreamHandlers,
  signal: AbortSignal,
): Promise<ChatOutcome> {
  if (turns.at(-1)?.role !== 'user') {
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
  return { kind: 'done' }
}

export const mockChatPort: ChatPort = { mock: true, streamAnswer: streamMockAnswer }
