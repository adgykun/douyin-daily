#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""build_helper.py - 构建期辅助：定位 Playwright 浏览器目录并拷贝到 dist。

解决三个平台的路径差异：
  Linux:   ~/.cache/ms-playwright
  Windows: %LOCALAPPDATA%/ms-playwright
  macOS:   ~/Library/Caches/ms-playwright

方法：让 playwright 自己报告 executable_path，向上找到 chromium-* 那一级的父目录。
"""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path


def find_playwright_root() -> Path:
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        exe = Path(p.chromium.executable_path)
    # exe 例如 .../ms-playwright/chromium-1187/chrome-linux/chrome
    d = exe.parent
    while d != d.parent and not d.name.startswith("chromium-"):
        d = d.parent
    if d.name.startswith("chromium-"):
        return d.parent
    # 兜底：从 exe 往上找名为 ms-playwright 的目录
    for parent in exe.parents:
        if parent.name == "ms-playwright":
            return parent
    raise RuntimeError(f"无法从 {exe} 定位 ms-playwright 根目录")


def copy_chromium(root: Path, dest: Path) -> tuple[int, list[str]]:
    dest.mkdir(parents=True, exist_ok=True)
    copied = []
    # 只拷 chromium-*（含 headless shell），跳过 ffmpeg/firefox/webkit
    for item in root.iterdir():
        if not item.is_dir():
            continue
        if item.name.startswith("chromium-") or item.name.startswith("chromium_headless_shell-"):
            target = dest / item.name
            print(f"copying {item.name} -> {target}")
            if target.exists():
                shutil.rmtree(target)
            shutil.copytree(item, target)
            copied.append(item.name)
    # .links 注册表（部分版本依赖）
    links = root / ".links"
    if links.exists():
        shutil.copy2(links, dest / ".links")
        print("copied .links")
    return len(copied), copied


def main() -> int:
    # 用法: python build_helper.py <dist_dir>
    dist = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("dist/douyin-daily")
    target = dist / "ms-playwright"
    root = find_playwright_root()
    print(f"Playwright root: {root}")
    n, names = copy_chromium(root, target)
    total_mb = sum(f.stat().st_size for f in target.rglob("*") if f.is_file()) / 1024 / 1024
    print(f"Copied {n} browser dirs: {names}")
    print(f"Total size: {total_mb:.1f} MB")
    if n == 0:
        print("ERROR: 没有拷到任何 Chromium 目录", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
