import { useCallback, useEffect, useRef, useState } from 'react'
import { BrowserRouter, Navigate, Route, Routes } from 'react-router'

import { fetchMe, type Me } from './api/session'
import {
  canManageAdmin,
  canReadContracts,
  canSearch,
  canUpload,
  canUseChat,
  hasAnyPermission,
  PERMISSION,
} from './auth/permissions'
import { Account } from './components/Account'
import { ChangePasswordScreen } from './components/ChangePasswordScreen'
import { ContractsList } from './components/ContractsList'
import { Header } from './components/Header'
import { HealthIndicator } from './components/HealthIndicator'
import { LoginScreen } from './components/LoginScreen'
import { Logo } from './components/Logo'
import { MainNav } from './components/MainNav'
import { AdminContractsScreen } from './screens/AdminContractsScreen'
import { AdminUploadsScreen } from './screens/AdminUploadsScreen'
import { AdminIndex, AdminPage } from './screens/AdminPage'
import { ChatPage } from './screens/ChatPage'
import { CityListScreen } from './screens/CityListScreen'
import { ContractDetailScreen } from './screens/ContractDetail'
import { NoPermission, NotFound } from './screens/Messages'
import { NeedsAttention } from './screens/NeedsAttention'
import { PendingCityQueue } from './screens/PendingCityQueue'
import { SearchScreen } from './screens/SearchScreen'
import { TermsScreen } from './screens/TermsScreen'
import { UploadsScreen } from './screens/UploadsScreen'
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
  // Raised by logout: a /me answer from before it must not bring the signed-in shell back.
  const generation = useRef(0)

  useEffect(() => {
    const controller = new AbortController()
    const mine = generation.current
    let active = true
    void fetchMe(controller.signal).then((result) => {
      if (!active || mine !== generation.current) {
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
    generation.current += 1
    setSession({ state: 'anonymous' })
  }, [])

  return session.state === 'signed-in' && session.me.mustChangePassword ? (
    // P-18: a temporary password. The server refuses everything but /me, the change and logout
    // until it is replaced, so no menu and no other screen are shown.
    <div className="shell shell--app">
      <aside className="sidebar">
        <Logo size="sm" />
      </aside>
      <div className="shell__content">
        <Header>
          <Account me={session.me} onSignedOut={signedOut} />
        </Header>
        <main className="shell__main login-main">
          <ChangePasswordScreen required onChanged={signedIn} onSessionEnded={signedOut} />
        </main>
      </div>
    </div>
  ) : session.state === 'signed-in' ? (
    <div className="shell shell--app">
      <aside className="sidebar">
        <Logo size="sm" />
        <MainNav me={session.me} />
      </aside>
      <div className="shell__content">
        <Header>
          <Account me={session.me} onSignedOut={signedOut} />
        </Header>
        <main className="shell__main">
          <SignedInRoutes me={session.me} onSessionEnded={signedOut} />
        </main>
      </div>
    </div>
  ) : session.state === 'loading' ? (
    // A neutral frame while the session is asked for: no login panel flashes for a signed-in user.
    <div className="shell">
      <header className="topbar">
        <h1 className="visually-hidden">مساعد عقود الإيجار</h1>
      </header>
      <main className="shell__main">
        <p className="muted">جارٍ التحميل…</p>
      </main>
    </div>
  ) : (
    <div className="shell shell--login">
      <header className="login-hero">
        <Logo size="lg" />
        <h1 className="login-hero__title">مساعد عقود الإيجار</h1>
        <p className="login-hero__tagline">
          ابحث في عقود مدينتك واسأل عنها، وكل إجابة معها رقم العقد والصفحة.
        </p>
        <HealthIndicator />
      </header>
      <main className="shell__main login-main">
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
              canConfirmTerms={hasAnyPermission(me, [PERMISSION.contractConfirmTerms])}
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
        path="/uploads"
        element={canUpload(me) ? <UploadsScreen me={me} onSessionEnded={onSessionEnded} /> : <NoPermission />}
      />
      <Route
        path="/chat/:conversationId?"
        element={canUseChat(me) ? <ChatPage onSessionEnded={onSessionEnded} /> : <NoPermission />}
      />
      <Route
        path="/admin"
        element={canManageAdmin(me) ? <AdminPage me={me} /> : <NoPermission />}
      >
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
          path="uploads"
          element={
            hasAnyPermission(me, [PERMISSION.contractAssignCity]) ? (
              <AdminUploadsScreen onSessionEnded={onSessionEnded} />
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
          path="terms"
          element={
            hasAnyPermission(me, [PERMISSION.contractConfirmTerms]) ? (
              <TermsScreen onSessionEnded={onSessionEnded} />
            ) : (
              <NoPermission />
            )
          }
        />
        <Route
          path="cities"
          element={
            hasAnyPermission(me, [PERMISSION.cityManage]) ? <CityListScreen onSessionEnded={onSessionEnded} /> : <NoPermission />
          }
        />
        <Route
          path="contracts"
          element={
            hasAnyPermission(me, [PERMISSION.contractReadDetails]) ? (
              <AdminContractsScreen me={me} onSessionEnded={onSessionEnded} />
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
