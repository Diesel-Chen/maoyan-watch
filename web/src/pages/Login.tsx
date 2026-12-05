import { useEffect, useMemo, useState } from 'react'
import { ApiError, api, type User } from '../lib/api'

type Mode = 'login' | 'register'

// 和后端 api/auth.py 的 password_problem 保持同一套规则；后端是权威，这里只是即时反馈。
function passwordKinds(pw: string): number {
  return [/[a-z]/, /[A-Z]/, /\d/, /[^\w\s]/].filter((re) => re.test(pw)).length
}
function passwordProblem(pw: string): string | null {
  if (pw.length < 10) return '密码至少 10 位'
  if (passwordKinds(pw) < 3) return '需包含小写、大写、数字、符号中的至少三类'
  return null
}
function emailProblem(email: string): string | null {
  return /^[^@\s]+@[^@\s.]+\.[^@\s]+$/.test(email) ? null : '邮箱格式不正确'
}

export function Login({ onDone }: { onDone: (u: User) => void }) {
  const [mode, setMode] = useState<Mode>('login')
  const [email, setEmail] = useState('')
  const [name, setName] = useState('')
  const [password, setPassword] = useState('')
  const [invite, setInvite] = useState('')
  const [inviteRequired, setInviteRequired] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [touched, setTouched] = useState<Record<string, boolean>>({})

  useEffect(() => {
    api.get<{ invite_required: boolean }>('/api/auth/config')
      .then((r) => setInviteRequired(r.invite_required))
      .catch(() => undefined)
  }, [])

  const kinds = useMemo(() => passwordKinds(password), [password])
  const emailErr = touched.email ? emailProblem(email) : null
  const pwErr = mode === 'register' && touched.password ? passwordProblem(password) : null

  const canSubmit =
    !busy && !emailProblem(email) && password.length > 0 &&
    (mode === 'login' ||
      (!passwordProblem(password) && name.trim().length > 0 &&
        (!inviteRequired || invite.trim().length > 0)))

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    setError('')
    setBusy(true)
    try {
      const path = mode === 'login' ? '/api/auth/login' : '/api/auth/register'
      const payload = mode === 'login'
        ? { email, password }
        : { email, password, display_name: name.trim(), invite_code: invite.trim() }
      const res = await api.post<{ user: User }>(path, payload)
      onDone(res.user)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '网络错误，请重试')
    } finally {
      setBusy(false)
    }
  }

  function switchMode(next: Mode) {
    setMode(next)
    setError('')
    setTouched({})
  }

  return (
    <div className="auth-shell">
      <div className="auth-card">
        <div className="auth-brand">
          <span className="auth-brand-mark" aria-hidden="true">🎬</span>
          <span className="auth-title">IMAX 排片监控</span>
        </div>
        <p className="auth-sub">上海重点 IMAX 影院的放票与片单变化，一处看全。</p>

        <div className="tabs" role="tablist">
          <button role="tab" aria-selected={mode === 'login'}
                  onClick={() => switchMode('login')} type="button">登录</button>
          <button role="tab" aria-selected={mode === 'register'}
                  onClick={() => switchMode('register')} type="button">注册</button>
        </div>

        {error && <div className="alert err" role="alert">{error}</div>}

        <form onSubmit={submit} noValidate>
          <div className="field">
            <label htmlFor="email">邮箱</label>
            <input id="email" type="email" value={email} autoComplete="email"
                   placeholder="you@example.com" aria-invalid={!!emailErr}
                   onChange={(e) => setEmail(e.target.value)}
                   onBlur={() => setTouched((t) => ({ ...t, email: true }))} />
            {emailErr && <div className="field-hint bad">{emailErr}</div>}
          </div>

          {mode === 'register' && (
            <div className="field">
              <label htmlFor="name">昵称</label>
              <input id="name" value={name} autoComplete="nickname" placeholder="怎么称呼你"
                     onChange={(e) => setName(e.target.value)} />
            </div>
          )}

          <div className="field">
            <label htmlFor="password">密码</label>
            <input id="password" type="password" value={password}
                   autoComplete={mode === 'login' ? 'current-password' : 'new-password'}
                   placeholder={mode === 'register' ? '至少 10 位，三类以上字符' : '········'}
                   aria-invalid={!!pwErr}
                   onChange={(e) => setPassword(e.target.value)}
                   onBlur={() => setTouched((t) => ({ ...t, password: true }))} />
            {mode === 'register' && (
              <>
                <div className="strength" aria-hidden="true">
                  {[1, 2, 3, 4].map((n) => (
                    <i key={n} className={password && kinds >= n ? `on-${kinds}` : ''} />
                  ))}
                </div>
                <div className={pwErr ? 'field-hint bad' : 'field-hint'}>
                  {pwErr || '小写、大写、数字、符号四类中至少三类'}
                </div>
              </>
            )}
          </div>

          {mode === 'register' && inviteRequired && (
            <div className="field">
              <label htmlFor="invite">邀请码</label>
              <input id="invite" value={invite} placeholder="向管理员索取"
                     onChange={(e) => setInvite(e.target.value)} />
              <div className="field-hint">本站不开放自由注册</div>
            </div>
          )}

          <button className="btn" type="submit" disabled={!canSubmit}>
            {busy ? '处理中…' : mode === 'login' ? '登录' : '创建账号'}
          </button>
        </form>
      </div>
    </div>
  )
}
