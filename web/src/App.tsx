import { useEffect, useState } from 'react'
import { api, type User } from './lib/api'
import { Login } from './pages/Login'
import { Dashboard } from './pages/Dashboard'

export function App() {
  const [user, setUser] = useState<User | null>(null)
  const [checked, setChecked] = useState(false)

  useEffect(() => {
    api.get<{ user: User }>('/api/auth/me')
      .then((r) => setUser(r.user))
      .catch(() => setUser(null))
      .finally(() => setChecked(true))
  }, [])

  async function logout() {
    await api.post('/api/auth/logout').catch(() => undefined)
    setUser(null)
  }

  if (!checked) return <div className="loading">加载中…</div>
  if (!user) return <Login onDone={setUser} />

  return (
    <div className="app">
      <header className="topbar">
        <span className="topbar-brand"><span aria-hidden="true">🎬</span> IMAX 排片监控</span>
        <div className="grow" />
        <span className="who">{user.display_name}</span>
        <button className="btn ghost" onClick={logout}>退出</button>
      </header>
      <main className="main"><Dashboard /></main>
    </div>
  )
}
