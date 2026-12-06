# maoyan-watch

上海重点 IMAX 影院的排片监控。发现新增场次或片单变化后推送飞书 / 钉钉卡片，
并提供一个带登录的 Web 看板查询全部历史记录。不执行选座、下单或支付。

> 本仓库**公开**。真实域名、对外端口、内网地址、密钥一律不入库 ——
> 配置只进 gitignore 的 `.env`，仓库里只有 `.env.example` 和 `__占位符__` 模板。

## 监控目标

| 数据源 | 目标 | 监控语义 |
|---|---|---|
| 猫眼 | MOViE MOViE 前滩太古里（`37534`） | 新增场次 |
| 猫眼 | 正大乐影城 正大广场IMAX店（`42020`） | 新增场次 |
| 猫眼 | 寰映影城 大融城激光IMAX店（`25428`） | 新增场次 |
| 上海科技馆 | 巨幕影院（`8`） | **片单变更**（接口无场次、无余票） |

影院清单在 `core/cinemas.json`，`CINEMAS_FILE` 可覆盖。
每个目标的由来、接口细节与能力边界见 [`docs/targets.md`](docs/targets.md)。

## 架构

```
                    ┌──────────────── docker compose ────────────────┐
  浏览器 ──▶ web    │  web (nginx)   api (FastAPI)   collector        │
             :80 ───┼─▶ /api 反代 ──▶   :8000    ┌──▶ 猫眼 / 科技馆     │
                    │                     │      │                    │
                    │                  postgres ◀┘                    │
                    └────────────────────────────────────────────────┘
```

| 服务 | 职责 |
|---|---|
| `collector` | 常驻采集。令牌桶限流 + 优先级错峰调度，落库去重，入通知队列并投递 |
| `api` | 只读 HTTP 接口 + 认证。写入全部归 collector |
| `web` | React 单页 + nginx，静态托管并反代 `/api` |
| `postgres` | 历史、片单、通知队列、用户与审计 |

### 分层

- `core/` —— 渠道中立的领域逻辑：配置、两个 provider、渲染、通知、Postgres 访问、请求预算
- `collector/` —— 采集编排与主循环
- `api/` —— FastAPI 应用、认证、管理 CLI
- `web/` —— React + Vite + TypeScript

### 请求预算（为什么必须有）

猫眼接口按影院查，一次只能一个影院，所以请求量随影院数线性上涨 ——
单影院 20s 轮询是 180 次/小时，三家同频就是 540 次/小时。触发风控是**整个 IP 被封、
所有影院一起瞎**。因此设了两道闸：

1. **令牌桶**：全局 QPS 上限（`GLOBAL_MAX_RPS`），所有影院共享
2. **优先级倍率**：P0 按档位原速，P1 放慢 4 倍，P2 放慢 90 倍

叠加原有的分时档位（冲刺 20s / 常规 60s / 夜间 25min / 风控降级 90s）和随机抖动。
触发风控立即全局熔断降级 30 分钟。

### 去重与基线

`shows` 的主键即去重依据，配合 `INSERT ... ON CONFLICT DO NOTHING` 的 `rowcount`
判断「是否新增」。影片用猫眼 movie id 而非片名做键。首轮抓取只建基线不发历史通知，
每个 provider / 影院各自独立。

## 快速开始

```sh
cp .env.example .env         # 填写密钥与 webhook
docker compose up -d

# 冷启动：注册需要邀请码，签发邀请码又要先登录，所以第一个用户用 CLI 建
docker compose exec api python -m api.cli adduser you@example.com 你的昵称
docker compose exec api python -m api.cli invite --note "给同事"
```

Web 默认只绑回环 `127.0.0.1:${WEB_PORT}`，公网由前置反代接管，
示例见 [`deploy/Caddyfile.example`](deploy/Caddyfile.example)。

### 管理命令

```sh
docker compose exec api python -m api.cli invite [--note 备注] [--days 14]
docker compose exec api python -m api.cli adduser <邮箱> <昵称>
docker compose exec api python -m api.cli passwd <邮箱>
docker compose exec api python -m api.cli users
```

## 认证

只做身份认证，**不做 RBAC** —— 所有登录用户看到的内容相同，也都能签发邀请码。
这是明确取舍，不是遗漏。

- 口令 argon2 哈希，至少 10 位且覆盖小写/大写/数字/符号中的三类
- 会话用 JWT 存 httpOnly cookie
- 注册需邀请码（`INVITE_REQUIRED=false` 可关闭）
- 登录失败按 **IP 与邮箱两个维度分别计数**，任一超限即锁定
- 登录不区分「邮箱不存在」与「密码错误」，避免账号枚举

### `TRUSTED_PROXY_HOPS` 必须配对

登录限流要按**真实客户端 IP** 计数。请求经过反代和容器网络后，
服务直接看到的对端是网关地址 —— 按它计数会让所有人共用一个 IP，
**一人触发封禁则全员连坐**。

`TRUSTED_PROXY_HOPS` = 我们自己这侧追加到 `X-Forwarded-For` 的条目数：

| 值 | 适用 |
|---|---|
| `0` | 不信任 XFF，直接用 TCP 对端地址（api 直接暴露时） |
| `1` | 前置反代写入真实客户端 IP + web 容器 nginx 追加一跳（**本项目默认**） |

前置反代必须显式写入真实客户端 IP（Caddy 用 `header_up X-Forwarded-For {remote_host}`）。

## 通知

### 渠道在网页上管理

渠道存在 `notify_channels` 表里，在「通知渠道」页增删改、启停、发测试消息，
采集器**每轮重新读库**，改完即时生效，不用重启。首次启动会把环境变量里的
`FEISHU_WEBHOOK` / `DINGTALK_WEBHOOK` 播种进库，之后一律以库为准。

| 类型 | 必填 |
|---|---|
| `feishu` | `webhook` |
| `dingtalk` | `webhook`、`secret`（安全设置必须选「加签」） |
| `email` | `smtp_host`、`username`、`password`、`from_addr`、`to_addrs` |

字段形状、必填项、哪些算敏感，统一声明在 `core/notify.py` 的 `SPECS`，
加新渠道只改这一处。

> **密钥不会返回给浏览器**，列表里是脱敏值（`SEC70500····d48d`）。
> 因此前端编辑的是掩码 —— 保存时若某个敏感字段是掩码或留空，后端沿用旧值，
> 不会把真密钥覆盖成掩码。

停用渠道时它的待发队列原样留着，重新启用后补发；删除渠道则那些待发消息
投不出去，会在统计里计为「无渠道」。

### 消息形态

飞书发 `interactive` 卡片（标题栏按紧急度着色），钉钉发 `actionCard`
（markdown 正文 + 购票按钮），邮件发主题 + 纯文本。三者由同一份结构化内容渲染，
`outbox` 同时存纯文本与结构化 payload。

每个渠道一行、分别确认送达；失败只影响那一条，下个周期重试，已成功的不重发。
同一影片同批新增场次合并，最多每 10 场一条。

只发放票与片单变更消息。启动、心跳、异常都不进群，只写日志与 `fetch_log` 表。

## 开发

```sh
uv venv --python 3.12 .venv
uv pip install -r requirements-dev.txt --python .venv/bin/python

# 把 postgres / api 暴露到回环
docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d postgres

# 集成测试会 TRUNCATE 整库，所以必须用独立的测试库，建一次即可
docker compose exec postgres psql -U maoyan -d postgres -c 'CREATE DATABASE maoyan_test'
docker compose exec -T postgres psql -U maoyan -d maoyan_test -q < migrations/001_init.sql

DATABASE_URL=postgresql://maoyan:<密码>@127.0.0.1:5434/maoyan_test \
  .venv/bin/python -m pytest tests/ -q
```

集成测试需要 `DATABASE_URL`，没有就自动跳过。

> ⚠️ 测试 fixture 会 `TRUNCATE` 全部业务表。`tests/conftest.py` 里有硬性护栏：
> 库名不以 `_test` 结尾就直接拒绝运行 —— 曾经指错库把运行中的数据清空过一次。

前端：`cd web && npm install && npm run dev`。

## 数据库

`cinemas` / `movies` / `shows`（历史场次）/ `catalog_items`（科技馆片单，独立语义）/
`notify_channels`（通知渠道配置）/ `outbox`（通知文本、卡片结构、所属渠道与送达时间）/
`fetch_log`（采集留痕）/ `meta`（基线标记）/ `users` / `invites` / `login_attempts`。

`migrations/` 下的脚本由 Postgres 容器在**数据目录为空时**自动执行，已有库不会被重复初始化 ——
所以给**已存在**的库加表要手动跑：

```sh
docker compose exec -T postgres psql -U maoyan -d maoyan -q < migrations/002_notify_channels.sql
```
