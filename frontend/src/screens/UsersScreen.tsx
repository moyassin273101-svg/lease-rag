import { useId, useState, type SyntheticEvent } from 'react'

import type { ApiResult } from '../api/client'
import type { City, Me } from '../api/session'
import { hasAnyPermission, PERMISSION } from '../auth/permissions'
import type { AdminPort, AdminUser, UserChange } from '../ports/admin'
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
  /** Cities that can be granted, or `null` when the caller may not list them (see F-121). */
  readonly cities: readonly City[] | null
}

async function readUsers(port: AdminPort, signal: AbortSignal): Promise<ApiResult<UsersData>> {
  const [users, cities] = await Promise.all([
    port.listUsers(signal),
    port.listAssignableCities(signal),
  ])
  if (users.kind !== 'ok') {
    return users
  }
  // A 401 ends the session; only a refusal of the list falls back to removal only.
  if (cities.kind === 'unauthorized') {
    return cities
  }
  return { kind: 'ok', data: { users: users.data, cities: cities.kind === 'ok' ? cities.data : null } }
}

const USER_TEXTS = {
  conflict: 'لا يمكن تنفيذ التغيير: لن يبقى أي مستخدم نشط يستطيع إدارة المستخدمين.',
  invalid: 'إحدى القيم غير صالحة.',
  notFound: 'المستخدم أو إحدى المدن غير موجودة أو خارج صلاحيتك.',
}

interface UserRowProps {
  readonly port: AdminPort
  readonly user: AdminUser
  readonly grantable: readonly City[] | null
  readonly canSwitch: boolean
  readonly canSetCities: boolean
  readonly onDone: (message: string) => void
  readonly onSessionEnded: () => void
}

function UserRow({ port, user, grantable, canSwitch, canSetCities, onDone, onSessionEnded }: UserRowProps) {
  const groupId = useId()
  const [mode, setMode] = useState<'idle' | 'confirm-off' | 'cities'>('idle')
  const [chosen, setChosen] = useState<readonly string[]>(user.cities.map((city) => city.id))
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  const { container, remember } = useFocusReturn<HTMLTableCellElement>(mode === 'idle')

  // The user's own cities stay in the list even when the catalogue does not offer them
  // (an inactive city, or no permission to list cities): they can still be removed.
  const options = [
    ...user.cities,
    ...(grantable ?? []).filter((city) => !user.cities.some((held) => held.id === city.id)),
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
      setProblem(failureText(result, USER_TEXTS))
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
            {canSetCities && (
              <button
                type="button"
                className="button"
                aria-label={`تعديل مدن ${user.displayName}`}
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
            question={`إيقاف ${user.displayName}؟ لن يتمكن من تسجيل الدخول حتى يُفعَّل من جديد.`}
            confirmLabel="تأكيد الإيقاف"
            onConfirm={() => void change({ isActive: false }, `أُوقف ${user.displayName}.`)}
            onCancel={() => {
              setMode('idle')
            }}
          />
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
              {grantable === null && (
                <p className="form__hint">
                  لا يمكن عرض قائمة المدن لحسابك؛ يمكنك إزالة مدن هذا المستخدم فقط.
                </p>
              )}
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
  const { data, reload } = useAdminData(readUsers, onSessionEnded)
  const [notice, setNotice] = useState<string | null>(null)
  const [noticeRound, setNoticeRound] = useState(0)
  const canSwitch = hasAnyPermission(me, [PERMISSION.userManage])
  const canSetCities = hasAnyPermission(me, [PERMISSION.userManageCities])

  function done(message: string) {
    setNoticeRound((count) => count + 1)
    setNotice(message)
    reload()
  }

  return (
    <section className="admin__panel" aria-labelledby="users-title" aria-busy={data.state === 'loading'}>
      <div className="panel__head">
        <h3 id="users-title" className="admin__subtitle">
          المستخدمون
        </h3>
        <SampleBadge data={data} label="قائمة المستخدمين" />
      </div>
      <p className="muted">
        تظهر المدن المسندة إلى كل مستخدم؛ لا يمنح الدور وحده رؤية أي عقد. لا يمكنك تعديل حسابك.
      </p>
      <DoneNotice message={notice} round={noticeRound} />
      <AdminLoadStatus data={data} what="قائمة المستخدمين" />
      {data.state === 'ready' && data.data.users.length === 0 && (
        <p className="muted">لا يوجد مستخدمون.</p>
      )}
      {data.state === 'ready' && data.data.users.length > 0 && (
        <div className="table-scroll">
          <table className="table">
            <caption className="visually-hidden">المستخدمون والمدن المسندة إليهم</caption>
            <thead>
              <tr>
                <th scope="col">المستخدم</th>
                <th scope="col">الحالة</th>
                <th scope="col">المدن</th>
                <th scope="col">الأدوار</th>
                <th scope="col">الإجراءات</th>
              </tr>
            </thead>
            <tbody>
              {data.data.users.map((user) => (
                <UserRow
                  key={user.id}
                  port={data.port}
                  user={user}
                  grantable={data.data.cities}
                  canSwitch={canSwitch}
                  canSetCities={canSetCities}
                  onDone={done}
                  onSessionEnded={onSessionEnded}
                />
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}
