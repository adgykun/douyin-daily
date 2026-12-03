# -*- coding: utf-8 -*-
"""scf_handler.py - 云函数版入口（腾讯云 SCF）

部署说明见 cloud/README.md。要点：
  - SCF 里没有常驻 home 目录写 history.json 的保证，用 COS 挂载或环境变量配置 WebDAV，
    这里直接复用 main.py 的 WebDAV 去重机制（history.json 放 /tmp，冷启动重建）。
  - 定时触发器（timer）直接调用 main_handler。
  - 也支持 HTTP 触发：?key=<TOKEN> 手动跑一次。

事件:
  - timer: {"Type":"Timer","TriggerName":"...","Time":"..."}
  - apigw: {"httpMethod":"GET","queryStringParameters":{"key":"..."}}
"""
from __future__ import annotations

import os
import sys
import json
from pathlib import Path

# SCF 代码目录为 /var/user，确保能 import 同目录模块
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from douyin_core import normalize_cfg, validate_cfg, run_backup_inprocess, short_result


def _load_cfg() -> dict:
    # 云函数里所有配置走环境变量（SCF 控制台配置）
    from douyin_core import CFG_KEYS
    cfg = {}
    for std, env_name in CFG_KEYS.items():
        val = os.environ.get(env_name, "")
        if val:
            cfg[std] = val
    return normalize_cfg(cfg)


def main_handler(event: dict, context) -> dict:
    # HTTP 手动触发鉴权
    if isinstance(event, dict) and "httpMethod" in event:
        qs = event.get("queryStringParameters") or {}
        token = os.environ.get("DOUYIN_HTTP_TOKEN", "")
        if token and qs.get("key") != token:
            return {"statusCode": 403, "body": "forbidden"}

    cfg = _load_cfg()
    ok, msg = validate_cfg(cfg)
    if not ok:
        print("[配置错误]", msg)
        return {"statusCode": 400, "body": msg}

    print("[启动] 云函数备份任务")
    print(f"[配置] Cookie: {'已配置' if cfg.get('cookie') else '未配置（降级）'}")
    res = run_backup_inprocess(cfg)
    text = short_result(res)
    print(text)
    if not res.get("ok"):
        print(res.get("stderr", "")[:2000])

    body = {
        "ok": res.get("ok"),
        "exit_code": res.get("exit_code"),
        "summary": res.get("summary"),
        "elapsed": res.get("elapsed"),
        "finished_at": res.get("finished_at"),
    }
    if "httpMethod" in (event or {}):
        return {
            "statusCode": 200 if res.get("ok") else 500,
            "headers": {"Content-Type": "application/json; charset=utf-8"},
            "body": json.dumps(body, ensure_ascii=False),
        }
    return body


if __name__ == "__main__":
    print(main_handler({}, None))
