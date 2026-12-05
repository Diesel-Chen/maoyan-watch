# -*- coding: utf-8 -*-
"""飞书 / 钉钉自定义机器人投递。凭据只从 config 读（即环境变量）。"""
import base64
import hashlib
import hmac
import json
import time
import urllib.parse
import urllib.request

from . import config


def _post_json(url, body, timeout=15):
    req = urllib.request.Request(
        url, data=json.dumps(body, ensure_ascii=False).encode(),
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def post_feishu(url, text, card=None):
    body = card or {"msg_type": "text", "content": {"text": text}}
    resp = _post_json(url, body)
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


def send(channel, text, card=None):
    """按渠道投递。card 为 None 时发纯文本。"""
    if channel == "feishu":
        post_feishu(config.FEISHU_WEBHOOK, text, card)
    elif channel == "dingtalk":
        post_dingtalk(config.DINGTALK_WEBHOOK, config.DINGTALK_SECRET, text, card)
    else:
        raise ValueError("未知渠道 %r" % channel)
