#!/usr/bin/env python3
"""一键验证三仓库心跳定时触发 + Healthchecks 是否恢复正常。

用途：#11 验证（12-24）。心跳加密到每 5 分钟已上线，但新推送的 cron
首次调度要 12~24h 才生效，需等一段时间后确认定时触发已开始、Healthchecks
不再误报。本脚本一次查清三件事：

  1. 三仓库（dumate/tiangong/chatglm）heartbeat.yml 是否已出现 schedule 运行
  2. 各仓库最近一次 heartbeat 运行结论
  3. 提示去 Healthchecks 网页确认 check 状态是否恢复绿色

用法：
    export GITHUB_TOKEN="你的令牌"   # 或用 --token 参数
    python3 verify_heartbeat.py
    python3 verify_heartbeat.py --token ghp_xxx
    python3 verify_heartbeat.py --owner adgykun

只读，不修改任何仓库。
"""

import argparse
import json
import sys
import urllib.request
from datetime import datetime, timedelta, timezone

BJ = timezone(timedelta(hours=8))
REPOS = ["dumate-daily", "tiangong-daily", "chatglm-daily"]
API = "https://api.github.com"


def gh_get(path, token):
    req = urllib.request.Request(
        API + path,
        headers={"Authorization": "Bearer " + token, "Accept": "application/vnd.github+json"},
    )
    with urllib.request.urlopen(req, timeout=25) as resp:
        return json.load(resp)


def main():
    parser = argparse.ArgumentParser(description="验证三仓库心跳定时触发")
    parser.add_argument("--token", default="", help="GitHub 令牌（或设 GITHUB_TOKEN 环境变量）")
    parser.add_argument("--owner", default="adgykun", help="仓库 owner（默认 adgykun）")
    args = parser.parse_args()

    import os
    token = args.token or os.environ.get("GITHUB_TOKEN", "").strip()
    if not token:
        print("缺少令牌：--token 或 GITHUB_TOKEN 环境变量", file=sys.stderr)
        return 2

    total_sched = 0
    all_ok = True
    for repo in REPOS:
        try:
            runs = gh_get(f"/repos/{args.owner}/{repo}/actions/workflows/heartbeat.yml/runs?per_page=15", token)
        except Exception as e:
            print(f"[{repo}] 查询失败: {e}", file=sys.stderr)
            all_ok = False
            continue
        items = runs.get("workflow_runs", [])
        sched = [r for r in items if r["event"] == "schedule"]
        total_sched += len(sched)
        print(f"[{repo}] schedule 心跳运行: {len(sched)}")
        for r in sched[:5]:
            t = datetime.fromisoformat(r["created_at"].replace("Z", "+00:00")).astimezone(BJ)
            print(f"    {t.strftime('%m-%d %H:%M')} 北京 | {r['status']} | {r['conclusion']}")
        if items and not sched:
            latest = items[0]
            t = datetime.fromisoformat(latest["created_at"].replace("Z", "+00:00")).astimezone(BJ)
            print(f"    （最近一次是 {latest['event']}，{t.strftime('%m-%d %H:%M')} 北京，{latest['conclusion']}）")

    print(f"\n三仓库 schedule 心跳总数: {total_sched}")
    if total_sched >= 3:
        print("✅ 心跳已开始定时触发（#11 验证通过）。")
        print("   最后一步：去 Healthchecks 网页确认 check 状态恢复绿色、不再误报。")
        return 0
    else:
        print("⏳ 定时触发还没出现。新推送的 cron 首次调度要 12~24h 才生效，属正常。")
        print("   签到 workflow 的「Ping Healthchecks on success」兜底已上线，")
        print("   这期间 Healthchecks check 不会断绿。建议明天（12-24）再验。")
        return 1


if __name__ == "__main__":
    sys.exit(main())