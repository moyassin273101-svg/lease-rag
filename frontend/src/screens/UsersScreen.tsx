import { useEffect, useId, useRef, useState, type SyntheticEvent } from 'react'

import type { ApiResult } from '../api/client'
import type { City, Me } from '../api/session'
import { hasAnyPermission, PERMISSION } from '../auth/permissions'
import { LOGIN_NAME, type AdminPort, type AdminUser, type TemporaryPassword, type UserChange } from '../ports/admin'
import {
  AdminLoadStatus,
  DoneNotice,
  ConfirmStep,
  SampleBadge,
  failureText,
  useAdminData,
  useFocusReturn,
} from './admin/common'

interface UsersData {
  readonly users: readonly AdminUser[]
  /** Active cities that can be granted (GET /api/cities, readable with user:manage_cities). */
  readonly cities: readonly City[]
}

/** Without user:manage_cities there is no city editor, so the city list is not asked for. */
async function readUsersOnly(port: AdminPort, signal: AbortSignal): Promise<ApiResult<UsersData>> {
  const users = await port.listUsers(signal)
  return users.kind === 'ok' ? { kind: 'ok', data: { users: users.data, cities: [] } } : users
}

async function readUsersAndCities(
  port: AdminPort,
  signal: AbortSignal,
): Promise<ApiResult<UsersData>> {
  const [users, cities] = await Promise.all([
    port.listUsers(signal),
    port.listAssignableCities(signal),
  ])
  if (users.kind !== 'ok') {
    return users
  }
  // F-121 resolved: the list is readable with user:manage_cities, so a failure is a failure.
  if (cities.kind !== 'ok') {
    return cities
  }
  return { kind: 'ok', data: { users: users.data, cities: cities.data } }
}

/** P-23: the upload grant. The server refuses a grant the actor does not hold (403). */
// `can_upload` reports the uploader role only: an administrator uploads through the
// administrator role and still shows `false` (frontend-api-needs.md, P-23 "As built"). The role
// name is read here for this text alone, never to decide access: the server decides that.
const ADMINISTRATOR_ROLE = 'administrator'
export const UPLOADS_AS_ADMINISTRATOR = 'الرفع ضمن دور مسؤول النظام'

const UPLOAD_TEXTS = {
  forbidden: 'رفض الخادم التغيير: لا تملك أنت صلاحية رفع العقود، أو أن الحساب حسابك أنت.',
  invalid: 'إحدى القيم غير صالحة.',
  notFound: 'المستخدم غير موجود أو خارج صلاحيتك.',
}

const USER_TEXTS = {
  forbidden: 'رفض الخادم التغيير: لا تملك الصلاحية، أو أن الحساب حسابك أنت.',
  conflict: 'لا يمكن تنفيذ التغيير: لن يبقى أي مستخدم نشط يستطيع إدارة المستخدمين.',
  invalid: 'إحدى القيم غير صالحة.',
  notFound: 'المستخدم أو إحدى المدن غير موجودة أو خارج صلاحيتك.',
}

interface UserRowProps {
  readonly port: AdminPort
  readonly user: AdminUser
  readonly grantable: readonly City[]
  readonly canSwitch: boolean
  readonly canSetCities: boolean
  readonly onDone: (message: string) => void
  /** The screen shows the one-time password, outside the table (search or a reload keep it). */
  readonly onPassword: (secret: TemporaryPassword, displayName: string) => void
  readonly onSessionEnded: () => void
}

const PASSWORD_TEXTS = {
  forbidden: 'رفض الخادم التغيير: لا تملك الصلاحية، أو أن الحساب حسابك أنت.',
  conflict: 'اسم الدخول مستخدم لحساب آخر. اختر اسمًا آخر.',
  invalid: 'اسم الدخول غير صالح: من ٣ إلى ٦٤ حرفًا من a-z و0-9 و . _ -',
  notFound: 'المستخدم غير موجود أو خارج صلاحيتك.',
}

/**
 * The temporary password, shown once. It lives only in this dialog's props: closing it drops the
 * last reference (nothing in storage, the address, the log or the list's state).
 */
function PasswordReveal({
  secret,
  displayName,
  onClose,
}: {
  readonly secret: TemporaryPassword
  readonly displayName: string
  readonly onClose: () => void
}) {
  const titleId = useId()
  const closeRef = useRef<HTMLButtonElement>(null)
  const [copied, setCopied] = useState<'idle' | 'ok' | 'failed'>('idle')
  useEffect(() => {
    closeRef.current?.focus()
  }, [])

  async function copy() {
    try {
      await navigator.clipboard.writeText(secret.temporaryPassword)
      setCopied('ok')
    } catch {
      setCopied('failed')
    }
  }

  return (
    <div
      className="confirm password-reveal"
      role="alertdialog"
      aria-modal="true"
      aria-labelledby={titleId}
      onKeyDown={(event) => {
        if (event.key === 'Escape') {
          event.preventDefault()
          onClose()
          return
        }
        if (event.key === 'Tab') {
          const buttons = [...event.currentTarget.querySelectorAll('button')]
          const first = buttons[0]
          const last = buttons[buttons.length - 1]
          if (event.shiftKey && document.activeElement === first) {
            event.preventDefault()
            last?.focus()
          } else if (!event.shiftKey && document.activeElement === last) {
            event.preventDefault()
            first?.focus()
          }
        }
      }}
    >
      <p id={titleId} className="password-reveal__title">
        كلمة مرور مؤقتة لـ <bdi>{displayName}</bdi>
      </p>
      <p>
        اسم الدخول: <bdi dir="ltr">{secret.loginName}</bdi>
      </p>
      <p>
        كلمة المرور المؤقتة:{' '}
        <code className="password-reveal__secret" dir="ltr">
          {secret.temporaryPassword}
        </code>
      </p>
      <p className="password-reveal__warning">
        تظهر مرة واحدة فقط. سلّمها للمستخدم بطريقة خاصة، لا في بريد جماعي أو محادثة مشتركة. سيُطلب
        منه تغييرها عند أول تسجيل دخول.
      </p>
      <p role="status" className="muted">
        {copied === 'ok' ? 'نُسخت كلمة المرور.' : copied === 'failed' ? 'تعذّر النسخ؛ انسخها يدويًا.' : ''}
      </p>
      <div className="row-actions">
        <button type="button" className="button" onClick={() => void copy()}>
          نسخ كلمة المرور
        </button>
        <button ref={closeRef} type="button" className="button button--primary" onClick={onClose}>
          تم التسليم، إغلاق
        </button>
      </div>
    </div>
  )
}

function UserRow({
  port,
  user,
  grantable,
  canSwitch,
  canSetCities,
  onDone,
  onPassword,
  onSessionEnded,
}: UserRowProps) {
  const groupId = useId()
  const [mode, setMode] = useState<'idle' | 'confirm-off' | 'confirm-no-upload' | 'cities' | 'password'>('idle')
  // Shown instead of «لا», and no grant is offered: the role already carries the upload.
  const uploadsByRole = user.canUpload === false && user.roles.includes(ADMINISTRATOR_ROLE)
  // The grant on top of the administrator role: taking it away leaves the role's own right.
  const keepsUploadByRole = user.canUpload === true && user.roles.includes(ADMINISTRATOR_ROLE)
  const [loginName, setLoginName] = useState('')
  const [chosen, setChosen] = useState<readonly string[]>(user.cities.map((city) => city.id))
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  const { container, remember, forget } = useFocusReturn<HTMLTableCellElement>(mode === 'idle')

  // The user's own cities stay in the list even when the catalogue does not offer them
  // (an inactive city): they can still be removed.
  const options = [
    ...user.cities,
    ...grantable.filter((city) => !user.cities.some((held) => held.id === city.id)),
  ]

  async function change(body: UserChange, message: string) {
    setBusy(true)
    setProblem(null)
    const result = await port.updateUser(user.id, body)
    setBusy(false)
    if (result.kind === 'ok') {
      setMode('idle')
      onDone(message)
    } else if (result.kind === 'unauthorized') {
      onSessionEnded()
    } else {
      setProblem(failureText(result, body.canUpload === undefined ? USER_TEXTS : UPLOAD_TEXTS))
    }
  }

  async function makePassword(event: SyntheticEvent) {
    event.preventDefault()
    const name = loginName.trim().toLowerCase()
    if (!LOGIN_NAME.test(name)) {
      setProblem(PASSWORD_TEXTS.invalid)
      return
    }
    setBusy(true)
    setProblem(null)
    const result = await port.setTemporaryPassword(user.id, name)
    setBusy(false)
    if (result.kind === 'ok') {
      // Focus moves into the screen's password dialog, and then to the outcome message.
      forget()
      setMode('idle')
      setLoginName('')
      onPassword(result.data, user.displayName)
    } else if (result.kind === 'unauthorized') {
      onSessionEnded()
    } else {
      setProblem(failureText(result, PASSWORD_TEXTS))
    }
  }

  function saveCities(event: SyntheticEvent) {
    event.preventDefault()
    void change({ cityIds: [...chosen] }, `حُدّثت مدن ${user.displayName}.`)
  }

  return (
    <tr>
      <td>
        <bdi>{user.displayName}</bdi>
      </td>
      <td>
        {user.isActive ? (
          <span className="badge badge--ok">نشط</span>
        ) : (
          <span className="badge badge--down">غير نشط</span>
        )}
      </td>
      <td>
        {user.cities.length === 0 ? (
          <span className="muted">لا توجد مدن</span>
        ) : (
          <ul className="inline-list" aria-label={`مدن ${user.displayName}`}>
            {user.cities.map((city) => (
              <li key={city.id} className="chip">
                {city.nameAr}
              </li>
            ))}
          </ul>
        )}
      </td>
      <td>
        <ul className="inline-list" aria-label={`أدوار ${user.displayName}`}>
          {user.roles.map((role) => (
            <li key={role} className="chip" dir="ltr">
              {role}
            </li>
          ))}
        </ul>
      </td>
      <td>
        {user.canUpload === null ? (
          <span className="muted">—</span>
        ) : user.canUpload ? (
          <span className="badge badge--ok">يرفع العقود</span>
        ) : uploadsByRole ? (
          <span className="muted">{UPLOADS_AS_ADMINISTRATOR}</span>
        ) : (
          <span className="muted">لا</span>
        )}
      </td>
      <td ref={container}>
        {mode === 'idle' && (
          <div className="row-actions">
            {canSwitch &&
              (user.isActive ? (
                <button
                  type="button"
                  className="button"
                  aria-label={`إيقاف ${user.displayName}`}
                  disabled={busy}
                  onClick={(event) => {
                    remember(event)
                    setProblem(null)
                    setMode('confirm-off')
                  }}
                >
                  إيقاف
                </button>
              ) : (
                <button
                  type="button"
                  className="button"
                  aria-label={`تفعيل ${user.displayName}`}
                  disabled={busy}
                  onClick={() => void change({ isActive: true }, `فُعّل ${user.displayName}.`)}
                >
                  تفعيل
                </button>
              ))}
            {canSwitch && (
              <button
                type="button"
                className="button"
                aria-label={`كلمة مرور مؤقتة للمستخدم ${user.displayName}`}
                onClick={(event) => {
                  remember(event)
                  setProblem(null)
                  setLoginName('')
                  setMode('password')
                }}
              >
                كلمة مرور مؤقتة
              </button>
            )}
            {canSwitch &&
              user.canUpload !== null &&
              (user.canUpload ? (
                <button
                  type="button"
                  className="button"
                  aria-label={`سحب صلاحية الرفع من ${user.displayName}`}
                  disabled={busy}
                  onClick={(event) => {
                    remember(event)
                    setProblem(null)
                    setMode('confirm-no-upload')
                  }}
                >
                  سحب صلاحية الرفع
                </button>
              ) : uploadsByRole ? null : (
                <button
                  type="button"
                  className="button"
                  aria-label={`منح صلاحية الرفع للمستخدم ${user.displayName}`}
                  disabled={busy}
                  onClick={() => void change({ canUpload: true }, `مُنح ${user.displayName} صلاحية رفع العقود.`)}
                >
                  منح صلاحية الرفع
                </button>
              ))}
            {canSetCities && (
              <button
                type="button"
                className="button"
                aria-label={`تعديل المدن للمستخدم ${user.displayName}`}
                onClick={(event) => {
                  remember(event)
                  setProblem(null)
                  setChosen(user.cities.map((city) => city.id))
                  setMode('cities')
                }}
              >
                تعديل المدن
              </button>
            )}
          </div>
        )}
        {mode === 'confirm-off' && (
          <ConfirmStep
            question={`إيقاف ${user.displayName}؟ تنتهي كل جلساته الآن، ولن يتمكن من تسجيل الدخول حتى يُفعَّل من جديد.`}
            confirmLabel="تأكيد الإيقاف"
            onConfirm={() => void change({ isActive: false }, `أُوقف ${user.displayName}.`)}
            onCancel={() => {
              setMode('idle')
            }}
          />
        )}
        {mode === 'confirm-no-upload' && (
          <ConfirmStep
            question={
              keepsUploadByRole
                ? `سحب منحة الرفع الإضافية من ${user.displayName}؟ يبقى قادرًا على رفع العقود ضمن دور مسؤول النظام.`
                : `سحب صلاحية رفع العقود من ${user.displayName}؟ لن يتمكن من الرفع ولا من رؤية حالة ملفاته المرفوعة.`
            }
            confirmLabel="تأكيد السحب"
            onConfirm={() =>
              void change(
                { canUpload: false },
                keepsUploadByRole
                  ? `سُحبت منحة الرفع الإضافية من ${user.displayName}. يبقى الرفع متاحًا له ضمن دور مسؤول النظام.`
                  : `سُحبت صلاحية رفع العقود من ${user.displayName}.`,
              )
            }
            onCancel={() => {
              setMode('idle')
            }}
          />
        )}
        {mode === 'password' && (
          <form className="row-form" onSubmit={(event) => void makePassword(event)}>
            <p className="muted">
              ينشئ الخادم كلمة مرور مؤقتة تظهر لك مرة واحدة. تنتهي كل جلسات المستخدم الآن، وعليه تغييرها
              عند أول تسجيل دخول.
            </p>
            <label className="field">
              <span>اسم الدخول</span>
              <input
                className="form__input"
                dir="ltr"
                autoComplete="off"
                spellCheck={false}
                required
                value={loginName}
                disabled={busy}
                onChange={(event) => {
                  setLoginName(event.target.value)
                }}
              />
            </label>
            <button type="submit" className="button button--primary" disabled={busy}>
              إنشاء كلمة المرور
            </button>
            <button
              type="button"
              className="button"
              // The request cannot be taken back once sent: cancel only before or after it.
              disabled={busy}
              onClick={() => {
                setMode('idle')
                setProblem(null)
              }}
            >
              إلغاء
            </button>
          </form>
        )}
        {mode === 'cities' && (
          <form className="row-form" onSubmit={saveCities}>
            <fieldset id={groupId} className="checks" disabled={busy}>
              <legend>مدن {user.displayName}</legend>
              {options.map((city) => (
                <label key={city.id} className="checks__item">
                  <input
                    type="checkbox"
                    checked={chosen.includes(city.id)}
                    onChange={(event) => {
                      const checked = event.target.checked
                      setChosen((current) =>
                        checked ? [...current, city.id] : current.filter((id) => id !== city.id),
                      )
                    }}
                  />{' '}
                  {city.nameAr}
                </label>
              ))}
            </fieldset>
            <button type="submit" className="button button--primary" disabled={busy}>
              حفظ المدن
            </button>
            <button
              type="button"
              className="button"
              onClick={() => {
                setMode('idle')
              }}
            >
              إلغاء
            </button>
          </form>
        )}
        {problem !== null && (
          <p className="problem" role="alert">
            {problem}
          </p>
        )}
      </td>
    </tr>
  )
}

/**
 * Users and their cities. Switching a user on or off needs `user:manage`, setting cities
 * `user:manage_cities`; the buttons follow /me, and the server checks each field again.
 */
export function UsersScreen({ me, onSessionEnded }: { readonly me: Me; readonly onSessionEnded: () => void }) {
  const canSwitch = hasAnyPermission(me, [PERMISSION.userManage])
  const canSetCities = hasAnyPermission(me, [PERMISSION.userManageCities])
  const { data, reload } = useAdminData(
    canSetCities ? readUsersAndCities : readUsersOnly,
    onSessionEnded,
  )
  const [notice, setNotice] = useState<string | null>(null)
  const [noticeRound, setNoticeRound] = useState(0)
  const [query, setQuery] = useState('')
  // One-time passwords waiting to be delivered, oldest first: a second request that finishes
  // while the first is still shown waits its turn instead of replacing it. Each is dropped when
  // its dialog closes. Never in storage or the address.
  const [reveals, setReveals] = useState<readonly { secret: TemporaryPassword; displayName: string }[]>([])
  const reveal = reveals[0] ?? null
  // By display name or role: the list has no login name (frontend-api-needs.md, admin users).
  const needle = query.trim().toLowerCase()
  const shown =
    data.state === 'ready'
      ? data.data.users.filter(
          (user) =>
            needle === '' ||
            user.displayName.toLowerCase().includes(needle) ||
            user.roles.some((role) => role.toLowerCase().includes(needle)),
        )
      : []

  function done(message: string) {
    setNoticeRound((count) => count + 1)
    setNotice(message)
    reload()
  }

  return (
    <section className="admin__panel" aria-labelledby="users-title" aria-busy={data.state === 'loading'}>
      {reveal !== null && (
        // Modal: the backdrop covers the whole page (no click reaches it), Tab stays in the
        // dialog, and the panel behind is inert. Closing drops the password.
        <div className="modal-backdrop">
          <PasswordReveal
            key={reveal.secret.temporaryPassword}
            secret={reveal.secret}
            displayName={reveal.displayName}
            onClose={() => {
              const name = reveal.displayName
              setReveals((queue) => queue.slice(1))
              done(`أُنشئت كلمة مرور مؤقتة لـ ${name}؛ انتهت جلساته.`)
            }}
          />
        </div>
      )}
      <div className="users__body" inert={reveal !== null}>
        <div className="panel__head">
        <h3 id="users-title" className="admin__subtitle">
          المستخدمون
        </h3>
        <SampleBadge data={data} label="قائمة المستخدمين" />
      </div>
      <p className="muted">
        تظهر المدن المسندة إلى كل مستخدم؛ لا يمنح الدور وحده رؤية أي عقد. صلاحية الرفع تسمح للمستخدم
        برفع العقود إلى مدنه فقط. لا يمكنك تعديل حسابك.
      </p>
      <DoneNotice message={notice} round={noticeRound} />
      <AdminLoadStatus data={data} what="قائمة المستخدمين" />
      {data.state === 'ready' && data.data.users.length === 0 && (
        <p className="muted">لا يوجد مستخدمون.</p>
      )}
      {data.state === 'ready' && data.data.users.length > 0 && (
        <label className="field users__search">
          <span>بحث بالاسم أو الدور</span>
          <input
            className="form__input"
            type="search"
            value={query}
            onChange={(event) => {
              setQuery(event.target.value)
            }}
          />
        </label>
      )}
      {data.state === 'ready' && data.data.users.length > 0 && shown.length === 0 && (
        <p className="muted" role="status">
          لا يوجد مستخدم مطابق.
        </p>
      )}
      {data.state === 'ready' && shown.length > 0 && (
        <div className="table-scroll">
          <table className="table">
            <caption className="visually-hidden">المستخدمون والمدن المسندة إليهم</caption>
            <thead>
              <tr>
                <th scope="col">المستخدم</th>
                <th scope="col">الحالة</th>
                <th scope="col">المدن</th>
                <th scope="col">الأدوار</th>
                <th scope="col">رفع العقود</th>
                <th scope="col">الإجراءات</th>
              </tr>
            </thead>
            <tbody>
              {shown.map((user) => (
                <UserRow
                  key={user.id}
                  port={data.port}
                  user={user}
                  grantable={data.data.cities}
                  canSwitch={canSwitch}
                  canSetCities={canSetCities}
                  onDone={done}
                  onPassword={(secret, displayName) => {
                    setReveals((queue) => [...queue, { secret, displayName }])
                  }}
                  onSessionEnded={onSessionEnded}
                />
              ))}
            </tbody>
          </table>
        </div>
      )}
      </div>
    </section>
  )
}
