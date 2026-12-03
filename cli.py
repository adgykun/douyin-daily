#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""cli.py - 抖音备份工具命令行版

用法:
    python cli.py --config .env
    python cli.py --url "https://www.douyin.com/user/xxx" \
                  --webdav-url https://dav.jianguoyun.com/dav \
                  --webdav-user me@example.com --webdav-pass xxxx \
                  --cookie "..."

    python cli.py --config .env --dry-run     # 只校验配置，不执行
    python cli.py --config .env --log run.log # 保存日志
"""
from __future__ import annotations

import argparse
import sys
import json

from douyin_core import (
    CFG_KEYS, load_env_file, normalize_cfg, validate_cfg,
    run_backup, short_result,
)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="抖音视频/图集自动备份与同步工具 - 命令行版",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    p.add_argument("--config", "-c", default=".env", help="配置文件路径（默认 .env）")
    for arg in CFG_KEYS:
        p.add_argument("--" + arg.replace("_", "-"), dest=arg, default=None,
                       help=f"覆盖配置中的 {arg}")
    p.add_argument("--dry-run", action="store_true", help="只校验配置，不执行备份")
    p.add_argument("--log", default=None, help="把运行日志追加到指定文件")
    p.add_argument("--json", action="store_true", help="以 JSON 输出结果（方便脚本处理）")
    return p


def main() -> int:
    args = build_parser().parse_args()

    # 优先级：命令行参数 > 配置文件 > 环境变量
    cfg = load_env_file(args.config)
    for k in CFG_KEYS:
        v = getattr(args, k, None)
        if v is not None:
            cfg[k] = v

    cfg = normalize_cfg(cfg)
    ok, msg = validate_cfg(cfg)
    if not ok:
        print(f"[配置错误] {msg}", file=sys.stderr)
        return 2

    if args.dry_run:
        print("[配置校验] 通过")
        for k, v in cfg.items():
            shown = v[:8] + "..." if k in ("cookie", "webdav_pass") and len(v) > 8 else v
            print(f"  {k}: {shown}")
        return 0

    print("[启动] 抖音备份任务，请耐心等待（单次可能 10-40 分钟）...", flush=True)
    res = run_backup(cfg, log_file=args.log)

    if args.json:
        # 不把庞大的 stdout/stderr 塞进 JSON，只保留摘要
        out = {k: v for k, v in res.items() if k not in ("stdout", "stderr")}
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        print(short_result(res))
        if not res.get("ok"):
            print("--- stderr ---", file=sys.stderr)
            print(res.get("stderr", ""), file=sys.stderr)

    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
