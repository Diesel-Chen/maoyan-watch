// 统一的 API 客户端。会话走 httpOnly cookie，所以请求一律带 credentials。
export type User = { id: number; email: string; display_name: string }

export class ApiError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    ...init,
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json', ...(init?.headers || {}) },
  })
  const text = await res.text()
  const body = text ? JSON.parse(text) : {}
  if (!res.ok) throw new ApiError(res.status, body.error || `请求失败（${res.status}）`)
  return body as T
}

export const api = {
  get: <T,>(path: string) => call<T>(path),
  post: <T,>(path: string, data?: unknown) =>
    call<T>(path, { method: 'POST', body: JSON.stringify(data ?? {}) }),
  patch: <T,>(path: string, data?: unknown) =>
    call<T>(path, { method: 'PATCH', body: JSON.stringify(data ?? {}) }),
  del: <T,>(path: string) => call<T>(path, { method: 'DELETE' }),
}

export type ChannelKind = 'feishu' | 'dingtalk' | 'email'
export type Channel = {
  id: number; kind: ChannelKind; name: string; enabled: boolean
  config: Record<string, unknown>
  created_at: string; updated_at: string
  last_ok_at: string | null; last_error: string | null
  sent_count: number; queued_count: number; last_sent_at: string | null
}

export type Stats = {
  cinemas: number; movies: number; shows: number; new_shows: number
  catalog_items: number; sent: number; queued: number; orphaned: number
  channels: number; last_sellable_day: string | null
}
export type Cinema = {
  provider: string; id: string; name: string; hall_filter: string
  priority: number; enabled: boolean; url: string | null
  show_count: number; movie_count: number
}
export type Show = {
  provider: string; cinema_id: string; cinema_name: string; movie_id: string
  movie_name: string; release_date: string | null; release_kind: string | null
  day: string; start_time: string; hall: string; version: string
  first_seen: string; baseline: boolean
}
export type Movie = {
  provider: string; cinema_id: string; cinema_name: string; id: string; name: string
  first_seen: string; release_date: string | null; release_kind: string | null
  release_source: string | null; show_count: number
}
export type CatalogItem = {
  provider: string; cinema_id: string; cinema_name: string; id: string; name: string
  duration_min: number | null; info: string | null; cover: string | null
  first_seen: string; last_seen: string; removed_at: string | null
}
export type Notification = {
  id: number; provider: string; cinema_id: string; cinema_name: string | null
  kind: string; channel: string; channel_id: number | null; channel_name: string | null
  detected_at: string; sent_at: string | null; attempts: number; text: string
}
export type FetchEntry = {
  id: number; provider: string; cinema_id: string; cinema_name: string | null
  at: string; ok: boolean; tier: string | null; detail: string | null
  duration_ms: number | null
}
