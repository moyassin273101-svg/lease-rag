import { useEffect, useId, useRef, useState, type SyntheticEvent } from 'react'
import { useSearchParams } from 'react-router'

import { fetchAdminUpload } from '../api/adminUploads'
import type { ApiResult } from '../api/client'
import { isContractId } from '../api/contracts'
import type { City } from '../api/session'
import type { AdminPort, ContractTerms, Page, PendingContract } from '../ports/admin'
import { formatDate, formatNumber } from '../utils/format'
import {
  AdminLoadStatus,
  DoneNotice,
  SampleBadge,
  failureText,
  useAdminData,
} from './admin/common'
import {
  PAGES_NOT_READY,
  PagePanel,
  TermsFields,
  checkDraft,
  draftFrom,
  firstPage,
  serverFieldErrors,
  type Draft,
  type DraftErrors,
} from './admin/terms'

interface QueueData {
  readonly page: Page<PendingContract>
  readonly cities: readonly City[]
}

async function readQueue(port: AdminPort, signal: AbortSignal): Promise<ApiResult<QueueData>> {
  const [page, cities] = await Promise.all([
    port.listPending(null, signal),
    port.listAssignableCities(signal),
  ])
  if (page.kind !== 'ok') {
    return page
  }
  if (cities.kind !== 'ok') {
    return cities
  }
  return { kind: 'ok', data: { page: page.data, cities: cities.data } }
}

const MAX_NUMBER_LENGTH = 64

/** A 422 field code on the confirmation, beside its own field of the first step. */
type RowProblems = Partial<Record<'city' | 'number' | 'renews', string>>

const ROW_FIELDS: Readonly<Record<string, readonly [keyof RowProblems, string]>> = {
  city_id: ['city', 'رفض الخادم المدينة. اختر مدينة من القائمة.'],
  contract_number: ['number', 'رفض الخادم رقم العقد. تحقق من الرقم.'],
  renews_contract_id: ['renews', 'رفض الخادم معرّف العقد المجدَّد. تحقق منه أو اترك الحقل فارغًا.'],
}

const INVALID_TEXT = 'رفض الخادم القيم: تحقق من المدينة والرقم والشروط.'
const REFUSED_FIELDS = 'رفض الخادم بعض القيم. راجع الحقول المشار إليها. لم يُحفظ شيء.'

/** The same rules the server applies (ConfirmIn), checked first so a typo costs no request. */
function numberProblem(value: string): string | null {
  const number = value.trim()
  if (number === '') {
    return 'أدخل رقم العقد.'
  }
  if (number.length > MAX_NUMBER_LENGTH) {
    return 'رقم العقد أطول من المسموح.'
  }
  if (number.startsWith('DOC-')) {
    return 'الرقم المؤقت «DOC-…» لا يُقبل؛ أدخل رقم العقد الفعلي.'
  }
  if (/[\x00-\x1f\x7f]/.test(number)) {
    return 'رقم العقد يحتوي على محارف غير مسموح بها.'
  }
  return null
}

const percent = (value: number): string => `${formatNumber(Math.round(value * 100))}٪`

/**
 * What an upload of a new contract or a renewal brings to the confirmation (P-23): the waiting
 * contract, the city the uploader named and, for a renewal, the contract it renews. All of it is
 * the server's answer to GET /api/admin/uploads/{id}; the page's address carries the upload's ID
 * only, so an address cannot claim what an uploader chose. The administrator may change both.
 */
interface Prefill {
  readonly contractId: string
  readonly city: City
  readonly target: { readonly contractId: string; readonly contractNumber: string } | null
}

type FromUpload =
  /** The address names no upload. */
  | { readonly state: 'none' }
  | { readonly state: 'loading' }
  | { readonly state: 'ready'; readonly prefill: Prefill }
  /** Nothing is prefilled; `text` says why, in plain words. */
  | { readonly state: 'unusable'; readonly text: string }

const UPLOAD_GONE = 'الملف المرفوع غير موجود أو لم يعد متاحًا. لم يُعبأ شيء منه.'
const UPLOAD_NOT_WAITING = 'هذا الملف المرفوع لا ينتظر تأكيدًا الآن. لم يُعبأ شيء منه.'
const UPLOAD_UNREAD = 'تعذّرت قراءة الملف المرفوع. لم يُعبأ شيء منه؛ يمكنك فتحه من «الملفات المرفوعة» من جديد.'

/** Reads the upload named in the address (`?upload=<id>`), once per visit of that address. */
function useUploadPrefill(onSessionEnded: () => void): { from: FromUpload; clear: () => void } {
  const [params, setParams] = useSearchParams()
  const named = params.get('upload')
  const uploadId = named !== null && isContractId(named) ? named : null
  const [read, setRead] = useState<{ readonly id: string; readonly from: FromUpload } | null>(null)

  useEffect(() => {
    if (uploadId === null) {
      return
    }
    const controller = new AbortController()
    void fetchAdminUpload(uploadId, controller.signal).then((result) => {
      if (controller.signal.aborted) {
        return
      }
      if (result.kind === 'unauthorized') {
        onSessionEnded()
        return
      }
      let from: FromUpload
      if (result.kind === 'ok') {
        const upload = result.data
        from =
          upload.state === 'awaiting_confirmation' && upload.kind !== 'version' && upload.contractId !== null
            ? {
                state: 'ready',
                prefill: {
                  contractId: upload.contractId,
                  city: upload.city,
                  target:
                    upload.kind === 'renewal' && upload.target !== null
                      ? { contractId: upload.target.contractId, contractNumber: upload.target.contractNumber }
                      : null,
                },
              }
            : { state: 'unusable', text: UPLOAD_NOT_WAITING }
      } else {
        from = { state: 'unusable', text: result.kind === 'notFound' ? UPLOAD_GONE : UPLOAD_UNREAD }
      }
      setRead({ id: uploadId, from })
    })
    return () => {
      controller.abort()
      // The answer belongs to this visit only: coming back to the same upload asks again and
      // waits for that answer, since the upload may no longer wait.
      setRead(null)
    }
  }, [uploadId, onSessionEnded])

  const clear = () => {
    setParams({}, { replace: true })
  }
  if (named === null) {
    return { from: { state: 'none' }, clear }
  }
  if (uploadId === null) {
    return { from: { state: 'unusable', text: UPLOAD_GONE }, clear }
  }
  return { from: read !== null && read.id === uploadId ? read.from : { state: 'loading' }, clear }
}

interface PendingRowProps {
  readonly port: AdminPort
  readonly cities: readonly City[]
  readonly contract: PendingContract
  /** Set only for the contract of the upload opened from the uploads screen. */
  readonly prefill: Prefill | null
  readonly onConfirmed: (contract: PendingContract, city: City, number: string) => void
  readonly onGone: () => void
  readonly onSessionEnded: () => void
}

interface TermsStep {
  readonly terms: ContractTerms
  readonly draft: Draft
  readonly errors: DraftErrors
}

function stepFrom(terms: ContractTerms): TermsStep {
  return { terms, draft: draftFrom(terms), errors: {} }
}

function PendingRow({ port, cities, contract, prefill, onConfirmed, onGone, onSessionEnded }: PendingRowProps) {
  const cityId = useId()
  const numberId = useId()
  const problemId = useId()
  const termsId = useId()
  // The uploader's city first (a city of the list only), else the system's suggestion.
  const named = prefill?.city.id ?? null
  const fromUpload = named !== null && cities.some((city) => city.id === named)
  const suggested = fromUpload ? named : (contract.suggestion?.city.id ?? '')
  const [choice, setChoice] = useState(cities.some((city) => city.id === suggested) ? suggested : '')
  const renewsId = useId()
  const [number, setNumber] = useState(contract.numberReading?.value ?? '')
  const [renews, setRenews] = useState(prefill?.target?.contractId ?? '')
  // The number of the contract the uploader chose, shown while the field still holds its ID.
  const chosenTarget = prefill?.target != null && renews.trim() === prefill.target.contractId ? prefill.target : null
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  // What the server refused by field code (422), each shown beside its own field.
  const [rowProblems, setRowProblems] = useState<RowProblems>({})
  // The second step: the contract's terms, loaded from GET terms. A contract is never confirmed
  // from this screen without them (P-21).
  const [step, setStep] = useState<TermsStep | null>(null)
  // The page shown beside the terms: the first reading's page until one is chosen.
  const [page, setPage] = useState<number | null>(null)
  // The list's page count describes the document the list saw. After a stale-terms conflict the
  // current document may be another one, so the count is no longer shown or used.
  const [pageCountStale, setPageCountStale] = useState(false)
  const termsHeadingRef = useRef<HTMLHeadingElement>(null)

  /** City, number and link as typed, checked first so a typo costs no request. */
  function checkedFields(): { city: City; contractNumber: string; renewsValue: string } | null {
    setRowProblems({})
    const city = cities.find((item) => item.id === choice)
    if (city === undefined) {
      setProblem('اختر مدينة.')
      return null
    }
    const local = numberProblem(number)
    if (local !== null) {
      setProblem(local)
      return null
    }
    const renewsValue = renews.trim()
    if (renewsValue !== '' && !isContractId(renewsValue)) {
      setProblem('معرّف العقد المجدَّد غير صالح.')
      return null
    }
    return { city, contractNumber: number.trim(), renewsValue }
  }

  async function loadTerms(): Promise<boolean> {
    const result = await port.getTerms(contract.id)
    if (result.kind === 'ok') {
      setStep(stepFrom(result.data))
      return true
    }
    if (result.kind === 'unauthorized') {
      onSessionEnded()
      return false
    }
    setProblem(
      failureText(result, {
        forbidden: 'لا تملك صلاحية تأكيد شروط العقد، ولا يُؤكَّد العقد من هنا دون شروطه.',
        notFound: 'لم يعد هذا العقد بانتظار التأكيد. حُدّثت القائمة.',
      }),
    )
    if (result.kind === 'notFound') {
      onGone()
    }
    return false
  }

  async function openTerms(event: SyntheticEvent) {
    event.preventDefault()
    if (checkedFields() === null) {
      return
    }
    setBusy(true)
    setProblem(null)
    const loaded = await loadTerms()
    setBusy(false)
    if (loaded) {
      requestAnimationFrame(() => termsHeadingRef.current?.focus())
    }
  }

  async function confirm(event: SyntheticEvent) {
    event.preventDefault()
    if (step === null || busy) {
      return
    }
    const fields = checkedFields()
    if (fields === null) {
      return
    }
    // The first confirmation has no reason field: the API takes none here.
    const checked = checkDraft({ ...step.draft, reason: '' }, null, step.terms.showroom)
    if ('errors' in checked) {
      setStep({ ...step, errors: checked.errors })
      setProblem('راجع حقول الشروط المشار إليها.')
      return
    }
    setStep({ ...step, errors: {} })
    setBusy(true)
    setProblem(null)
    const { city, contractNumber, renewsValue } = fields
    const terms = { terms: checked.terms, version: step.terms.version }
    const result = await port.confirmPending(
      contract.id,
      renewsValue === ''
        ? { cityId: city.id, contractNumber, terms }
        : { cityId: city.id, contractNumber, renewsContractId: renewsValue, terms },
    )
    if (result.kind === 'ok') {
      onConfirmed(contract, city, contractNumber)
      return
    }
    setBusy(false)
    if (result.kind === 'unauthorized') {
      onSessionEnded()
      return
    }
    if (result.kind === 'conflict' && result.code === 'no_page_images') {
      // Not a stale form: the terms are not reloaded and nothing is resent.
      setProblem(PAGES_NOT_READY)
      return
    }
    if (result.kind === 'invalid') {
      // Each code the server names gets its message beside its field: the terms fields below,
      // the city, number and link above. A code with no field here keeps the general message.
      const refused = serverFieldErrors(result.fields, { showroom: step.terms.showroom !== null, reason: false })
      const row: RowProblems = {}
      let unplaced = false
      for (const code of refused.rest) {
        const known = Object.hasOwn(ROW_FIELDS, code) ? ROW_FIELDS[code] : undefined
        if (known === undefined) {
          unplaced = true
        } else {
          row[known[0]] = known[1]
        }
      }
      const placed = Object.keys(refused.errors).length + Object.keys(row).length > 0
      // Only the errors: what the user typed while the answer was on its way stays.
      setStep((current) => (current === null ? current : { ...current, errors: refused.errors }))
      setRowProblems(row)
      setProblem(placed && !unplaced ? REFUSED_FIELDS : INVALID_TEXT)
      return
    }
    setProblem(
      failureText(result, {
        conflict:
          'تعارض: رقم العقد مستخدم لعقد آخر، أو العقد المجدَّد مرتبط بتجديد آخر، أو تغيّرت شروط العقد منذ فتحها. أُعيد تحميل الشروط؛ راجعها ثم أكّد من جديد. لم يُرسل شيء.',
        notFound:
          renewsValue === ''
            ? 'لم يعد هذا العقد بانتظار التأكيد. حُدّثت القائمة.'
            : 'العقد لم يعد بانتظار التأكيد، أو العقد المجدَّد غير موجود أو خارج صلاحيتك.',
      }),
    )
    if (result.kind === 'conflict') {
      // Current terms and version; never resend on our own. The page panel follows the new
      // version (its key): it opens at the first reading's page again and asks for the picture
      // again, so no picture of an earlier document stays beside the new terms.
      setPage(null)
      setPageCountStale(true)
      await loadTerms()
    }
    if (result.kind === 'notFound' && renewsValue === '') {
      onGone()
    }
  }

  /** The IDs that describe a first-step field: its own message, then the general one. */
  const described = (own: string | undefined, ownId: string): string | undefined =>
    [own === undefined ? null : ownId, problem === null ? null : problemId].filter(Boolean).join(' ') || undefined
  const fieldProblem = (text: string | undefined, id: string) =>
    text === undefined ? null : (
      <p id={id} className="problem">
        {text}
      </p>
    )

  const problemText =
    problem === null ? null : (
      <p id={problemId} className="problem" role="alert">
        {problem}
      </p>
    )

  return (
    <>
      <tr>
        <td dir="ltr" className="table__code">
          {contract.contractNumber}
        </td>
        <td>
          {contract.suggestion === null ? (
            <span className="muted">لا يوجد اقتراح</span>
          ) : (
            <>
              {contract.suggestion.city.nameAr}
              <span className="table__secondary">الثقة {percent(contract.suggestion.confidence)}</span>
            </>
          )}
        </td>
        <td>
          {contract.numberReading === null ? (
            <span className="muted">لم يُستخرج رقم</span>
          ) : (
            <>
              <bdi dir="ltr" className="table__code">
                {contract.numberReading.value}
              </bdi>
              <span className="table__secondary">
                صفحة {formatNumber(contract.numberReading.page)} · الثقة{' '}
                {percent(contract.numberReading.confidence)}
              </span>
            </>
          )}
        </td>
        <td>{formatNumber(contract.pageCount)}</td>
        <td>{formatDate(contract.receivedAt)}</td>
        <td>
          <form className="row-form" onSubmit={(event) => void openTerms(event)} noValidate>
            {prefill !== null && (
              <p className="notice" role="note">
                فُتح من الملفات المرفوعة:{' '}
                {fromUpload && prefill.target !== null
                  ? 'المدينة والعقد المجدَّد معبآن مما اختاره الرافع.'
                  : fromUpload
                    ? 'المدينة معبأة مما اختاره الرافع.'
                    : prefill.target !== null
                      ? 'العقد المجدَّد معبأ مما اختاره الرافع.'
                      : 'لم يُعبأ شيء مما اختاره الرافع.'}{' '}
                راجع القيم قبل التأكيد.
              </p>
            )}
            <label className="form__label" htmlFor={cityId}>
              المدينة
            </label>
            <select
              id={cityId}
              className="select"
              value={choice}
              disabled={busy}
              aria-invalid={rowProblems.city !== undefined}
              aria-describedby={described(rowProblems.city, `${problemId}-city`)}
              onChange={(event) => {
                setChoice(event.target.value)
              }}
            >
              <option value="">اختر مدينة…</option>
              {cities.map((city) => (
                <option key={city.id} value={city.id}>
                  {city.nameAr}
                </option>
              ))}
            </select>
            {fieldProblem(rowProblems.city, `${problemId}-city`)}
            <label className="form__label" htmlFor={numberId}>
              رقم العقد
            </label>
            <input
              id={numberId}
              className="form__input"
              dir="ltr"
              autoComplete="off"
              maxLength={MAX_NUMBER_LENGTH}
              value={number}
              disabled={busy}
              aria-invalid={problem !== null}
              aria-describedby={described(rowProblems.number, `${problemId}-number`)}
              onChange={(event) => {
                setNumber(event.target.value)
              }}
            />
            {fieldProblem(rowProblems.number, `${problemId}-number`)}
            <label className="form__label" htmlFor={renewsId}>
              يجدد عقد رقم (اختياري)
            </label>
            <input
              id={renewsId}
              className="form__input"
              dir="ltr"
              autoComplete="off"
              maxLength={36}
              placeholder="معرّف العقد"
              value={renews}
              disabled={busy}
              aria-invalid={rowProblems.renews !== undefined}
              aria-describedby={
                [chosenTarget === null ? null : `${renewsId}-chosen`, described(rowProblems.renews, `${problemId}-renews`)]
                  .filter(Boolean)
                  .join(' ') || undefined
              }
              onChange={(event) => {
                setRenews(event.target.value)
              }}
            />
            {chosenTarget !== null && (
              <p id={`${renewsId}-chosen`} className="muted">
                العقد الذي اختاره الرافع للتجديد: رقم{' '}
                <bdi dir="ltr" className="table__code">
                  {chosenTarget.contractNumber}
                </bdi>
              </p>
            )}
            {fieldProblem(rowProblems.renews, `${problemId}-renews`)}
            {step === null && (
              <button type="submit" className="button button--primary" disabled={busy}>
                متابعة إلى الشروط
              </button>
            )}
            {step === null && problemText}
          </form>
        </td>
      </tr>
      {step !== null && (
        <tr className="pending__terms">
          <td colSpan={6}>
            <section className="terms__editor" aria-labelledby={`${termsId}-title`}>
              <div className="panel__head">
                <h4 id={`${termsId}-title`} ref={termsHeadingRef} tabIndex={-1} className="admin__subtitle">
                  شروط العقد <bdi dir="ltr">{contract.contractNumber}</bdi>
                </h4>
                <button
                  type="button"
                  className="button"
                  disabled={busy}
                  onClick={() => {
                    setStep(null)
                    setProblem(null)
                    setRowProblems({})
                  }}
                >
                  إلغاء
                </button>
              </div>
              {problemText}
              <div className="terms__layout">
                <form className="terms__form" noValidate onSubmit={(event) => void confirm(event)}>
                  <TermsFields
                    idPrefix={termsId}
                    terms={step.terms}
                    draft={step.draft}
                    errors={step.errors}
                    withReason={false}
                    onShowPage={setPage}
                    onChange={(change) => {
                      setStep((current) =>
                        current === null ? current : { ...current, draft: { ...current.draft, ...change } },
                      )
                    }}
                  />
                  <button type="submit" className="button button--primary" disabled={busy}>
                    تأكيد العقد مع الشروط
                  </button>
                </form>
                <PagePanel
                  key={step.terms.version}
                  port={port}
                  contractId={contract.id}
                  page={page ?? firstPage(step.terms)}
                  onPage={setPage}
                  pageCount={pageCountStale ? null : contract.pageCount}
                  onSessionEnded={onSessionEnded}
                />
              </div>
            </section>
          </td>
        </tr>
      )}
    </>
  )
}

/**
 * Contracts that wait in the reserved UNASSIGNED city. The administrator confirms or corrects the
 * suggested city and the number read from the document in one action (OPEN-23).
 */
export function PendingCityQueue({ onSessionEnded }: { readonly onSessionEnded: () => void }) {
  const { data, reload } = useAdminData(readQueue, onSessionEnded)
  const [more, setMore] = useState<{ items: PendingContract[]; cursor: string | null } | null>(null)
  const [moreProblem, setMoreProblem] = useState<string | null>(null)
  const [loadingMore, setLoadingMore] = useState(false)
  // One page request at a time; a refresh makes any answer still on its way stale.
  const pageRound = useRef(0)
  const pageBusy = useRef(false)
  const [notice, setNotice] = useState<string | null>(null)
  const [noticeRound, setNoticeRound] = useState(0)

  const { from, clear } = useUploadPrefill(onSessionEnded)
  const prefill = from.state === 'ready' ? from.prefill : null

  // The rows take their first values from the upload, so they wait for its answer.
  const ready = data.state === 'ready' && from.state !== 'loading' ? data : null
  const loaded = ready === null ? [] : [...ready.data.page.items, ...(more?.items ?? [])]
  // The contract opened from the uploads screen comes first.
  const items =
    prefill === null
      ? loaded
      : [
          ...loaded.filter((contract) => contract.id === prefill.contractId),
          ...loaded.filter((contract) => contract.id !== prefill.contractId),
        ]
  const prefillShown = prefill !== null && loaded.some((contract) => contract.id === prefill.contractId)
  const cursor = more === null ? (ready?.data.page.nextCursor ?? null) : more.cursor

  function refresh() {
    pageRound.current += 1
    pageBusy.current = false
    setLoadingMore(false)
    setMore(null)
    setMoreProblem(null)
    reload()
  }

  async function loadMore() {
    if (ready === null || cursor === null || pageBusy.current) {
      return
    }
    const round = pageRound.current
    pageBusy.current = true
    setLoadingMore(true)
    const result = await ready.port.listPending(cursor)
    // A stale answer (a refresh came in between) touches no state: the request of the current
    // round may be in flight, and only that one clears the busy flag.
    if (round !== pageRound.current) {
      return
    }
    pageBusy.current = false
    setLoadingMore(false)
    if (result.kind === 'ok') {
      setMoreProblem(null)
      setMore({ items: [...(more?.items ?? []), ...result.data.items], cursor: result.data.nextCursor })
    } else if (result.kind === 'unauthorized') {
      onSessionEnded()
    } else {
      setMoreProblem(failureText(result))
    }
  }

  function handleConfirmed(contract: PendingContract, city: City, number: string) {
    setNoticeRound((count) => count + 1)
    setNotice(`تم تأكيد العقد ${contract.contractNumber}: المدينة ${city.nameAr}، الرقم ${number}.`)
    if (prefill !== null && prefill.contractId === contract.id) {
      // The upload is decided: the address no longer names it.
      clear()
    }
    refresh()
  }

  return (
    <section className="admin__panel" aria-labelledby="pending-title" aria-busy={data.state === 'loading'}>
      <div className="panel__head">
        <h3 id="pending-title" className="admin__subtitle">
          العقود بانتظار تأكيد المدينة
        </h3>
        <SampleBadge data={data} label="قائمة العقود بانتظار المدينة" />
      </div>
      <p className="muted">
        كل عقد جديد يبدأ في المدينة المحجوزة «غير مسندة» برقم مؤقت. يؤكد المدير المدينة ورقم العقد
        المستخرج أو يصححهما معًا؛ الاقتراح لا يمنح وصولًا بحد ذاته.
      </p>
      <DoneNotice message={notice} round={noticeRound} />
      <AdminLoadStatus data={data} what="قائمة العقود بانتظار المدينة" />
      {data.state === 'ready' && from.state === 'loading' && (
        <p className="muted" role="status">
          جارٍ قراءة الملف المرفوع…
        </p>
      )}
      {from.state === 'unusable' && (
        <p className="notice" role="note">
          {from.text}
        </p>
      )}
      {ready !== null && prefill !== null && !prefillShown && (
        <p className="notice" role="note">
          العقد الذي فتحته من الملفات المرفوعة ليس ضمن المعروض هنا
          {cursor !== null ? ': اضغط «عرض المزيد» للوصول إليه.' : ': لم يعد بانتظار التأكيد.'}
        </p>
      )}
      {ready !== null && items.length === 0 && (
        <p className="muted">لا توجد عقود بانتظار المدينة.</p>
      )}
      {ready !== null && items.length > 0 && (
        <div className="table-scroll">
          <table className="table">
            <caption className="visually-hidden">عقود بانتظار تأكيد المدينة</caption>
            <thead>
              <tr>
                <th scope="col">الرقم المؤقت</th>
                <th scope="col">المدينة المقترحة</th>
                <th scope="col">الرقم المستخرج</th>
                <th scope="col">الصفحات</th>
                <th scope="col">تاريخ الاستلام</th>
                <th scope="col">التأكيد</th>
              </tr>
            </thead>
            <tbody>
              {items.map((contract) => (
                <PendingRow
                  // A row takes its first values from the upload: when the address stops naming
                  // it, or names it again, the row starts over and keeps nothing of it.
                  key={prefill !== null && prefill.contractId === contract.id ? `${contract.id}:upload` : contract.id}
                  port={ready.port}
                  cities={ready.data.cities}
                  contract={contract}
                  prefill={prefill !== null && prefill.contractId === contract.id ? prefill : null}
                  onConfirmed={handleConfirmed}
                  onGone={refresh}
                  onSessionEnded={onSessionEnded}
                />
              ))}
            </tbody>
          </table>
        </div>
      )}
      {ready !== null && cursor !== null && (
        <button
          type="button"
          className="button"
          disabled={loadingMore}
          onClick={() => void loadMore()}
        >
          عرض المزيد
        </button>
      )}
      {moreProblem !== null && (
        <p className="problem" role="alert">
          {moreProblem}
        </p>
      )}
    </section>
  )
}
