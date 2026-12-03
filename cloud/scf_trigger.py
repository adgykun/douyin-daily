# -*- coding: utf-8 -*-
"""scf_trigger.py - SCF 定时触发器（只发令，不干活）

部署到腾讯云 SCF，用 timer 触发器准点调用 GitHub Actions 的 workflow_dispatch。
解决 GitHub schedule 不可靠（延迟/整日丢）的问题。

环境变量:
    GH_TOKEN   : GitHub PAT（repo / workflow 权限）
    GH_REPO    : 仓库全名，如 adgykun/douyin-daily
    GH_WORKFLOW: workflow 文件名，如 douyin-daily.yml

入口: main_handler(event, context)
"""
import os
import json
import urllib.request
import urllib.error


def main_handler(event, context):
    token = os.environ.get("GH_TOKEN", "")
    repo = os.environ.get("GH_REPO", "adgykun/douyin-daily")
    wf = os.environ.get("GH_WORKFLOW", "douyin-daily.yml")
    if not token:
        print("[ERROR] 未配置 GH_TOKEN")
        return {"ok": False, "error": "GH_TOKEN missing"}

    url = f"https://api.github.com/repos/{repo}/actions/workflows/{wf}/dispatches"
    payload = json.dumps({"ref": "main"}).encode()
    req = urllib.request.Request(url, data=payload, method="POST")
    req.add_header("Authorization", "Bearer " + token)
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("X-GitHub-Api-Version", "2022-11-28")
    req.add_header("Content-Type", "application/json")
    try:
        r = urllib.request.urlopen(req, timeout=30)
        body = r.read().decode()
        print(f"[OK] dispatched {repo}/{wf} HTTP {r.status} {body}")
        return {"ok": True, "status": r.status}
    except urllib.error.HTTPError as e:
        detail = e.read().decode()[:300]
        print(f"[ERROR] HTTP {e.code}: {detail}")
        return {"ok": False, "status": e.code, "error": detail}
    except Exception as e:
        print(f"[ERROR] {e}")
        return {"ok": False, "error": str(e)[:200]}


if __name__ == "__main__":
    print(main_handler({}, None))
