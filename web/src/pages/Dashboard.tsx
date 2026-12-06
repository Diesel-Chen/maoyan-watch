import { useCallback, useEffect, useState } from 'react'
import { Channels } from './Channels'
import {
  api, type CatalogItem, type Cinema, type FetchEntry, type Movie,
  type Notification, type Show, type Stats,
} from '../lib/api'

type Tab = 'shows' | 'movies' | 'catalog' | 'notifications' | 'channels' | 'fetchlog' | 'cinemas'

const TABS: { key: Tab; label: string }[] = [
  { key: 'shows', label: '场次记录' },
  { key: 'movies', label: '影片' },
  { key: 'catalog', label: '科技馆片单' },
  { key: 'notifications', label: '通知' },
  { key: 'channels', label: '通知渠道' },
  { key: 'fetchlog', label: '采集日志' },
  { key: 'cinemas', label: '影院' },
]

// 这个项目的时间语义一律是北京时间（影院在上海），不能跟随浏览器所在时区显示。
const BJ_FMT = new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Shanghai', hour12: false,
  year: 'numeric', month: '2-digit', day: '2-digit',
  hour: '2-digit', minute: '2-digit',
})

function fmt(ts: string | null): string {
  if (!ts) return '—'
  const d = new Date(ts)
  return Number.isNaN(d.getTime()) ? ts : BJ_FMT.format(d)
}

function useFetch<T>(path: string, deps: unknown[] = []) {
  const [data, setData] = useState<T | null>(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)
  const load = useCallback(() => {
    setLoading(true)
    api.get<T>(path).then(setData).catch((e) => setError(e.message)).finally(() => setLoading(false))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps)
  useEffect(load, [load])
  return { data, error, loading, reload: load }
}

function State({ loading, error, empty }: { loading: boolean; error: string; empty: boolean }) {
  if (loading) return <div className="loading">加载中…</div>
  if (error) return <div className="empty">加载失败：{error}</div>
  if (empty) return <div className="empty">暂无记录</div>
  return null
}

function Tiles() {
  const { data } = useFetch<{ stats: Stats }>('/api/stats')
  const s = data?.stats
  const items: [string, string | number, string?][] = [
    ['影院', s?.cinemas ?? '—'],
    ['影片', s?.movies ?? '—'],
    ['场次总数', s?.shows ?? '—'],
    ['其中新增', s?.new_shows ?? '—', '非基线'],
    ['科技馆在映', s?.catalog_items ?? '—', '片单'],
    ['通知渠道', s?.channels ?? '—', '启用中'],
    ['已送达通知', s?.sent ?? '—'],
    ['待发队列', s?.queued ?? '—', s?.orphaned ? `${s.orphaned} 条无渠道` : undefined],
    ['可售到', s?.last_sellable_day ?? '—'],
  ]
  return (
    <div className="tiles">
      {items.map(([k, v, sub]) => (
        <div className="tile" key={k}>
          <div className="k">{k}</div>
          <div className="v">{v}</div>
          {sub && <div className="s">{sub}</div>}
        </div>
      ))}
    </div>
  )
}

function ShowsView() {
  const [cinemaId, setCinemaId] = useState('')
  const [movie, setMovie] = useState('')
  const [newOnly, setNewOnly] = useState(false)
  const [offset, setOffset] = useState(0)
  const limit = 100
  const { data: cin } = useFetch<{ cinemas: Cinema[] }>('/api/cinemas')
  const query = `/api/shows?limit=${limit}&offset=${offset}` +
    (cinemaId ? `&cinema_id=${encodeURIComponent(cinemaId)}` : '') +
    (movie ? `&movie=${encodeURIComponent(movie)}` : '') +
    (newOnly ? '&new_only=true' : '')
  const { data, error, loading } = useFetch<{ shows: Show[]; total: number }>(query, [query])
  const rows = data?.shows ?? []
  const total = data?.total ?? 0

  return (
    <div className="panel">
      <div className="panel-head">
        <h2>场次记录</h2>
        <div className="grow" />
        <div className="filters">
          <select value={cinemaId} onChange={(e) => { setCinemaId(e.target.value); setOffset(0) }}>
            <option value="">全部影院</option>
            {(cin?.cinemas ?? []).filter((c) => c.provider === 'maoyan').map((c) => (
              <option key={c.id} value={c.id}>{c.name}</option>
            ))}
          </select>
          <input placeholder="影片名筛选" value={movie}
                 onChange={(e) => { setMovie(e.target.value); setOffset(0) }} />
          <label>
            <input type="checkbox" checked={newOnly}
                   onChange={(e) => { setNewOnly(e.target.checked); setOffset(0) }} />
            只看新增
          </label>
        </div>
      </div>
      <State loading={loading} error={error} empty={rows.length === 0} />
      {rows.length > 0 && (
        <div className="table-scroll">
          <table>
            <thead>
              <tr>
                <th>日期</th><th>时间</th><th>影片</th><th>影院</th>
                <th>影厅</th><th>版本</th><th>上映日期</th><th>首次发现</th><th>来源</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((s, i) => (
                <tr key={`${s.cinema_id}-${s.movie_id}-${s.day}-${s.start_time}-${s.hall}-${i}`}>
                  <td>{s.day}</td>
                  <td className="mono">{s.start_time}</td>
                  <td>{s.movie_name}</td>
                  <td>{s.cinema_name}</td>
                  <td>{s.hall}</td>
                  <td>{s.version}</td>
                  <td>{s.release_date ?? '—'}
                    {s.release_kind === 'rerelease' && ' （重映）'}</td>
                  <td>{fmt(s.first_seen)}</td>
                  <td>
                    <span className={s.baseline ? 'badge base' : 'badge new'}>
                      {s.baseline ? '基线' : '新增'}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <div className="pager">
        <span>共 {total} 条 · 第 {Math.floor(offset / limit) + 1} 页</span>
        <button className="btn ghost" disabled={offset === 0}
                onClick={() => setOffset(Math.max(0, offset - limit))}>上一页</button>
        <button className="btn ghost" disabled={offset + limit >= total}
                onClick={() => setOffset(offset + limit)}>下一页</button>
      </div>
    </div>
  )
}

function MoviesView() {
  const { data, error, loading } = useFetch<{ movies: Movie[] }>('/api/movies')
  const rows = data?.movies ?? []
  return (
    <div className="panel">
      <div className="panel-head"><h2>影片</h2></div>
      <State loading={loading} error={error} empty={rows.length === 0} />
      {rows.length > 0 && (
        <div className="table-scroll">
          <table>
            <thead><tr>
              <th>影片</th><th>影院</th><th className="num">场次</th>
              <th>上映日期</th><th>类型</th><th>来源</th><th>首次发现</th>
            </tr></thead>
            <tbody>{rows.map((m) => (
              <tr key={`${m.provider}-${m.cinema_id}-${m.id}`}>
                <td>{m.name}</td>
                <td>{m.cinema_name}</td>
                <td className="num">{m.show_count}</td>
                <td>{m.release_date ?? '—'}</td>
                <td>{m.release_kind === 'rerelease' ? '重映' : m.release_kind === 'release' ? '上映' : '—'}</td>
                <td><code>{m.release_source ?? '—'}</code></td>
                <td>{fmt(m.first_seen)}</td>
              </tr>
            ))}</tbody>
          </table>
        </div>
      )}
    </div>
  )
}

function CatalogView() {
  const { data, error, loading } = useFetch<{ items: CatalogItem[] }>('/api/catalog')
  const rows = data?.items ?? []
  return (
    <div className="panel">
      <div className="panel-head">
        <h2>科技馆片单</h2>
        <div className="grow" />
        <span className="who">接口不提供场次时间与余票，仅能监测片单变化</span>
      </div>
      <State loading={loading} error={error} empty={rows.length === 0} />
      {rows.length > 0 && (
        <div className="table-scroll">
          <table>
            <thead><tr>
              <th>影片</th><th>影厅</th><th className="num">时长</th>
              <th>状态</th><th>首次发现</th><th>最近在映</th>
            </tr></thead>
            <tbody>{rows.map((it) => (
              <tr key={`${it.cinema_id}-${it.id}`}>
                <td>{it.name}</td>
                <td>{it.cinema_name}</td>
                <td className="num">{it.duration_min ? `${it.duration_min} 分` : '—'}</td>
                <td><span className={it.removed_at ? 'badge base' : 'badge ok'}>
                  {it.removed_at ? '已下架' : '在映'}</span></td>
                <td>{fmt(it.first_seen)}</td>
                <td>{fmt(it.removed_at ?? it.last_seen)}</td>
              </tr>
            ))}</tbody>
          </table>
        </div>
      )}
    </div>
  )
}

function NotificationsView() {
  const { data, error, loading } = useFetch<{ notifications: Notification[] }>('/api/notifications')
  const rows = data?.notifications ?? []
  return (
    <div className="panel">
      <div className="panel-head"><h2>通知</h2></div>
      <State loading={loading} error={error} empty={rows.length === 0} />
      {rows.length > 0 && (
        <div className="table-scroll">
          <table>
            <thead><tr>
              <th>#</th><th>渠道</th><th>类型</th><th>影院</th>
              <th>状态</th><th className="num">尝试</th><th>发现时间</th><th className="wrap">内容</th>
            </tr></thead>
            <tbody>{rows.map((n) => (
              <tr key={n.id}>
                <td className="num">{n.id}</td>
                <td>{n.channel_name ?? (n.channel === 'feishu' ? '飞书'
                      : n.channel === 'email' ? '邮件' : '钉钉')}</td>
                <td>{n.kind === 'catalog' ? '片单变更' : '放票'}</td>
                <td>{n.cinema_name ?? n.cinema_id}</td>
                <td><span className={n.sent_at ? 'badge ok' : 'badge warn'}>
                  {n.sent_at ? '已送达' : '待发'}</span></td>
                <td className="num">{n.attempts}</td>
                <td>{fmt(n.detected_at)}</td>
                <td className="wrap"><pre className="pre">{n.text}</pre></td>
              </tr>
            ))}</tbody>
          </table>
        </div>
      )}
    </div>
  )
}

function FetchLogView() {
  const { data, error, loading, reload } = useFetch<{ entries: FetchEntry[] }>('/api/fetch-log')
  const rows = data?.entries ?? []
  return (
    <div className="panel">
      <div className="panel-head">
        <h2>采集日志</h2>
        <div className="grow" />
        <button className="btn ghost" onClick={reload}>刷新</button>
      </div>
      <State loading={loading} error={error} empty={rows.length === 0} />
      {rows.length > 0 && (
        <div className="table-scroll">
          <table>
            <thead><tr>
              <th>时间</th><th>影院</th><th>结果</th><th>档位</th>
              <th className="num">耗时</th><th className="wrap">详情</th>
            </tr></thead>
            <tbody>{rows.map((e) => (
              <tr key={e.id}>
                <td>{fmt(e.at)}</td>
                <td>{e.cinema_name ?? `${e.provider}:${e.cinema_id}`}</td>
                <td><span className={e.ok ? 'badge ok' : 'badge err'}>{e.ok ? 'ok' : '失败'}</span></td>
                <td>{e.tier ?? '—'}</td>
                <td className="num">{e.duration_ms != null ? `${e.duration_ms} ms` : '—'}</td>
                <td className="wrap">{e.detail ?? '—'}</td>
              </tr>
            ))}</tbody>
          </table>
        </div>
      )}
    </div>
  )
}

function CinemasView() {
  const { data, error, loading } = useFetch<{ cinemas: Cinema[] }>('/api/cinemas')
  const rows = data?.cinemas ?? []
  return (
    <div className="panel">
      <div className="panel-head"><h2>影院</h2></div>
      <State loading={loading} error={error} empty={rows.length === 0} />
      {rows.length > 0 && (
        <div className="table-scroll">
          <table>
            <thead><tr>
              <th>优先级</th><th>数据源</th><th>ID</th><th>名称</th>
              <th>厅筛选</th><th className="num">影片</th><th className="num">场次</th><th>链接</th>
            </tr></thead>
            <tbody>{rows.map((c) => (
              <tr key={`${c.provider}-${c.id}`}>
                <td>P{c.priority}</td>
                <td><code>{c.provider}</code></td>
                <td className="mono">{c.id}</td>
                <td>{c.name}</td>
                <td>{c.hall_filter || '—'}</td>
                <td className="num">{c.movie_count}</td>
                <td className="num">{c.show_count}</td>
                <td>{c.url ? <a href={c.url} target="_blank" rel="noreferrer">打开</a> : '—'}</td>
              </tr>
            ))}</tbody>
          </table>
        </div>
      )}
    </div>
  )
}

export function Dashboard() {
  const [tab, setTab] = useState<Tab>('shows')
  return (
    <>
      <Tiles />
      <div className="navtabs" role="tablist">
        {TABS.map((t) => (
          <button key={t.key} role="tab" aria-selected={tab === t.key}
                  onClick={() => setTab(t.key)} type="button">{t.label}</button>
        ))}
      </div>
      {tab === 'shows' && <ShowsView />}
      {tab === 'movies' && <MoviesView />}
      {tab === 'catalog' && <CatalogView />}
      {tab === 'notifications' && <NotificationsView />}
      {tab === 'channels' && <Channels />}
      {tab === 'fetchlog' && <FetchLogView />}
      {tab === 'cinemas' && <CinemasView />}
    </>
  )
}
