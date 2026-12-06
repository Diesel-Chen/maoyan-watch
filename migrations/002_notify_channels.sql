-- 通知渠道从环境变量搬进数据库，这样才能在网页上增删改。
-- 环境变量仍作为首次启动的种子（见 collector/main.py 的 seed_channels）。

CREATE TABLE IF NOT EXISTS notify_channels (
    id         BIGSERIAL PRIMARY KEY,
    kind       TEXT NOT NULL CHECK (kind IN ('feishu', 'dingtalk', 'email')),
    name       TEXT NOT NULL,
    enabled    BOOLEAN NOT NULL DEFAULT TRUE,
    config     JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_ok_at TIMESTAMPTZ,
    last_error TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS notify_channels_name_key ON notify_channels (lower(name));

-- outbox 原来只记渠道种类，多个同种渠道（比如两个钉钉群）就分不开了。
ALTER TABLE outbox ADD COLUMN IF NOT EXISTS channel_id BIGINT
    REFERENCES notify_channels(id) ON DELETE SET NULL;
CREATE INDEX IF NOT EXISTS outbox_channel_idx ON outbox (channel_id);
