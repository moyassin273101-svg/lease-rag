import { ChatArea } from './components/ChatArea'
import { Header } from './components/Header'

export function App() {
  return (
    <div className="shell">
      <Header />
      <main className="shell__main">
        <ChatArea />
      </main>
    </div>
  )
}
