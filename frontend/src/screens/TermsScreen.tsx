// Contract terms (P-21, F-139): the administrator confirms or corrects the start and end dates,
// the Hijri dates and the annual rent that extraction read, one contract at a time, with the
// contract page beside the values. Shown only with contract:confirm_terms; the server checks the
// permission and every rule again ("Contract terms" in docs/design/frontend-api-needs.md).
import { useEffect, useId, useRef, useState, type SyntheticEvent } from 'react'

import type { ApiResult } from '../api/client'
import { isHijriDate, isIsoDate, termsBody } from '../api/admin'
import {
  REASON_MAX,
  REASON_MIN,
  type AdminPort,
  type ContractTerms,
  type Page,
  type PageText,
  type Terms,
  type TermsField,
  type TermsQueueItem,
} from '../ports/admin'
import { formatNumber } from '../utils/format'
import { AdminLoadStatus, DoneNotice, SampleBadge, failureText, useAdminData } from './admin/common'

const readQueue = (port: AdminPort, signal: AbortSignal): Promise<ApiResult<Page<TermsQueueItem>>> =>
  port.listTerms(null, signal)

export const NOT_STATED = 'غير مذكور في العقد'
export const NEEDS_REVIEW = 'يحتاج مراجعة'
const STATE_LABEL: Readonly<Record<TermsQueueItem['state'], string>> = {
  unconfirmed: 'بانتظار التأكيد',
  needs_review: NEEDS_REVIEW,
}

export const CHANGED_TEXT =
  'تغيّر هذا العقد منذ فتحه. أُعيد تحميل القيم الحالية؛ راجعها ثم احفظ من جديد. لم يُرسل شيء.'

const SAVE_TEXTS = {
  invalid: 'رفض الخادم القيم: تحقق من الحقول، ومن سبب التعديل إن غيّرت قيمة مؤكدة.',
  notFound: 'العقد غير موجود أو لا تملك صلاحية الوصول إليه.',
  forbidden: 'لا تملك صلاحية تأكيد شروط العقود.',
  conflict: CHANGED_TEXT,
}

const RENT = /^\d+(\.\d{1,2})?$/

interface Draft {
  start: string
  end: string
  endNotStated: boolean
  rent: string
  rentNotStated: boolean
  startHijri: string
  endHijri: string
  reason: string
}

type DraftErrors = Partial<Record<'start' | 'end' | 'rent' | 'startHijri' | 'endHijri' | 'reason', string>>

/** The form starts from the confirmed values, or else from what extraction read. */
export function draftFrom(terms: ContractTerms): Draft {
  const confirmed = terms.confirmed
  if (confirmed !== null) {
    return {
      start: confirmed.startDate,
      end: confirmed.endDate ?? '',
      endNotStated: confirmed.endNotStated,
      rent: confirmed.annualRent === null ? '' : String(confirmed.annualRent),
      rentNotStated: confirmed.rentNotStated,
      startHijri: confirmed.startHijri ?? '',
      endHijri: confirmed.endHijri ?? '',
      reason: '',
    }
  }
  const read = (field: TermsField): string => terms.readings[field]?.value ?? ''
  return {
    start: read('start_date'),
    end: read('end_date'),
    endNotStated: false,
    rent: read('annual_rent'),
    rentNotStated: false,
    startHijri: read('start_hijri'),
    endHijri: read('end_hijri'),
    reason: '',
  }
}

function sameTerms(a: Terms, b: Terms): boolean {
  return JSON.stringify(termsBody(a)) === JSON.stringify(termsBody(b))
}

/**
 * The terms to send, or the problems to fix. An empty end date or rent is never sent silently:
 * it must be a value or marked «غير مذكور في العقد».
 */
export function checkDraft(
  draft: Draft,
  confirmed: Terms | null,
): { terms: Terms; reason: string | null } | { errors: DraftErrors } {
  const errors: DraftErrors = {}
  const start = draft.start.trim()
  const end = draft.end.trim()
  const rent = draft.rent.trim()
  const startHijri = draft.startHijri.trim()
  const endHijri = draft.endHijri.trim()
  if (!isIsoDate(start)) {
    errors.start = 'أدخل تاريخ البداية بالصيغة سنة-شهر-يوم (مثل 2025-01-31).'
  }
  if (!draft.endNotStated && !isIsoDate(end)) {
    errors.end = `أدخل تاريخ النهاية بالصيغة سنة-شهر-يوم، أو اختر «${NOT_STATED}».`
  }
  if (!draft.rentNotStated && !RENT.test(rent)) {
    errors.rent = `أدخل الأجرة السنوية رقمًا (حتى منزلتين عشريتين)، أو اختر «${NOT_STATED}».`
  }
  if (startHijri !== '' && !isHijriDate(startHijri)) {
    errors.startHijri = 'التاريخ الهجري بالصيغة سنة-شهر-يوم (مثل 1446-07-01)، أو اتركه فارغًا.'
  }
  if (endHijri !== '' && !isHijriDate(endHijri)) {
    errors.endHijri = 'التاريخ الهجري بالصيغة سنة-شهر-يوم (مثل 1446-07-01)، أو اتركه فارغًا.'
  }
  if (Object.keys(errors).length > 0) {
    return { errors }
  }
  const terms: Terms = {
    startDate: start,
    endDate: draft.endNotStated ? null : end,
    annualRent: draft.rentNotStated ? null : Number(rent),
    startHijri: startHijri === '' ? null : startHijri,
    endHijri: endHijri === '' ? null : endHijri,
    endNotStated: draft.endNotStated,
    rentNotStated: draft.rentNotStated,
  }
  const reason = draft.reason.trim()
  const changesConfirmed = confirmed !== null && !sameTerms(terms, confirmed)
  if (changesConfirmed && (reason.length < REASON_MIN || reason.length > REASON_MAX)) {
    return {
      errors: {
        reason: `تغيير قيمة مؤكدة يحتاج سببًا من ${formatNumber(REASON_MIN)} إلى ${formatNumber(REASON_MAX)} حرف.`,
      },
    }
  }
  if (reason.length > REASON_MAX) {
    return { errors: { reason: `السبب أطول من ${formatNumber(REASON_MAX)} حرف.` } }
  }
  return { terms, reason: reason === '' ? null : reason }
}

/** The page text beside the form (§6). Fetched only while shown; nothing is kept after. */
function PagePanel({
  port,
  contractId,
  page,
  onSessionEnded,
}: {
  readonly port: AdminPort
  readonly contractId: string
  readonly page: number | null
  readonly onSessionEnded: () => void
}) {
  const [shown, setShown] = useState<{ page: number; result: ApiResult<PageText> } | null>(null)

  useEffect(() => {
    if (page === null) {
      return
    }
    const controller = new AbortController()
    void port.getPageText(contractId, page, controller.signal).then((result) => {
      if (controller.signal.aborted) {
        return
      }
      if (result.kind === 'unauthorized') {
        onSessionEnded()
        return
      }
      setShown({ page, result })
    })
    return () => {
      controller.abort()
    }
  }, [port, contractId, page, onSessionEnded])

  const current = shown !== null && shown.page === page ? shown.result : null
  return (
    <aside className="terms__page" aria-labelledby="terms-page-title" aria-busy={page !== null && current === null}>
      <h4 id="terms-page-title" className="admin__subtitle">
        {page === null ? 'صفحة العقد' : `صفحة العقد ${formatNumber(page)}`}
      </h4>
      {page === null && <p className="muted">لا توجد صفحة مقروءة لهذا العقد. اختر صفحة من بجانب قيمة.</p>}
      {page !== null && current === null && (
        <p className="muted" role="status">
          جارٍ تحميل الصفحة…
        </p>
      )}
      {current !== null && current.kind === 'ok' && <p className="terms__page-text">{current.data.text}</p>}
      {current !== null && current.kind !== 'ok' && (
        <p className="problem" role="alert">
          تعذّر عرض هذه الصفحة.
        </p>
      )}
    </aside>
  )
}

interface FieldProps {
  readonly id: string
  readonly label: string
  readonly value: string
  readonly onChange: (value: string) => void
  readonly error: string | undefined
  readonly reading: ContractTerms['readings'][TermsField]
  readonly onShowPage: (page: number) => void
  readonly disabled?: boolean
  readonly inputMode?: 'decimal' | 'numeric'
  readonly placeholder: string
}

function TermsInput({ id, label, value, onChange, error, reading, onShowPage, disabled, inputMode, placeholder }: FieldProps) {
  const hintId = `${id}-hint`
  const errorId = `${id}-error`
  const described = [reading !== null ? hintId : null, error !== undefined ? errorId : null].filter(Boolean).join(' ')
  return (
    <div className="field">
      <label htmlFor={id}>{label}</label>
      <input
        id={id}
        dir="ltr"
        className="form__input"
        value={value}
        placeholder={placeholder}
        inputMode={inputMode ?? 'numeric'}
        disabled={disabled === true}
        aria-invalid={error !== undefined}
        {...(described === '' ? {} : { 'aria-describedby': described })}
        onChange={(event) => {
          onChange(event.target.value)
        }}
      />
      {reading !== null && (
        <p id={hintId} className="muted terms__reading">
          المقروء آليًا: <bdi dir="ltr">{reading.value}</bdi>{' '}
          <button
            type="button"
            className="button"
            onClick={() => {
              onShowPage(reading.page)
            }}
          >
            عرض صفحة {formatNumber(reading.page)}
          </button>
        </p>
      )}
      {error !== undefined && (
        <p id={errorId} className="problem">
          {error}
        </p>
      )}
    </div>
  )
}

function TermsEditor({
  port,
  item,
  onSaved,
  onClose,
  onSessionEnded,
}: {
  readonly port: AdminPort
  readonly item: TermsQueueItem
  readonly onSaved: (message: string) => void
  readonly onClose: () => void
  readonly onSessionEnded: () => void
}) {
  const ids = useId()
  const [loaded, setLoaded] = useState<ApiResult<ContractTerms> | null>(null)
  const [round, setRound] = useState(0)
  const [draft, setDraft] = useState<Draft | null>(null)
  const [errors, setErrors] = useState<DraftErrors>({})
  const [problem, setProblem] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [page, setPage] = useState<number | null>(null)
  const headingRef = useRef<HTMLHeadingElement>(null)

  useEffect(() => {
    const controller = new AbortController()
    setLoaded(null)
    void port.getTerms(item.id, controller.signal).then((result) => {
      if (controller.signal.aborted) {
        return
      }
      if (result.kind === 'unauthorized') {
        onSessionEnded()
        return
      }
      setLoaded(result)
      if (result.kind === 'ok') {
        // Fresh values replace the form: after a 409 nothing typed before is resent.
        setDraft(draftFrom(result.data))
        setErrors({})
        const first = Object.values(result.data.readings).find((reading) => reading !== null)
        setPage(first?.page ?? null)
      }
    })
    return () => {
      controller.abort()
    }
  }, [port, item.id, round, onSessionEnded])

  useEffect(() => {
    headingRef.current?.focus()
  }, [item.id])

  const terms = loaded?.kind === 'ok' ? loaded.data : null

  function update(change: Partial<Draft>) {
    setDraft((current) => (current === null ? current : { ...current, ...change }))
  }

  async function save(event: SyntheticEvent) {
    event.preventDefault()
    if (terms === null || draft === null || busy) {
      return
    }
    const checked = checkDraft(draft, terms.confirmed)
    if ('errors' in checked) {
      setErrors(checked.errors)
      setProblem('راجع الحقول المشار إليها.')
      return
    }
    setErrors({})
    setProblem(null)
    setBusy(true)
    const result = await port.saveTerms(item.id, checked.terms, checked.reason)
    setBusy(false)
    if (result.kind === 'ok') {
      onSaved(`حُفظت شروط العقد ${item.contractNumber}.`)
    } else if (result.kind === 'unauthorized') {
      onSessionEnded()
    } else {
      setProblem(failureText(result, SAVE_TEXTS))
      if (result.kind === 'conflict') {
        // Reload the current values; never resend on our own.
        setRound((count) => count + 1)
      }
    }
  }

  const confirmed = terms?.confirmed ?? null
  return (
    <section className="terms__editor" aria-labelledby={`${ids}-title`}>
      <div className="panel__head">
        <h4 id={`${ids}-title`} ref={headingRef} tabIndex={-1} className="admin__subtitle">
          شروط العقد <bdi dir="ltr">{item.contractNumber}</bdi>
        </h4>
        <button type="button" className="button" onClick={onClose}>
          إغلاق
        </button>
      </div>
      {problem !== null && (
        <p className="problem" role="alert">
          {problem}
        </p>
      )}
      {loaded === null && (
        <p className="muted" role="status">
          جارٍ تحميل القيم…
        </p>
      )}
      {loaded !== null && loaded.kind !== 'ok' && (
        <p className="problem" role="alert">
          {failureText(loaded, SAVE_TEXTS)}
        </p>
      )}
      {terms !== null && draft !== null && (
        <div className="terms__layout">
          <form className="terms__form" noValidate onSubmit={(event) => void save(event)}>
            {terms.needsReview && (
              <p className="notice" role="note">
                {NEEDS_REVIEW}: قراءة أحدث للعقد تختلف عن القيمة المؤكدة.
              </p>
            )}
            <p className="muted">
              {confirmed === null
                ? 'القيم معبأة مما قُرئ آليًا من العقد ولم يؤكدها أحد بعد. قارنها بالصفحة ثم أكّدها أو صحّحها.'
                : 'القيم الظاهرة هي المؤكدة. تغيير أي منها يحتاج سببًا.'}
            </p>
            <TermsInput
              id={`${ids}-start`}
              label="تاريخ البداية (ميلادي)"
              placeholder="2025-01-31"
              value={draft.start}
              onChange={(start) => {
                update({ start })
              }}
              error={errors.start}
              reading={terms.readings.start_date}
              onShowPage={setPage}
            />
            <TermsInput
              id={`${ids}-start-hijri`}
              label="تاريخ البداية (هجري، اختياري)"
              placeholder="1446-07-01"
              value={draft.startHijri}
              onChange={(startHijri) => {
                update({ startHijri })
              }}
              error={errors.startHijri}
              reading={terms.readings.start_hijri}
              onShowPage={setPage}
            />
            <TermsInput
              id={`${ids}-end`}
              label="تاريخ النهاية (ميلادي)"
              placeholder="2025-12-31"
              value={draft.endNotStated ? '' : draft.end}
              disabled={draft.endNotStated}
              onChange={(end) => {
                update({ end })
              }}
              error={errors.end}
              reading={terms.readings.end_date}
              onShowPage={setPage}
            />
            <label className="checks__item">
              <input
                type="checkbox"
                checked={draft.endNotStated}
                onChange={(event) => {
                  update({ endNotStated: event.target.checked })
                }}
              />
              تاريخ النهاية {NOT_STATED}
            </label>
            <TermsInput
              id={`${ids}-end-hijri`}
              label="تاريخ النهاية (هجري، اختياري)"
              placeholder="1447-06-30"
              value={draft.endHijri}
              onChange={(endHijri) => {
                update({ endHijri })
              }}
              error={errors.endHijri}
              reading={terms.readings.end_hijri}
              onShowPage={setPage}
            />
            <TermsInput
              id={`${ids}-rent`}
              label="الأجرة السنوية (ريال)"
              placeholder="120000.50"
              inputMode="decimal"
              value={draft.rentNotStated ? '' : draft.rent}
              disabled={draft.rentNotStated}
              onChange={(rent) => {
                update({ rent })
              }}
              error={errors.rent}
              reading={terms.readings.annual_rent}
              onShowPage={setPage}
            />
            <label className="checks__item">
              <input
                type="checkbox"
                checked={draft.rentNotStated}
                onChange={(event) => {
                  update({ rentNotStated: event.target.checked })
                }}
              />
              الأجرة السنوية {NOT_STATED}
            </label>
            {confirmed !== null && (
              <div className="field">
                <label htmlFor={`${ids}-reason`}>سبب التعديل (مطلوب عند تغيير قيمة مؤكدة)</label>
                <textarea
                  id={`${ids}-reason`}
                  className="form__input"
                  maxLength={REASON_MAX}
                  value={draft.reason}
                  aria-invalid={errors.reason !== undefined}
                  {...(errors.reason === undefined ? {} : { 'aria-describedby': `${ids}-reason-error` })}
                  onChange={(event) => {
                    update({ reason: event.target.value })
                  }}
                />
                {errors.reason !== undefined && (
                  <p id={`${ids}-reason-error`} className="problem">
                    {errors.reason}
                  </p>
                )}
              </div>
            )}
            <button type="submit" className="button button--primary" disabled={busy}>
              {confirmed === null ? 'تأكيد الشروط' : 'حفظ'}
            </button>
          </form>
          <PagePanel port={port} contractId={item.id} page={page} onSessionEnded={onSessionEnded} />
        </div>
      )}
    </section>
  )
}

/** The queue of contracts whose terms wait for an administrator, and the editor for one. */
export function TermsScreen({ onSessionEnded }: { readonly onSessionEnded: () => void }) {
  const { data, reload } = useAdminData(readQueue, onSessionEnded)
  const [open, setOpen] = useState<TermsQueueItem | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [noticeRound, setNoticeRound] = useState(0)

  const ready = data.state === 'ready' ? data : null
  const items = ready?.data.items ?? []

  return (
    <section className="admin__panel" aria-labelledby="terms-title" aria-busy={data.state === 'loading'}>
      <div className="panel__head">
        <h3 id="terms-title" className="admin__subtitle">
          تأكيد التواريخ والأجرة
        </h3>
        <SampleBadge data={data} label="قائمة العقود بانتظار تأكيد الشروط" />
      </div>
      <p className="muted">عقود تنتظر تأكيد تاريخ البداية والنهاية والأجرة السنوية، عقدًا واحدًا في كل مرة.</p>
      <DoneNotice message={notice} round={noticeRound} />
      <AdminLoadStatus data={data} what="قائمة العقود بانتظار تأكيد الشروط" />
      {ready !== null && items.length === 0 && <p className="muted">لا توجد عقود بانتظار تأكيد الشروط.</p>}
      {ready !== null && items.length > 0 && (
        <div className="table-scroll">
          <table className="table">
            <caption className="visually-hidden">العقود بانتظار تأكيد الشروط</caption>
            <thead>
              <tr>
                <th scope="col">رقم العقد</th>
                <th scope="col">المدينة</th>
                <th scope="col">الحالة</th>
                <th scope="col">الإجراء</th>
              </tr>
            </thead>
            <tbody>
              {items.map((item) => (
                <tr key={item.id}>
                  <td>
                    <bdi dir="ltr">{item.contractNumber}</bdi>
                  </td>
                  <td>{item.city.nameAr}</td>
                  <td>{STATE_LABEL[item.state]}</td>
                  <td>
                    <button
                      type="button"
                      className="button"
                      aria-label={`مراجعة شروط العقد ${item.contractNumber}`}
                      aria-pressed={open?.id === item.id}
                      onClick={() => {
                        setOpen(item)
                      }}
                    >
                      مراجعة
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {ready !== null && open !== null && (
        <TermsEditor
          key={open.id}
          port={ready.port}
          item={open}
          onSessionEnded={onSessionEnded}
          onClose={() => {
            setOpen(null)
          }}
          onSaved={(message) => {
            setOpen(null)
            setNoticeRound((count) => count + 1)
            setNotice(message)
            reload()
          }}
        />
      )}
    </section>
  )
}
