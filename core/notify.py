# -*- coding: utf-8 -*-
"""通知投递。渠道配置来自数据库（notify_channels），不再读环境变量。

每种渠道的配置形状、必填项、以及哪些字段算敏感（返回给前端时要脱敏）
都集中在 SPECS 里定义 —— 加新渠道只改这一处。
"""
import base64
import hashlib
import hmac
import json
import smtplib
import ssl
import time
import urllib.parse
import urllib.request
from email.message import EmailMessage
from email.utils import formataddr

from . import render

# kind -> (必填字段, 敏感字段)
SPECS = {
    "feishu": {
        "required": ("webhook",),
        "secret": ("webhook",),          # webhook 里就带着令牌，整条当敏感处理
    },
    "dingtalk": {
        "required": ("webhook", "secret"),
        "secret": ("webhook", "secret"),
    },
    "email": {
        "required": ("smtp_host", "username", "password", "from_addr", "to_addrs"),
        "secret": ("password",),
    },
}


def mask(value):
    """脱敏：保留头尾，中间打码。前端只用它做展示，不回传。"""
    if not value:
        return ""
    text = str(value)
    if len(text) <= 12:
        return text[:2] + "····"
    return "%s····%s" % (text[:8], text[-4:])


def public_config(kind, config):
    """给前端看的配置：敏感字段脱敏，其余原样。"""
    spec = SPECS.get(kind)
    if not spec:
        return {}
    out = {}
    for key, value in (config or {}).items():
        out[key] = mask(value) if key in spec["secret"] else value
    return out


def validate(kind, config):
    """返回错误文案，合法返回 None。"""
    spec = SPECS.get(kind)
    if not spec:
        return "不支持的渠道类型：%s" % kind
    missing = [k for k in spec["required"] if not (config or {}).get(k)]
    if missing:
        return "缺少必填项：%s" % "、".join(missing)
    if kind == "email":
        recipients = config.get("to_addrs")
        if isinstance(recipients, str):
            recipients = [r.strip() for r in recipients.replace(";", ",").split(",") if r.strip()]
        if not recipients:
            return "收件人不能为空"
        try:
            port = int(config.get("smtp_port") or 465)
        except (TypeError, ValueError):
            return "SMTP 端口必须是数字"
        if not 1 <= port <= 65535:
            return "SMTP 端口超出范围"
    if kind in ("feishu", "dingtalk"):
        if not str(config.get("webhook", "")).startswith("https://"):
            return "webhook 必须是 https 地址"
    return None


def merge_secrets(kind, old_config, new_config):
    """前端不回传敏感字段（它拿到的是脱敏值）。留空就沿用旧值，避免覆盖成掩码。"""
    spec = SPECS.get(kind, {"secret": ()})
    merged = dict(new_config or {})
    for key in spec["secret"]:
        incoming = merged.get(key)
        if not incoming or "····" in str(incoming):
            if (old_config or {}).get(key):
                merged[key] = old_config[key]
            else:
                merged.pop(key, None)
    return merged


# ---------------- 具体渠道 ----------------
def _post_json(url, body, timeout=15):
    req = urllib.request.Request(
        url, data=json.dumps(body, ensure_ascii=False).encode(),
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def post_feishu(webhook, text, card=None):
    resp = _post_json(webhook, card or {"msg_type": "text", "content": {"text": text}})
    code = resp.get("code", resp.get("StatusCode"))
    if code != 0:
        raise RuntimeError("飞书返回 %r" % resp)


def dingtalk_signed_url(webhook, secret, timestamp=None):
    ts = str(int(time.time() * 1000) if timestamp is None else timestamp)
    digest = hmac.new(secret.encode(), ("%s\n%s" % (ts, secret)).encode(),
                      hashlib.sha256).digest()
    query = urllib.parse.urlencode({"timestamp": ts,
                                    "sign": base64.b64encode(digest).decode()})
    return webhook + "&" + query


def post_dingtalk(webhook, secret, text, card=None):
    body = card or {"msgtype": "text", "text": {"content": text}, "at": {"isAtAll": False}}
    resp = _post_json(dingtalk_signed_url(webhook, secret), body)
    if resp.get("errcode") != 0:
        raise RuntimeError("钉钉返回错误码 %r" % resp.get("errcode"))


def _recipients(config):
    raw = config.get("to_addrs")
    if isinstance(raw, str):
        return [r.strip() for r in raw.replace(";", ",").split(",") if r.strip()]
    return [str(r).strip() for r in (raw or []) if str(r).strip()]


def post_email(config, subject, body, timeout=20):
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = formataddr((config.get("from_name") or "IMAX 排片监控",
                              config["from_addr"]))
    msg["To"] = ", ".join(_recipients(config))
    msg.set_content(body)

    host = config["smtp_host"]
    port = int(config.get("smtp_port") or 465)
    mode = (config.get("security") or ("starttls" if port == 587 else "ssl")).lower()
    context = ssl.create_default_context()
    if mode == "ssl":
        with smtplib.SMTP_SSL(host, port, timeout=timeout, context=context) as server:
            server.login(config["username"], config["password"])
            server.send_message(msg)
    else:
        with smtplib.SMTP(host, port, timeout=timeout) as server:
            if mode == "starttls":
                server.starttls(context=context)
            server.login(config["username"], config["password"])
            server.send_message(msg)


def send(channel, text, payload=None):
    """按渠道投递。channel 是 notify_channels 的行（或同形状的 dict）。"""
    kind = channel["kind"]
    config = channel["config"] or {}
    if kind == "feishu":
        post_feishu(config["webhook"], text,
                    render.render_feishu_card(payload) if payload else None)
    elif kind == "dingtalk":
        post_dingtalk(config["webhook"], config["secret"], text,
                      render.render_dingtalk_card(payload) if payload else None)
    elif kind == "email":
        subject, body = render.render_email(payload) if payload else ("IMAX 排片监控", text)
        post_email(config, subject, body)
    else:
        raise ValueError("未知渠道类型 %r" % kind)
