// Shared pieces of contract terms (P-21, F-139): the form fields, their checks, and the contract
// page beside them. Used by the terms screen (a contract whose number is confirmed) and by the
// pending city queue (the first confirmation: city, number and terms in one request).
import { isHijriDate, isIsoDate, termsBody } from '../../api/admin'
import {
  REASON_MAX,
  REASON_MIN,
  SHOWROOM_MAX,
  type ContractTerms,
  type Showroom,
  type Terms,
  type TermsField,
} from '../../ports/admin'
import { formatNumber } from '../../utils/format'

export const NOT_STATED = 'غير مذكور في العقد'
export const NEEDS_REVIEW = 'يحتاج مراجعة'
export const SUGGESTED_FROM_FILE = 'مقترح من اسم الملف'

const RENT = /^\d+(\.\d{1,2})?$/

export interface Draft {
  readonly start: string
  readonly end: string
  readonly endNotStated: boolean
  readonly rent: string
  readonly rentNotStated: boolean
  readonly startHijri: string
  readonly endHijri: string
  /** P-22: the showroom name field (unused when the server reports no showroom). */
  readonly showroom: string
  readonly reason: string
}

export type DraftErrors = Partial<
  Record<'start' | 'end' | 'rent' | 'startHijri' | 'endHijri' | 'showroom' | 'reason', string>
>

/** The confirmed name, or else the file name's suggestion. */
function showroomStart(showroom: Showroom | null): string {
  return showroom?.name ?? showroom?.suggested ?? ''
}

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
      showroom: showroomStart(terms.showroom),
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
    showroom: showroomStart(terms.showroom),
    reason: '',
  }
}

/** Same dates and rent; the showroom name is left out: changing it alone needs no reason (P-22). */
function sameTerms(a: Terms, b: Terms): boolean {
  const datesAndRent = (terms: Terms): string => {
    const body = termsBody(terms)
    delete body['showroom_name']
    return JSON.stringify(body)
  }
  return datesAndRent(a) === datesAndRent(b)
}

// What the server refuses (P-22): control and format characters (line breaks, bidirectional
// marks, zero-width characters) and path separators. Checked here only to explain it early.
const SHOWROOM_FORBIDDEN = /[\p{Cc}\p{Cf}\p{Cs}\p{Co}/\\]/u

/**
 * The terms to send, or the problems to fix. An empty end date or rent is never sent silently:
 * it must be a value or marked «غير مذكور في العقد». `confirmed` decides whether a reason is
 * needed (a change to a confirmed value).
 */
export function checkDraft(
  draft: Draft,
  confirmed: Terms | null,
  showroom: Showroom | null,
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
  // Single spaces, as the server stores it; an emptied field clears the name (null).
  const showroomName = draft.showroom.replace(/\s+/gu, ' ').trim()
  if (showroom !== null && SHOWROOM_FORBIDDEN.test(draft.showroom)) {
    errors.showroom = 'اسم المعرض فيه حرف غير مسموح (سطر جديد أو علامة اتجاه أو / أو \\).'
  } else if (showroom !== null && showroomName.length > SHOWROOM_MAX) {
    errors.showroom = `اسم المعرض أطول من ${formatNumber(SHOWROOM_MAX)} حرفًا.`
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
    // Always sent once the server knows the key; never sent to a server that does not.
    ...(showroom === null ? {} : { showroomName: showroomName === '' ? null : showroomName }),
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

/** Shown until the page-image endpoint exists (docs/design/page-images-plan.md, F-141). */
export const NO_PAGE_IMAGE = 'صورة الصفحة غير متاحة بعد — راجع ملف العقد الأصلي قبل التأكيد'

export interface PagePanelProps {
  readonly terms: ContractTerms
}

/**
 * The place beside the form where the page image will go. No page endpoint exists today (neither
 * text nor image; §6 is not built, F-125), so nothing is fetched: the panel lists the pages the
 * readings come from and says plainly that the original file must be checked. When the image
 * endpoint is built, only this component changes.
 */
export function PagePanel({ terms }: PagePanelProps) {
  const pages = [...new Set(Object.values(terms.readings).flatMap((reading) => (reading === null ? [] : [reading.page])))].sort(
    (x, y) => x - y,
  )
  return (
    <aside className="terms__page" aria-label="صفحات العقد">
      <h5 className="admin__subtitle">صفحات العقد</h5>
      <p className="notice" role="note">
        {NO_PAGE_IMAGE}
      </p>
      {pages.length === 0 ? (
        <p className="muted">لا توجد قيمة مقروءة آليًا لهذا العقد.</p>
      ) : (
        <p className="muted">
          القيم المقروءة آليًا من {pages.length === 1 ? 'الصفحة' : 'الصفحات'}:{' '}
          {pages.map((page) => formatNumber(page)).join('، ')}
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
  readonly disabled?: boolean
  readonly inputMode?: 'decimal' | 'numeric'
  readonly placeholder: string
}

function TermsInput({ id, label, value, onChange, error, reading, disabled, inputMode, placeholder }: InputProps) {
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
          المقروء آليًا: <bdi dir="ltr">{reading.value}</bdi> · صفحة {formatNumber(reading.page)}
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

interface ShowroomInputProps {
  readonly id: string
  readonly showroom: Showroom
  readonly needsReview: boolean
  readonly value: string
  readonly error: string | undefined
  readonly onChange: (value: string) => void
}

/**
 * «اسم المعرض» (P-22): one text field. A name that only the file name suggests is labelled as
 * such; on «يحتاج مراجعة» the confirmed name is shown beside the new suggestion.
 */
function ShowroomInput({ id, showroom, needsReview, value, error, onChange }: ShowroomInputProps) {
  const hintId = `${id}-hint`
  const errorId = `${id}-error`
  const { name, suggested } = showroom
  const review = needsReview && name !== null && suggested !== null && suggested !== name
  const hint = review ? (
    <>
      الاسم المؤكد: <bdi>{name}</bdi> · {SUGGESTED_FROM_FILE} الجديد: <bdi>{suggested}</bdi>
    </>
  ) : name === null && suggested !== null ? (
    <>
      {SUGGESTED_FROM_FILE}: <bdi>{suggested}</bdi>
    </>
  ) : null
  const described = [hint !== null ? hintId : null, error !== undefined ? errorId : null].filter(Boolean).join(' ')
  return (
    <div className="field">
      <label htmlFor={id}>اسم المعرض</label>
      <input
        id={id}
        dir="auto"
        className="form__input"
        autoComplete="off"
        maxLength={SHOWROOM_MAX}
        value={value}
        aria-invalid={error !== undefined}
        {...(described === '' ? {} : { 'aria-describedby': described })}
        onChange={(event) => {
          onChange(event.target.value)
        }}
      />
      {hint !== null && (
        <p id={hintId} className={review ? 'notice' : 'muted'}>
          {hint}
        </p>
      )}
      <p className="muted">اترك الحقل فارغًا لحذف اسم المعرض.</p>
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
  /** The reason field: only where a confirmed value can be changed (PUT). */
  readonly withReason: boolean
}

/** The terms inputs: dates, Hijri dates, rent, the «غير مذكور في العقد» marks, the reason. */
export function TermsFields({ idPrefix, terms, draft, errors, onChange, withReason }: TermsFieldsProps) {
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
      {terms.showroom !== null && (
        <ShowroomInput
          id={`${idPrefix}-showroom`}
          showroom={terms.showroom}
          needsReview={terms.needsReview}
          value={draft.showroom}
          error={errors.showroom}
          onChange={(showroom) => {
            onChange({ showroom })
          }}
        />
      )}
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
