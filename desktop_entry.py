#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""desktop_entry.py - 三平台桌面打包版统一入口

打包后用户双击「启动.bat」/「start.sh」运行本入口：
  1. 修正 Chromium 路径（frozen 环境）
  2. 若无 .env，交互式引导生成配置（复用 cli 的命令行参数解析）
  3. 调用 douyin_core.run_backup 执行
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from douyin_core import (
    load_env_file, normalize_cfg, validate_cfg,
    run_backup, short_result,
)

ENV_EXAMPLE = """# 抖音视频/图集自动备份与同步工具 - 配置文件
# 请填写后保存，再次运行本程序即可开始备份

# 抖音网页版登录 Cookie（Cookie-Editor 导出 Header String）
DOUYIN_COOKIE=""
# 需要备份的博主主页链接（多个用空格隔开）
DOUYIN_URL="https://www.douyin.com/user/MS4wLjABAAAA..."
# WebDAV 网盘（例如坚果云）
WEBDAV_URL="https://dav.jianguoyun.com/dav"
WEBDAV_USER="your_email@example.com"
WEBDAV_PASS="your_webdav_app_password"
# 飞书机器人 Webhook（可选）
FEISHU_WEBHOOK=""
# 每次最多抓取作品数
MAX_PER_RUN="30"
"""


def _setup_bundle_env():
    if getattr(sys, "frozen", False):
        base = os.path.dirname(sys.executable)
        os.chdir(base)
        pw = os.path.join(base, "ms-playwright")
        if os.path.isdir(pw):
            os.environ["PLAYWRIGHT_BROWSERS_PATH"] = pw
        if base not in sys.path:
            sys.path.insert(0, base)


def main() -> int:
    _setup_bundle_env()
    print("=" * 64)
    print("  抖音视频/图集自动备份与同步工具  (桌面版)")
    print("=" * 64)

    env_path = Path.cwd() / ".env"
    if not env_path.exists():
        env_path.write_text(ENV_EXAMPLE, encoding="utf-8")
        print(f"\n[提示] 已生成配置文件: {env_path}")
        print("请打开它填写 DOUYIN_URL / WebDAV 等信息，保存后重新运行。\n")
        _pause()
        return 0

    cfg = normalize_cfg(load_env_file(env_path))
    ok, msg = validate_cfg(cfg)
    if not ok:
        print(f"\n[配置错误] {msg}\n请检查 .env 后重试。\n")
        _pause()
        return 2

    cookie_state = "已配置" if cfg.get("cookie") else "未配置（降级抓取模式）"
    print(f"\n[配置] Cookie: {cookie_state}")
    print(f"[配置] 博主链接: {cfg['url'][:60]}...")
    print(f"[配置] WebDAV: {cfg['webdav_url']}")
    print("[启动] 开始备份，单次可能 10-40 分钟，请耐心等待...\n")

    res = run_backup(cfg, log_file=Path.cwd() / "run.log")
    print("\n" + "=" * 64)
    print(short_result(res))
    if not res.get("ok"):
        print("\n[错误详情]\n" + res.get("stderr", "")[:2000])
    print("\n日志已保存到 run.log")

    _pause()
    return 0 if res.get("ok") else 1


def _pause():
    # 双击运行时保持窗口，方便看结果；CI/管道里 stdin 非 tty 就跳过
    try:
        if sys.stdin and sys.stdin.isatty():
            input("\n按回车键退出...")
    except Exception:
        pass


if __name__ == "__main__":
    sys.exit(main())
