#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""panel.py - 抖音备份工具 Web 面板版

零第三方依赖（只用 Python 标准库），启动后浏览器打开 http://127.0.0.1:8765。

功能:
    - 可视化编辑 .env 配置
    - 一键运行备份（后台线程执行，前端轮询进度）
    - 实时查看运行日志
    - 查看 history.json 里的历史记录统计

用法:
    python panel.py [--port 8765] [--host 127.0.0.1]
"""
from __future__ import annotations

import argparse
import json
import threading
import traceback
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlparse, parse_qs

from douyin_core import (
    CFG_KEYS, load_env_file, normalize_cfg, validate_cfg,
    run_backup, short_result,
)

BASE = Path(__file__).resolve().parent
ENV_PATH = BASE / ".env"
LOG_PATH = BASE / "panel.log"

# 全局运行状态（单实例面板，够用）
_state = {
    "running": False,
    "last_result": None,
    "live_log": "",
}


def _save_env(cfg: dict) -> None:
    lines = ["# 抖音备份工具配置（由 Web 面板生成）"]
    for std, env_name in CFG_KEYS.items():
        val = cfg.get(std, "")
        lines.append(f'{env_name}="{val}"')
    ENV_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")


class LogWriter:
    """把 run_backup 的实时输出收集到 _state['live_log']。"""
    def write(self, s):
        _state["live_log"] += s
    def flush(self):
        pass


def _run_task(cfg: dict):
    _state["running"] = True
    _state["live_log"] = ""
    try:
        res = run_backup(cfg, log_file=LOG_PATH)
        _state["last_result"] = res
    except Exception:
        _state["last_result"] = {
            "ok": False, "error": traceback.format_exc(),
            "summary": {}, "stderr": traceback.format_exc(),
        }
    finally:
        _state["running"] = False


HTML = r"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>抖音备份工具 · 面板</title>
<style>
:root{--bg:#0f172a;--card:#1e293b;--line:#334155;--fg:#e2e8f0;--mut:#94a3b8;--acc:#38bdf8;--ok:#4ade80;--err:#f87171}
*{box-sizing:border-box}body{margin:0;font-family:-apple-system,"Segoe UI",sans-serif;background:var(--bg);color:var(--fg);padding:24px}
h1{font-size:22px;margin:0 0 4px}.sub{color:var(--mut);font-size:13px;margin-bottom:20px}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:18px;margin-bottom:16px}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:12px}@media(max-width:700px){.grid{grid-template-columns:1fr}}
label{display:block;font-size:12px;color:var(--mut);margin-bottom:4px}
input{width:100%;padding:9px 11px;background:#0b1220;border:1px solid var(--line);border-radius:7px;color:var(--fg);font-size:13px}
input:focus{outline:none;border-color:var(--acc)}
.wide{grid-column:1/-1}
button{background:var(--acc);color:#05202e;border:0;border-radius:8px;padding:11px 22px;font-weight:700;font-size:14px;cursor:pointer}
button:disabled{opacity:.5;cursor:not-allowed}
button.ghost{background:transparent;color:var(--acc);border:1px solid var(--acc)}
pre{background:#0b1220;border:1px solid var(--line);border-radius:8px;padding:12px;font-size:12px;max-height:320px;overflow:auto;white-space:pre-wrap;word-break:break-all}
.stat{display:flex;gap:18px;flex-wrap:wrap;font-size:14px}.stat b{color:var(--acc)}
.toast{font-size:13px;color:var(--mut);min-height:18px}
</style></head><body>
<h1>🎵 抖音备份工具 · Web 面板</h1>
<div class="sub">配置 / 运行 / 日志 / 历史，一站搞定 · 数据只保存在本机</div>

<div class="card">
  <div class="grid" id="cfg"></div>
  <div style="margin-top:14px;display:flex;gap:10px;align-items:center">
    <button id="save">💾 保存配置</button>
    <button id="run" class="ghost">▶ 立即运行</button>
    <span class="toast" id="toast"></span>
  </div>
</div>

<div class="card">
  <h3 style="margin:0 0 10px">运行状态</h3>
  <div class="stat" id="stat">未运行</div>
  <pre id="log" style="margin-top:12px">（运行后这里显示日志）</pre>
</div>

<script>
const FIELDS=[
 ["cookie","DOUYIN_COOKIE","抖音 Cookie（可留空=降级抓取）",true],
 ["url","DOUYIN_URL","博主主页链接（多个空格隔开）",false],
 ["webdav_url","WEBDAV_URL","WebDAV 地址",false],
 ["webdav_user","WEBDAV_USER","WebDAV 账号",false],
 ["webdav_pass","WEBDAV_PASS","WebDAV 密码/应用密码",true],
 ["feishu_webhook","FEISHU_WEBHOOK","飞书 Webhook（可选）",false],
 ["max_per_run","MAX_PER_RUN","每次最多抓取数",false],
];
const $=id=>document.getElementById(id);
function render(cfg){
  $("cfg").innerHTML=FIELDS.map(([k,env,label,secret])=>
    `<div class="${secret?'':'wide'}"><label>${label}</label><input id="f_${k}" type="${secret?'password':'text'}" value="${(cfg[k]||'').replace(/"/g,'&quot;')}"></div>`).join("");
}
function collect(){const o={};FIELDS.forEach(([k])=>o[k]=$("f_"+k).value);return o;}
function toast(t){$("toast").textContent=t;setTimeout(()=>{if($("toast").textContent===t)$("toast").textContent=""},3000)}

fetch("/api/config").then(r=>r.json()).then(render);

$("save").onclick=()=>{fetch("/api/config",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(collect())})
  .then(r=>r.json()).then(j=>toast(j.ok?"✅ 配置已保存":"❌ "+j.error));};
$("run").onclick=()=>{
  $("run").disabled=true;$("log").textContent="启动中...";
  fetch("/api/run",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(collect())})
    .then(r=>r.json()).then(j=>{toast(j.ok?"✅ 已在后台启动":"❌ "+j.error);poll();});
};
function poll(){
  fetch("/api/status").then(r=>r.json()).then(s=>{
    $("stat").innerHTML=s.running?"<b style='color:var(--acc)'>● 运行中...</b>":
      (s.result?`退出码 <b>${s.result.exit_code}</b> · 新增 <b>${s.result.summary?.success??0}</b> · 重抓 <b>${s.result.summary?.refetched??0}</b> · 跳过 <b>${s.result.summary?.skipped??0}</b> · 失败 <b>${s.result.summary?.failed??0}</b> · 耗时 <b>${s.result.elapsed}s</b>`:"未运行");
    if(s.log)$("log").textContent=s.log;
    if(s.running)setTimeout(poll,2000);else $("run").disabled=false;
  });
}
poll();
</script></body></html>"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json(self, obj, code=200):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _html(self):
        data = HTML.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = urlparse(self.path).path
        if path in ("/", "/index.html"):
            return self._html()
        if path == "/api/config":
            return self._json(normalize_cfg(load_env_file(ENV_PATH)))
        if path == "/api/status":
            return self._json({
                "running": _state["running"],
                "result": _state["last_result"],
                "log": _state["live_log"][-8000:],
            })
        self.send_error(404)

    def do_POST(self):
        path = urlparse(self.path).path
        n = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(n).decode("utf-8", "replace") if n else "{}"
        try:
            data = json.loads(raw)
        except Exception:
            data = {}
        if path == "/api/config":
            _save_env(normalize_cfg(data))
            return self._json({"ok": True})
        if path == "/api/run":
            cfg = normalize_cfg(data)
            ok, msg = validate_cfg(cfg)
            if not ok:
                return self._json({"ok": False, "error": msg}, 400)
            if _state["running"]:
                return self._json({"ok": False, "error": "已有任务在运行"}, 409)
            threading.Thread(target=_run_task, args=(cfg,), daemon=True).start()
            return self._json({"ok": True})
        self.send_error(404)


def main() -> None:
    ap = argparse.ArgumentParser(description="抖音备份工具 Web 面板")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--host", default="127.0.0.1")
    args = ap.parse_args()
    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"面板已启动: http://{args.host}:{args.port}")
    print("按 Ctrl+C 停止")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")


if __name__ == "__main__":
    main()
