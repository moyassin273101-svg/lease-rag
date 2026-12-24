// Shared pieces of contract terms (P-21, F-139): the form fields, their checks, and the contract
// page beside them. Used by the terms screen (a contract whose number is confirmed) and by the
// pending city queue (the first confirmation: city, number and terms in one request).
import { useEffect, useState } from 'react'

import type { ApiResult } from '../../api/client'
import { isHijriDate, isIsoDate, termsBody } from '../../api/admin'
import {
  REASON_MAX,
  REASON_MIN,
  type AdminPort,
  type ContractTerms,
  type PageText,
  type Terms,
  type TermsField,
} from '../../ports/admin'
import { formatNumber } from '../../utils/format'

export const NOT_STATED = 'غير مذكور في العقد'
export const NEEDS_REVIEW = 'يحتاج مراجعة'
/** The page panel shows machine-extracted text, never the original document. */
export const EXTRACTED_LABEL = 'النص المستخرج آليًا — راجع الأصل'

const RENT = /^\d+(\.\d{1,2})?$/

export interface Draft {
  readonly start: string
  readonly end: string
  readonly endNotStated: boolean
  readonly rent: string
  readonly rentNotStated: boolean
  readonly startHijri: string
  readonly endHijri: string
  readonly reason: string
}

export type DraftErrors = Partial<Record<'start' | 'end' | 'rent' | 'startHijri' | 'endHijri' | 'reason', string>>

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

/** The first page any reading points to: the page shown when the form opens. */
export function firstReadingPage(terms: ContractTerms): number | null {
  return Object.values(terms.readings).find((reading) => reading !== null)?.page ?? null
}

function sameTerms(a: Terms, b: Terms): boolean {
  return JSON.stringify(termsBody(a)) === JSON.stringify(termsBody(b))
}

/**
 * The terms to send, or the problems to fix. An empty end date or rent is never sent silently:
 * it must be a value or marked «غير مذكور في العقد». `confirmed` decides whether a reason is
 * needed (a change to a confirmed value).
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

export interface PagePanelProps {
  readonly port: AdminPort
  readonly contractId: string
  readonly page: number | null
  readonly onSessionEnded: () => void
}

/**
 * The contract page beside the form. Today it shows the page's extracted text (§6), labelled as
 * such so nobody takes it for the original. A page-image endpoint is planned: only the body of
 * this component changes then (same props), the forms stay as they are.
 */
export function PagePanel({ port, contractId, page, onSessionEnded }: PagePanelProps) {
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
  const title = page === null ? 'صفحة العقد' : `صفحة العقد ${formatNumber(page)}`
  return (
    <aside className="terms__page" aria-label={title} aria-busy={page !== null && current === null}>
      <h5 className="admin__subtitle">{title}</h5>
      <p className="notice terms__page-label">{EXTRACTED_LABEL}</p>
      {page === null && <p className="muted">لا توجد صفحة مقروءة لهذا العقد.</p>}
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

interface InputProps {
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

function TermsInput({ id, label, value, onChange, error, reading, onShowPage, disabled, inputMode, placeholder }: InputProps) {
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
        autoComplete="off"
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

export interface TermsFieldsProps {
  /** A unique prefix for the field IDs. */
  readonly idPrefix: string
  readonly terms: ContractTerms
  readonly draft: Draft
  readonly errors: DraftErrors
  readonly onChange: (change: Partial<Draft>) => void
  readonly onShowPage: (page: number) => void
  /** The reason field: only where a confirmed value can be changed (PUT). */
  readonly withReason: boolean
}

/** The terms inputs: dates, Hijri dates, rent, the «غير مذكور في العقد» marks, the reason. */
export function TermsFields({ idPrefix, terms, draft, errors, onChange, onShowPage, withReason }: TermsFieldsProps) {
  const confirmed = terms.confirmed
  return (
    <>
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
        id={`${idPrefix}-start`}
        label="تاريخ البداية (ميلادي)"
        placeholder="2025-01-31"
        value={draft.start}
        onChange={(start) => {
          onChange({ start })
        }}
        error={errors.start}
        reading={terms.readings.start_date}
        onShowPage={onShowPage}
      />
      <TermsInput
        id={`${idPrefix}-start-hijri`}
        label="تاريخ البداية (هجري، اختياري)"
        placeholder="1446-07-01"
        value={draft.startHijri}
        onChange={(startHijri) => {
          onChange({ startHijri })
        }}
        error={errors.startHijri}
        reading={terms.readings.start_hijri}
        onShowPage={onShowPage}
      />
      <TermsInput
        id={`${idPrefix}-end`}
        label="تاريخ النهاية (ميلادي)"
        placeholder="2025-12-31"
        value={draft.endNotStated ? '' : draft.end}
        disabled={draft.endNotStated}
        onChange={(end) => {
          onChange({ end })
        }}
        error={errors.end}
        reading={terms.readings.end_date}
        onShowPage={onShowPage}
      />
      <label className="checks__item">
        <input
          type="checkbox"
          checked={draft.endNotStated}
          onChange={(event) => {
            onChange({ endNotStated: event.target.checked })
          }}
        />
        تاريخ النهاية {NOT_STATED}
      </label>
      <TermsInput
        id={`${idPrefix}-end-hijri`}
        label="تاريخ النهاية (هجري، اختياري)"
        placeholder="1447-06-30"
        value={draft.endHijri}
        onChange={(endHijri) => {
          onChange({ endHijri })
        }}
        error={errors.endHijri}
        reading={terms.readings.end_hijri}
        onShowPage={onShowPage}
      />
      <TermsInput
        id={`${idPrefix}-rent`}
        label="الأجرة السنوية (ريال)"
        placeholder="120000.50"
        inputMode="decimal"
        value={draft.rentNotStated ? '' : draft.rent}
        disabled={draft.rentNotStated}
        onChange={(rent) => {
          onChange({ rent })
        }}
        error={errors.rent}
        reading={terms.readings.annual_rent}
        onShowPage={onShowPage}
      />
      <label className="checks__item">
        <input
          type="checkbox"
          checked={draft.rentNotStated}
          onChange={(event) => {
            onChange({ rentNotStated: event.target.checked })
          }}
        />
        الأجرة السنوية {NOT_STATED}
      </label>
      {withReason && confirmed !== null && (
        <div className="field">
          <label htmlFor={`${idPrefix}-reason`}>سبب التعديل (مطلوب عند تغيير قيمة مؤكدة)</label>
          <textarea
            id={`${idPrefix}-reason`}
            className="form__textarea"
            maxLength={REASON_MAX}
            value={draft.reason}
            aria-invalid={errors.reason !== undefined}
            {...(errors.reason === undefined ? {} : { 'aria-describedby': `${idPrefix}-reason-error` })}
            onChange={(event) => {
              onChange({ reason: event.target.value })
            }}
          />
          {errors.reason !== undefined && (
            <p id={`${idPrefix}-reason-error`} className="problem">
              {errors.reason}
            </p>
          )}
        </div>
      )}
    </>
  )
}
