# -*- coding: utf-8 -*-
"""douyin_core.py - 抖音备份工具共享核心层

设计原则：
    原 main.py 是稳定可靠的核心引擎（GitHub Actions 已跑 260+ 次），
    它的逻辑依赖「模块级全局变量 + import 时读环境变量」。
    为了不让五个版本各自重写导致行为漂移，本模块统一负责：
      1. 配置规范化与校验（CFG_KEYS）
      2. 用「干净子进程 + 环境变量」调用 main.py（每次都是全新状态，互不污染）
      3. 收集 stdout/stderr，解析运行摘要

    这样 main.py 一行都不用改，保证「真正能用」。

被谁使用：
    - cli.py        命令行版
    - panel.py      Web 面板版
    - scf_handler  云函数版
    - launch_entry 打包版（frozen 时改为直接 import）
"""
from __future__ import annotations

import os
import re
import sys
import json
import time
import subprocess
from pathlib import Path
from datetime import datetime, timezone, timedelta

BASE_DIR = Path(__file__).resolve().parent
MAIN_PY = BASE_DIR / "main.py"
BJ = timezone(timedelta(hours=8))

# 所有支持的配置项：CLI 参数名 -> 环境变量名
CFG_KEYS = {
    "cookie": "DOUYIN_COOKIE",
    "url": "DOUYIN_URL",
    "webdav_url": "WEBDAV_URL",
    "webdav_user": "WEBDAV_USER",
    "webdav_pass": "WEBDAV_PASS",
    "feishu_webhook": "FEISHU_WEBHOOK",
    "max_per_run": "MAX_PER_RUN",
}

REQUIRED_KEYS = ("url", "webdav_url", "webdav_user", "webdav_pass")

DEFAULT_CFG = {
    "max_per_run": "30",
}


def normalize_cfg(cfg: dict) -> dict:
    """把任意 key（别名/大写）归一到 CFG_KEYS 的标准名，并补默认值。"""
    out = dict(DEFAULT_CFG)
    for std, env in CFG_KEYS.items():
        # 接受标准名、环境变量名、大小写变体
        for k in (std, env, env.lower(), std.upper()):
            if k in cfg and cfg[k] not in (None, ""):
                out[std] = str(cfg[k])
                break
    return out


def validate_cfg(cfg: dict) -> tuple[bool, str]:
    """配置校验，返回 (是否通过, 说明)。Cookie 允许为空（降级抓取）。"""
    missing = [k for k in REQUIRED_KEYS if not cfg.get(k)]
    if missing:
        return False, "缺少必填项: " + ", ".join(missing)
    try:
        n = int(cfg.get("max_per_run", "30"))
        if n < 1:
            return False, "max_per_run 必须 >= 1"
    except (TypeError, ValueError):
        return False, "max_per_run 必须是数字"
    return True, "OK"


def load_env_file(path: str | Path) -> dict:
    """轻量解析 .env（不依赖 python-dotenv），供 CLI/面板读取。"""
    result = {}
    p = Path(path)
    if not p.exists():
        return result
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        v = v.strip().strip('"').strip("'")
        result[k.strip()] = v
    return result


def _build_env(cfg: dict) -> dict:
    env = os.environ.copy()
    for std, env_name in CFG_KEYS.items():
        if std in cfg:
            env[env_name] = str(cfg[std])
    # 打包环境里若自带 Chromium，确保指向它
    if getattr(sys, "frozen", False):
        base = os.path.dirname(sys.executable)
        pw = os.path.join(base, "ms-playwright")
        if os.path.isdir(pw):
            env["PLAYWRIGHT_BROWSERS_PATH"] = pw
    return env


def parse_summary(stdout: str) -> dict:
    """从 main.py 的 stdout 里提取运行摘要。"""
    summary = {"success": 0, "refetched": 0, "skipped": 0, "failed": 0}
    m = re.search(r"Run summary:\s*Success (\d+), Refetched (\d+), Skipped (\d+), Failed (\d+)", stdout)
    if m:
        summary = {
            "success": int(m.group(1)),
            "refetched": int(m.group(2)),
            "skipped": int(m.group(3)),
            "failed": int(m.group(4)),
        }
    return summary


def run_backup_inprocess(cfg: dict) -> dict:
    """打包（frozen）环境下的执行路径。

    PyInstaller 里 sys.executable 是打包后的 exe，不能用它再起一个 python 子进程，
    所以直接 import main 模块并调用 main()。为避免 main 的模块级全局状态残留，
    每次调用都会强制 reload。
    """
    import importlib

    cfg = normalize_cfg(cfg)
    ok, msg = validate_cfg(cfg)
    if not ok:
        return {"ok": False, "exit_code": -1, "error": msg,
                "summary": parse_summary(""), "stdout": "", "stderr": msg,
                "elapsed": 0, "finished_at": datetime.now(BJ).strftime("%Y-%m-%d %H:%M:%S")}

    # 注入环境变量（main.py 在 import 时读取）
    env = _build_env(cfg)
    os.environ.update({k: v for k, v in env.items() if k in CFG_KEYS.values()})

    t0 = time.time()
    stdout, stderr = "", ""
    code = 0
    try:
        import main as main_mod
        main_mod = importlib.reload(main_mod)
        main_mod.main()
    except SystemExit as e:
        code = e.code if isinstance(e.code, int) else 0
    except KeyboardInterrupt:
        code = 130
    except Exception as e:
        import traceback
        stderr = traceback.format_exc()
        code = 1

    return {
        "ok": code == 0,
        "exit_code": code,
        "summary": parse_summary(stdout),
        "stdout": stdout,
        "stderr": stderr,
        "elapsed": round(time.time() - t0, 1),
        "finished_at": datetime.now(BJ).strftime("%Y-%m-%d %H:%M:%S"),
    }


def run_backup(cfg: dict, timeout: int = 5400, log_file: str | Path | None = None) -> dict:
    """调用 main.py 执行一次备份。

    返回:
        {
          "ok": bool,            # 进程是否正常结束（exit 0）
          "exit_code": int,
          "summary": {...},      # 运行摘要
          "stdout": str,
          "stderr": str,
          "elapsed": float,      # 耗时秒
          "finished_at": str,    # 北京时间
        }
    """
    cfg = normalize_cfg(cfg)
    ok, msg = validate_cfg(cfg)
    if not ok:
        return {"ok": False, "exit_code": -1, "error": msg,
                "summary": parse_summary(""), "stdout": "", "stderr": msg,
                "elapsed": 0, "finished_at": datetime.now(BJ).isoformat()}

    # 打包环境：无法再起 python 子进程，直接 in-process 执行
    if getattr(sys, "frozen", False):
        return run_backup_inprocess(cfg)

    env = _build_env(cfg)
    t0 = time.time()
    stdout, stderr, code = "", "", -1
    try:
        # 子进程运行，cwd 设为脚本目录（main.py 用相对路径读写 history.json）
        proc = subprocess.run(
            [sys.executable, str(MAIN_PY)],
            cwd=str(BASE_DIR),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        stdout, stderr, code = proc.stdout, proc.stderr, proc.returncode
    except subprocess.TimeoutExpired as e:
        stderr = f"运行超时（{timeout}s）"
        stdout = (e.stdout or "") if isinstance(e.stdout, str) else ""
    except Exception as e:
        stderr = f"启动失败: {e}"

    elapsed = round(time.time() - t0, 1)
    result = {
        "ok": code == 0,
        "exit_code": code,
        "summary": parse_summary(stdout),
        "stdout": stdout,
        "stderr": stderr,
        "elapsed": elapsed,
        "finished_at": datetime.now(BJ).strftime("%Y-%m-%d %H:%M:%S"),
    }

    if log_file:
        lp = Path(log_file)
        lp.parent.mkdir(parents=True, exist_ok=True)
        with open(lp, "a", encoding="utf-8") as f:
            f.write(f"\n===== {result['finished_at']} exit={code} =====\n")
            f.write(stdout)
            if stderr:
                f.write("\n--- stderr ---\n" + stderr)
    return result


def short_result(res: dict) -> str:
    """给 CLI / 面板 / 云函数统一的可读结果。"""
    s = res.get("summary", {})
    flag = "✅" if res.get("ok") else "❌"
    return (f"{flag} 退出码={res.get('exit_code')} "
            f"新增={s.get('success', 0)} 重抓={s.get('refetched', 0)} "
            f"跳过={s.get('skipped', 0)} 失败={s.get('failed', 0)} "
            f"耗时={res.get('elapsed')}s")
