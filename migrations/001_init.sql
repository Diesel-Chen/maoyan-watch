-- 多影院 / 多 provider 的监控历史与通知队列。
-- provider 区分数据源语义：maoyan = 商业影院放票；sstm = 科技馆片单。

CREATE TABLE IF NOT EXISTS cinemas (
    provider    TEXT     NOT NULL,
    id          TEXT     NOT NULL,
    name        TEXT     NOT NULL,
    hall_filter TEXT     NOT NULL DEFAULT '',
    priority    SMALLINT NOT NULL DEFAULT 1,   -- 0 最高，吃最多请求预算
    enabled     BOOLEAN  NOT NULL DEFAULT TRUE,
    url         TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (provider, id)
);

CREATE TABLE IF NOT EXISTS movies (
    provider       TEXT NOT NULL,
    cinema_id      TEXT NOT NULL,
    id             TEXT NOT NULL,
    name           TEXT NOT NULL,
    first_seen     TIMESTAMPTZ NOT NULL,
    release_date   DATE,
    release_kind   TEXT,
    release_source TEXT,
    checked_at     TIMESTAMPTZ,
    PRIMARY KEY (provider, cinema_id, id)
);

-- 场次主键即去重依据：同一场次重复出现不会再次通知。
CREATE TABLE IF NOT EXISTS shows (
    provider   TEXT NOT NULL,
    cinema_id  TEXT NOT NULL,
    movie_id   TEXT NOT NULL,
    day        DATE NOT NULL,
    start_time TEXT NOT NULL,
    hall       TEXT NOT NULL,
    version    TEXT NOT NULL,
    first_seen TIMESTAMPTZ NOT NULL,
    baseline   BOOLEAN NOT NULL,
    PRIMARY KEY (provider, cinema_id, movie_id, day, start_time, hall, version)
);
CREATE INDEX IF NOT EXISTS shows_first_seen_idx ON shows (first_seen DESC);
CREATE INDEX IF NOT EXISTS shows_day_idx ON shows (day);

-- 科技馆只有片单没有场次，单独建表，不污染 shows 的语义。
CREATE TABLE IF NOT EXISTS catalog_items (
    provider     TEXT NOT NULL,
    cinema_id    TEXT NOT NULL,
    id           TEXT NOT NULL,
    name         TEXT NOT NULL,
    duration_min INTEGER,
    info         TEXT,
    cover        TEXT,
    first_seen   TIMESTAMPTZ NOT NULL,
    last_seen    TIMESTAMPTZ NOT NULL,
    removed_at   TIMESTAMPTZ,
    PRIMARY KEY (provider, cinema_id, id)
);

-- 每渠道一行，送达才写 sent_at；失败保留重试。payload 是渠道中立的结构化内容。
CREATE TABLE IF NOT EXISTS outbox (
    id          BIGSERIAL PRIMARY KEY,
    provider    TEXT NOT NULL,
    cinema_id   TEXT NOT NULL,
    subject_id  TEXT NOT NULL,
    kind        TEXT NOT NULL,            -- 'showtime' | 'catalog'
    detected_at TIMESTAMPTZ NOT NULL,
    text        TEXT NOT NULL,
    payload     JSONB,
    channel     TEXT NOT NULL,
    sent_at     TIMESTAMPTZ,
    attempts    INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS outbox_pending_idx ON outbox (id) WHERE sent_at IS NULL;
CREATE INDEX IF NOT EXISTS outbox_detected_idx ON outbox (detected_at DESC);

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- 采集轮次留痕，前端「采集健康」要用，也便于回查风控降级。
CREATE TABLE IF NOT EXISTS fetch_log (
    id         BIGSERIAL PRIMARY KEY,
    provider   TEXT NOT NULL,
    cinema_id  TEXT NOT NULL,
    at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    ok         BOOLEAN NOT NULL,
    tier       TEXT,
    detail     TEXT,
    duration_ms INTEGER
);
CREATE INDEX IF NOT EXISTS fetch_log_at_idx ON fetch_log (at DESC);

-- ---------- 认证（只做身份，不做 RBAC） ----------
CREATE TABLE IF NOT EXISTS users (
    id            BIGSERIAL PRIMARY KEY,
    email         TEXT NOT NULL,
    display_name  TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_login_at TIMESTAMPTZ
);
CREATE UNIQUE INDEX IF NOT EXISTS users_email_key ON users (lower(email));

CREATE TABLE IF NOT EXISTS invites (
    code       TEXT PRIMARY KEY,
    note       TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at TIMESTAMPTZ,
    used_by    BIGINT REFERENCES users(id) ON DELETE SET NULL,
    used_at    TIMESTAMPTZ
);

-- 防爆破按 (ip, email) 两个维度分别计数，见 api/auth.py
CREATE TABLE IF NOT EXISTS login_attempts (
    id    BIGSERIAL PRIMARY KEY,
    ip    TEXT NOT NULL,
    email TEXT,
    at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    ok    BOOLEAN NOT NULL
);
CREATE INDEX IF NOT EXISTS login_attempts_ip_idx ON login_attempts (ip, at DESC);
CREATE INDEX IF NOT EXISTS login_attempts_email_idx ON login_attempts (lower(email), at DESC);
