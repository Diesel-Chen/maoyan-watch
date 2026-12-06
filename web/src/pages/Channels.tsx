import { useCallback, useEffect, useState } from 'react'
import { ApiError, api, type Channel, type ChannelKind } from '../lib/api'

// 字段声明集中在这里，加新渠道只改这一处（后端 core/notify.py 的 SPECS 是对应的权威）
type FieldSpec = {
  key: string
  label: string
  type?: 'text' | 'password' | 'number' | 'select'
  options?: string[]
  placeholder?: string
  hint?: string
}

const FIELDS: Record<ChannelKind, FieldSpec[]> = {
  feishu: [
    { key: 'webhook', label: 'Webhook 地址', type: 'password',
      placeholder: 'https://open.feishu.cn/open-apis/bot/v2/hook/…',
      hint: '群设置 → 群机器人 → 自定义机器人' },
  ],
  dingtalk: [
    { key: 'webhook', label: 'Webhook 地址', type: 'password',
      placeholder: 'https://oapi.dingtalk.com/robot/send?access_token=…' },
    { key: 'secret', label: '加签密钥', type: 'password', placeholder: 'SEC…',
      hint: '安全设置必须选「加签」，关键词模式不支持' },
  ],
  email: [
    { key: 'smtp_host', label: 'SMTP 服务器', placeholder: 'smtp.example.com' },
    { key: 'smtp_port', label: '端口', type: 'number', placeholder: '465' },
    { key: 'security', label: '加密方式', type: 'select', options: ['ssl', 'starttls', 'none'],
      hint: '465 通常用 ssl，587 用 starttls' },
    { key: 'username', label: '登录账号', placeholder: 'you@example.com' },
    { key: 'password', label: '密码 / 授权码', type: 'password',
      hint: '多数邮箱服务要用「授权码」而不是登录密码' },
    { key: 'from_addr', label: '发件地址', placeholder: 'you@example.com' },
    { key: 'from_name', label: '发件人名称', placeholder: 'IMAX 排片监控' },
    { key: 'to_addrs', label: '收件人', placeholder: 'a@x.com, b@y.com',
      hint: '多个地址用逗号分隔' },
  ],
}

const KIND_LABEL: Record<ChannelKind, string> = {
  feishu: '飞书', dingtalk: '钉钉', email: '邮件',
}

function fmt(ts: string | null): string {
  if (!ts) return '—'
  const d = new Date(ts)
  return Number.isNaN(d.getTime()) ? ts : new Intl.DateTimeFormat('zh-CN', {
    timeZone: 'Asia/Shanghai', hour12: false,
    month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit',
  }).format(d)
}

function ChannelForm({ kind, initial, onCancel, onSaved }: {
  kind: ChannelKind
  initial?: Channel
  onCancel: () => void
  onSaved: () => void
}) {
  const [name, setName] = useState(initial?.name ?? KIND_LABEL[kind] + '通知')
  const [values, setValues] = useState<Record<string, string>>(() => {
    const seed: Record<string, string> = {}
    for (const f of FIELDS[kind]) {
      const v = (initial?.config as Record<string, unknown> | undefined)?.[f.key]
      seed[f.key] = v == null ? '' : String(v)
    }
    if (!initial && kind === 'email') { seed.smtp_port ||= '465'; seed.security ||= 'ssl' }
    return seed
  })
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    setError(''); setBusy(true)
    const config: Record<string, string> = {}
    for (const [k, v] of Object.entries(values)) if (v !== '') config[k] = v
    try {
      if (initial) await api.patch(`/api/channels/${initial.id}`, { name, config })
      else await api.post('/api/channels', { kind, name, config, enabled: true })
      onSaved()
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '保存失败')
    } finally { setBusy(false) }
  }

  return (
    <form className="chan-form" onSubmit={submit}>
      <h3>{initial ? `编辑「${initial.name}」` : `新增${KIND_LABEL[kind]}渠道`}</h3>
      {error && <div className="alert err">{error}</div>}
      <div className="field">
        <label>渠道名称</label>
        <input value={name} onChange={(e) => setName(e.target.value)} />
      </div>
      {FIELDS[kind].map((f) => (
        <div className="field" key={f.key}>
          <label>{f.label}</label>
          {f.type === 'select' ? (
            <select value={values[f.key] ?? ''}
                    onChange={(e) => setValues((v) => ({ ...v, [f.key]: e.target.value }))}>
              {f.options!.map((o) => <option key={o} value={o}>{o}</option>)}
            </select>
          ) : (
            <input type={f.type === 'number' ? 'number' : f.type === 'password' ? 'text' : 'text'}
                   value={values[f.key] ?? ''} placeholder={f.placeholder}
                   onChange={(e) => setValues((v) => ({ ...v, [f.key]: e.target.value }))} />
          )}
          {f.hint && <div className="field-hint">{f.hint}</div>}
        </div>
      ))}
      {initial && (
        <div className="field-hint" style={{ marginBottom: 12 }}>
          敏感字段显示为掩码（如 <code>SEC70500····d48d</code>）。
          不改就原样留着，要换新值直接覆盖输入。
        </div>
      )}
      <div className="chan-actions">
        <button className="btn" type="submit" disabled={busy}>{busy ? '保存中…' : '保存'}</button>
        <button className="btn ghost" type="button" onClick={onCancel}>取消</button>
      </div>
    </form>
  )
}

export function Channels() {
  const [data, setData] = useState<{ channels: Channel[]; kinds: ChannelKind[] } | null>(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)
  const [adding, setAdding] = useState<ChannelKind | null>(null)
  const [editing, setEditing] = useState<Channel | null>(null)
  const [note, setNote] = useState('')

  const load = useCallback(() => {
    setLoading(true)
    api.get<{ channels: Channel[]; kinds: ChannelKind[] }>('/api/channels')
      .then(setData).catch((e) => setError(e.message)).finally(() => setLoading(false))
  }, [])
  useEffect(load, [load])

  async function act(fn: () => Promise<unknown>, okMsg: string) {
    setNote('')
    try { await fn(); setNote(okMsg); load() }
    catch (e) { setNote(e instanceof ApiError ? `失败：${e.message}` : '操作失败') }
  }

  const channels = data?.channels ?? []

  return (
    <div className="panel">
      <div className="panel-head">
        <h2>通知渠道</h2>
        <div className="grow" />
        {(data?.kinds ?? []).map((k) => (
          <button key={k} className="btn ghost"
                  onClick={() => { setEditing(null); setAdding(k) }}>+ {KIND_LABEL[k]}</button>
        ))}
      </div>

      {note && <div className={note.startsWith('失败') ? 'alert err' : 'alert ok'}
                    style={{ margin: 16 }}>{note}</div>}

      {(adding || editing) && (
        <div className="chan-form-wrap">
          <ChannelForm kind={editing ? editing.kind : adding!} initial={editing ?? undefined}
                       onCancel={() => { setAdding(null); setEditing(null) }}
                       onSaved={() => { setAdding(null); setEditing(null); setNote('已保存'); load() }} />
        </div>
      )}

      {loading && <div className="loading">加载中…</div>}
      {error && <div className="empty">加载失败：{error}</div>}
      {!loading && !error && channels.length === 0 && (
        <div className="empty">还没有配置任何渠道，监控发现新增场次时不会通知任何人。</div>
      )}

      {channels.length > 0 && (
        <div className="table-scroll">
          <table>
            <thead><tr>
              <th>名称</th><th>类型</th><th>状态</th>
              <th className="num">已送达</th><th className="num">待发</th>
              <th>最近成功</th><th className="wrap">最近错误</th><th>操作</th>
            </tr></thead>
            <tbody>{channels.map((c) => (
              <tr key={c.id}>
                <td>{c.name}</td>
                <td>{KIND_LABEL[c.kind]}</td>
                <td><span className={c.enabled ? 'badge ok' : 'badge base'}>
                  {c.enabled ? '启用' : '停用'}</span></td>
                <td className="num">{c.sent_count}</td>
                <td className="num">{c.queued_count}</td>
                <td>{fmt(c.last_ok_at)}</td>
                <td className="wrap">{c.last_error
                  ? <span className="badge err">{c.last_error}</span> : '—'}</td>
                <td>
                  <div className="chan-row-actions">
                    <button className="btn ghost" onClick={() => { setAdding(null); setEditing(c) }}>编辑</button>
                    <button className="btn ghost"
                            onClick={() => act(() => api.post(`/api/channels/${c.id}/test`),
                                               `已向「${c.name}」发送测试消息`)}>测试</button>
                    <button className="btn ghost"
                            onClick={() => act(() => api.patch(`/api/channels/${c.id}`,
                                                               { enabled: !c.enabled }),
                                               c.enabled ? '已停用' : '已启用')}>
                      {c.enabled ? '停用' : '启用'}</button>
                    <button className="btn ghost danger"
                            onClick={() => { if (confirm(`删除渠道「${c.name}」？已发历史会保留。`))
                              act(() => api.del(`/api/channels/${c.id}`), '已删除') }}>删除</button>
                  </div>
                </td>
              </tr>
            ))}</tbody>
          </table>
        </div>
      )}

      <div className="pager" style={{ justifyContent: 'flex-start' }}>
        停用渠道时它的待发队列会原样留着，重新启用后补发；删除渠道则那些待发消息再也投不出去。
      </div>
    </div>
  )
}
