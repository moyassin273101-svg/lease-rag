import { useCallback, useEffect, useState } from 'react'
import { BrowserRouter, Navigate, Route, Routes } from 'react-router'

import { fetchMe, type Me } from './api/session'
import {
  canManageAdmin,
  canReadContracts,
  canSearch,
  canUseChat,
  hasAnyPermission,
  PERMISSION,
} from './auth/permissions'
import { Account } from './components/Account'
import { ChangePasswordScreen } from './components/ChangePasswordScreen'
import { ContractsList } from './components/ContractsList'
import { Header } from './components/Header'
import { LoginScreen } from './components/LoginScreen'
import { MainNav } from './components/MainNav'
import { AdminIndex, AdminPage } from './screens/AdminPage'
import { ChatScreen } from './screens/ChatScreen'
import { CityListScreen } from './screens/CityListScreen'
import { ContractDetailScreen } from './screens/ContractDetail'
import { NoPermission, NotFound } from './screens/Messages'
import { NeedsAttention } from './screens/NeedsAttention'
import { PendingCityQueue } from './screens/PendingCityQueue'
import { SearchScreen } from './screens/SearchScreen'
import { UsersScreen } from './screens/UsersScreen'

type Session =
  | { state: 'loading' }
  | { state: 'anonymous' }
  | { state: 'error' }
  | { state: 'signed-in'; me: Me }

/**
 * The application shell. The routes are Login, Contracts, Chat, and Admin; the server keeps
 * deciding what each route may return. The session is asked for once on load and again after a
 * login; logout drops it.
 */
export function App() {
  return (
    <BrowserRouter>
      <AppShell />
    </BrowserRouter>
  )
}

function AppShell() {
  const [session, setSession] = useState<Session>({ state: 'loading' })
  // Raised after a login to ask the server again who is signed in.
  const [check, setCheck] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    let active = true
    void fetchMe(controller.signal).then((result) => {
      if (!active) {
        return
      }
      if (result.kind === 'ok') {
        setSession({ state: 'signed-in', me: result.data })
      } else if (result.kind === 'unauthorized') {
        setSession({ state: 'anonymous' })
      } else {
        setSession({ state: 'error' })
      }
    })
    return () => {
      active = false
      controller.abort()
    }
  }, [check])

  const signedIn = useCallback(() => {
    setCheck((count) => count + 1)
  }, [])
  const signedOut = useCallback(() => {
    setSession({ state: 'anonymous' })
  }, [])

  return (
    <div className="shell">
      <Header />
      {session.state === 'signed-in' && session.me.mustChangePassword ? (
        // P-18: a temporary password. The server refuses everything but /me, the change and
        // logout until it is replaced, so nothing else is shown.
        <main className="shell__main">
          <Account me={session.me} onSignedOut={signedOut} />
          <ChangePasswordScreen required onChanged={signedIn} onSessionEnded={signedOut} />
        </main>
      ) : session.state === 'signed-in' ? (
        <div className="shell__body">
          <MainNav me={session.me} />
          <main className="shell__main">
            <Account me={session.me} onSignedOut={signedOut} />
            <SignedInRoutes me={session.me} onSessionEnded={signedOut} />
          </main>
        </div>
      ) : (
        <main className="shell__main">
          {session.state === 'loading' && <p className="muted">جارٍ التحميل…</p>}
          {session.state === 'error' && (
            <p className="problem" role="alert">
              تعذّر الاتصال بالخادم.
            </p>
          )}
          {session.state === 'anonymous' && (
            <Routes>
              <Route path="/login" element={<LoginScreen onSignedIn={signedIn} />} />
              <Route path="*" element={<Navigate to="/login" replace />} />
            </Routes>
          )}
        </main>
      )}
    </div>
  )
}

function SignedInRoutes({ me, onSessionEnded }: { me: Me; onSessionEnded: () => void }) {
  return (
    <Routes>
      <Route path="/" element={<Navigate to="/contracts" replace />} />
      <Route path="/login" element={<Navigate to="/contracts" replace />} />
      <Route
        path="/account/password"
        element={
          <ChangePasswordScreen
            required={false}
            onChanged={() => {}}
            onSessionEnded={onSessionEnded}
          />
        }
      />
      <Route
        path="/contracts"
        element={
          canReadContracts(me) ? (
            <ContractsList onSessionEnded={onSessionEnded} />
          ) : (
            <NoPermission />
          )
        }
      />
      <Route
        path="/contracts/:id"
        element={
          canReadContracts(me) ? (
            <ContractDetailScreen
              onSessionEnded={onSessionEnded}
              showVersions={hasAnyPermission(me, [PERMISSION.contractAssignCity])}
            />
          ) : (
            <NoPermission />
          )
        }
      />
      <Route
        path="/search"
        element={
          canSearch(me) ? <SearchScreen onSessionEnded={onSessionEnded} /> : <NoPermission />
        }
      />
      <Route
        path="/chat"
        element={canUseChat(me) ? <ChatScreen onSessionEnded={onSessionEnded} /> : <NoPermission />}
      />
      <Route path="/admin" element={canManageAdmin(me) ? <AdminPage me={me} /> : <NoPermission />}>
        <Route index element={<AdminIndex me={me} />} />
        <Route
          path="pending"
          element={
            hasAnyPermission(me, [PERMISSION.contractAssignCity]) ? (
              <PendingCityQueue onSessionEnded={onSessionEnded} />
            ) : (
              <NoPermission />
            )
          }
        />
        <Route
          path="attention"
          element={
            hasAnyPermission(me, [PERMISSION.contractAssignCity]) ? (
              <NeedsAttention onSessionEnded={onSessionEnded} />
            ) : (
              <NoPermission />
            )
          }
        />
        <Route
          path="cities"
          element={
            hasAnyPermission(me, [PERMISSION.cityManage]) ? (
              <CityListScreen onSessionEnded={onSessionEnded} />
            ) : (
              <NoPermission />
            )
          }
        />
        <Route
          path="users"
          element={
            hasAnyPermission(me, [PERMISSION.userManage, PERMISSION.userManageCities]) ? (
              <UsersScreen me={me} onSessionEnded={onSessionEnded} />
            ) : (
              <NoPermission />
            )
          }
        />
      </Route>
      <Route path="*" element={<NotFound />} />
    </Routes>
  )
}
