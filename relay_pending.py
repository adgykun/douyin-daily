#!/usr/bin/env python3
"""本地补传脚本——把仓库 .pending/ 里积压的作品补传回坚果云 WebDAV。

背景：抖音备份上传坚果云失败时，作品会暂存到仓库 .pending/ 目录。
实测 403 根因是坚果云免费版上传流量耗尽（TrafficRateExhausted，1GB/月），
需等流量重置。本脚本让你在**自己电脑/手机**上跑一次补传——家庭宽带 IP
不占 GitHub Actions、不走云端出口，流量重置后或风控解除后能立即把积压
作品传回，不用等下一次 Actions 调度。

零依赖：只需 requests（pip install requests），不导入 main.py（它顶部
导入 playwright/knock，云端/精简环境装不了）。

用法（在仓库根目录，即含 .pending/ 的目录）：
    export WEBDAV_URL="https://dav.jianguoyun.com/dav/"   # 坚果云 WebDAV 地址
    export WEBDAV_USER="你的坚果云账号邮箱"
    export WEBDAV_PASS="你的应用密码"     # 不是登录密码
    python3 relay_pending.py               # 补传全部积压
    python3 relay_pending.py --dry-run     # 只列不传
    python3 relay_pending.py --max 3       # 本轮最多补传 3 个（防风控）

补传成功后会删除本地 .pending/ 文件，记得 git commit + push 让仓库同步。
"""

import argparse
import os
import re
import sys
import time

import requests

WD_URL_ENV = "WEBDAV_URL"
WD_USER_ENV = "WEBDAV_USER"
WD_PASS_ENV = "WEBDAV_PASS"
PENDING_DIR = os.environ.get("DOUYIN_PENDING_DIR", ".pending")
PENDING_META_DIR = os.environ.get("DOUYIN_PENDING_META_DIR", ".pending_meta")
DEFAULT_MAX = 5
REQUEST_TIMEOUT = 600


def wd(path):
    base = os.environ.get(WD_URL_ENV, "").rstrip("/")
    return f"{base}/{path}"


def load_creds():
    url = os.environ.get(WD_URL_ENV, "").strip()
    user = os.environ.get(WD_USER_ENV, "").strip()
    pwd = os.environ.get(WD_PASS_ENV, "").strip()
    if not (url and user and pwd):
        print("缺少凭据：请设置 WEBDAV_URL / WEBDAV_USER / WEBDAV_PASS", file=sys.stderr)
        print("  WEBDAV_URL  例 https://dav.jianguoyun.com/dav/", file=sys.stderr)
        print("  WEBDAV_USER 坚果云账号邮箱", file=sys.stderr)
        print("  WEBDAV_PASS 应用密码（账号信息→安全选项→第三方应用管理，不是登录密码）", file=sys.stderr)
        sys.exit(2)
    return url, user, pwd


def pending_scan():
    result = []
    if not os.path.isdir(PENDING_DIR):
        return result
    for root, _dirs, files in os.walk(PENDING_DIR):
        for name in files:
            if name.endswith(".meta.json"):
                continue
            local_path = os.path.join(root, name)
            rel = os.path.relpath(local_path, PENDING_DIR).replace(os.sep, "/")
            result.append((local_path, rel))
    return result


def wd_mkdir(path, user, pwd):
    try:
        requests.request("MKCOL", wd(path), auth=(user, pwd), timeout=30)
    except Exception:
        pass


def wd_put(remote_path, local_path, user, pwd, retry=3):
    """上传单个文件，返回 (成功, 错误描述)。失败时记录坚果云响应体。"""
    last_err = "未知错误"
    for i in range(retry):
        try:
            with open(local_path, "rb") as f:
                r = requests.put(
                    wd(remote_path), data=f, auth=(user, pwd),
                    headers={"Content-Type": "application/octet-stream"},
                    timeout=REQUEST_TIMEOUT,
                )
            if r.status_code in (200, 201, 204):
                return True, ""
            body = ""
            try:
                body = (r.text or "")[:200].replace("\n", " ").strip()
            except Exception:
                pass
            last_err = f"HTTP {r.status_code}" + (f"：{body}" if body else "")
            # 403 TrafficRateExhausted / 频率限制：重试也无用，直接返回
            if r.status_code == 403:
                return False, last_err
        except requests.exceptions.RequestException as e:
            last_err = f"请求异常：{e}"
        time.sleep(5 * (i + 1))
    return False, last_err


def main():
    parser = argparse.ArgumentParser(description="本地补传 .pending/ 积压作品回坚果云")
    parser.add_argument("--dry-run", action="store_true", help="只列出积压文件，不上传")
    parser.add_argument("--max", type=int, default=DEFAULT_MAX, help=f"本轮最多补传个数（默认 {DEFAULT_MAX}）")
    args = parser.parse_args()

    url, user, pwd = load_creds()
    items = pending_scan()
    if not items:
        print(f"暂存区 {PENDING_DIR}/ 为空，没有需要补传的文件。")
        return 0

    print(f"暂存区有 {len(items)} 个文件待补传（本轮上限 {args.max}）：")
    for _local, rel in items:
        print(f"  - {rel}")
    if args.dry_run:
        print("\n[dry-run] 仅列出，未上传。去掉 --dry-run 真正补传。")
        return 0

    relayed = 0
    consecutive_fail = 0
    attempted = 0
    for local_path, rel_path in items:
        if attempted >= args.max or consecutive_fail >= 3:
            print("\n达到本轮上限或连续失败熔断，剩余文件下次再补。")
            break
        attempted += 1
        # 确保目标目录存在（取相对路径的父目录）
        parent = os.path.dirname(rel_path)
        if parent:
            wd_mkdir(parent, user, pwd)
        ok, err = wd_put(rel_path, local_path, user, pwd)
        if ok:
            relayed += 1
            consecutive_fail = 0
            try:
                os.unlink(local_path)
                for meta in (os.path.join(PENDING_META_DIR, rel_path + ".meta.json"),
                             local_path + ".meta.json"):
                    if os.path.exists(meta):
                        os.unlink(meta)
            except OSError:
                pass
            print(f"[补传成功] {rel_path}")
        else:
            consecutive_fail += 1
            print(f"[补传失败] {rel_path}（{err}）")
        time.sleep(3)

    print(f"\n本轮补传成功 {relayed} 个。")
    if relayed:
        print("请 git commit + push 让仓库 .pending/ 同步删除已补传文件。")
    still = len(pending_scan())
    print(f"暂存区仍积压 {still} 个。")
    return 0 if relayed else 1


if __name__ == "__main__":
    sys.exit(main())