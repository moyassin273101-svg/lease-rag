// Typed stand-in for the chat endpoints. No request leaves the browser: the stream is produced
// locally so the shell can be built and tested before the backend exists. The intended request
// is a POST whose JSON body carries the question (never the address), and the answer arrives as
// a stream with citations; see docs/design/frontend-api-needs.md.
//
// All text and citations below are synthetic (CLAUDE.md rule 15): no real contract number and no
// text from a real contract.

export interface Citation {
  readonly contractId: string
  readonly contractNumber: string
  readonly page: number
}

export interface ChatQuestionBody {
  readonly question: string
}

export interface MockContractPage {
  readonly contractNumber: string
  readonly page: number
  readonly text: string
}

const MOCK_ANSWER =
  'بحسب البيانات التجريبية، تنص عقود الإيجار على تجديد تلقائي ما لم يخطر أحد الطرفين الآخر قبل ' +
  'انتهاء المدة. المبلغ الإجمالي في العقد الأول يظهر في الصفحة الرابعة، والصفحة الثانية من ' +
  'العقد الرابع تتضمن شرط الزيادة السنوية. هذه إجابة تجريبية ولا تُستخدم في قرار فعلي.'

const MOCK_CITATIONS: readonly Citation[] = [
  { contractId: 'contract-mock-1', contractNumber: 'SYN-1001', page: 4 },
  { contractId: 'contract-mock-4', contractNumber: 'SYN-1004', page: 2 },
]

const MOCK_PAGES: Readonly<Record<string, MockContractPage>> = {
  'contract-mock-1:4': {
    contractNumber: 'SYN-1001',
    page: 4,
    text:
      'مقتطف تجريبي من الصفحة الرابعة: يوضح هذا النص شكل عرض صفحة العقد داخل لوحة المراجع. ' +
      'لا يحتوي أي نص من عقد حقيقي ولا أي بيانات شخصية.',
  },
  'contract-mock-4:2': {
    contractNumber: 'SYN-1004',
    page: 2,
    text:
      'مقتطف تجريبي من الصفحة الثانية: شرط الزيادة السنوية كما يعرضه نموذج الصفحة. ' +
      'النص تجريبي فقط.',
  },
}

export interface ChatStreamHandlers {
  /** Called with each new piece of the assistant's answer. */
  readonly onDelta: (delta: string) => void
  /** Called once, after the text, with the citations the answer relies on. */
  readonly onCitations: (citations: Citation[]) => void
}

/**
 * Streams a mock answer in small pieces. `signal` stops the stream (for example when the screen
 * is left); the caller is responsible for rendering each piece as it arrives.
 */
export async function streamMockAnswer(
  body: ChatQuestionBody,
  handlers: ChatStreamHandlers,
  signal?: AbortSignal,
): Promise<'done' | 'aborted'> {
  const question = body.question.trim()
  if (question === '') {
    throw new Error('empty mock question')
  }

  const words = MOCK_ANSWER.split(' ')
  const wordsPerChunk = 4
  for (let index = 0; index < words.length; index += wordsPerChunk) {
    if (signal?.aborted === true) {
      return 'aborted'
    }
    const part = words.slice(index, index + wordsPerChunk).join(' ')
    const delta = index + wordsPerChunk < words.length ? `${part} ` : part
    await Promise.resolve()
    handlers.onDelta(delta)
  }

  if (signal?.aborted === true) {
    return 'aborted'
  }
  handlers.onCitations([...MOCK_CITATIONS])
  return 'done'
}

/** The page a citation chip opens. The real endpoint must enforce the same access as the contract. */
export function getMockContractPage(citation: Citation): MockContractPage {
  const page = MOCK_PAGES[`${citation.contractId}:${String(citation.page)}`]
  if (page === undefined) {
    return {
      contractNumber: citation.contractNumber,
      page: citation.page,
      text: 'مقتطف تجريبي غير متوفر لهذه الصفحة.',
    }
  }
  return page
}
