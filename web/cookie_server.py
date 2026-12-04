#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""cookie_server.py - 抖音 Cookie 获取工具（验证码登录版 v4）

只做一件事：手机号 + 短信验证码登录，拿到 Cookie。

针对 800MB 低配优化：
  - 不加载图片/媒体/字体（验证码登录页不需要）
  - 视口压到 800x600
  - 单渲染进程 + V8 堆限 160MB
  - 每步都有详细日志，便于定位卡点

流程：
  1. /api/start        打开抖音 → 切到「验证码登录」
  2. /api/send_code    填手机号 → 点「获取验证码」
  3. /api/submit_code  填验证码 → 点登录 → 抓 Cookie
"""
from __future__ import annotations

import argparse
import json
import os
import queue
import threading
import time
import traceback
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse

# ============ IP 限流 ============
# 规则：每 IP 每天（北京时间）只能 /api/start 一次；静态页最多 10 次
RL_LIMITS = {
    "page": 10,    # 访问页面
    "start": 1,    # 获取抖音（核心限制）
}
RL_FILE = "/opt/douyin-cookie/ratelimit.json"
# 持久化浏览器 profile：登录态存这里，服务重启 / 重新部署都不会丢
PROFILE_DIR = "/opt/douyin-cookie/chrome-profile"
RL_LOCK = threading.Lock()
RL_DATA = {}       # { "kind:ip:date": count }


def _bj_date():
    """北京时间日期 YYYY-MM-DD"""
    return time.strftime("%Y-%m-%d", time.gmtime(time.time() + 8 * 3600))


def _rl_load():
    global RL_DATA
    try:
        if os.path.exists(RL_FILE):
            with open(RL_FILE, encoding="utf-8") as f:
                RL_DATA = json.load(f)
            # 清理非今天的数据
            today = _bj_date()
            RL_DATA = {k: v for k, v in RL_DATA.items() if k.endswith(":" + today)}
    except Exception:
        RL_DATA = {}


def _rl_save():
    try:
        tmp = RL_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(RL_DATA, f)
        os.replace(tmp, RL_FILE)
    except Exception:
        pass


def rl_check(ip: str, kind: str):
    """返回 (allowed, used, limit)"""
    limit = RL_LIMITS.get(kind)
    if not limit:
        return True, 0, 0

    key = f"{kind}:{ip}:{_bj_date()}"
    with RL_LOCK:
        used = RL_DATA.get(key, 0)
        if used >= limit:
            return False, used, limit
        RL_DATA[key] = used + 1
        _rl_save()
        return True, used + 1, limit


def rl_remaining(ip: str, kind: str):
    limit = RL_LIMITS.get(kind)
    if not limit:
        return 999, 0
    key = f"{kind}:{ip}:{_bj_date()}"
    with RL_LOCK:
        used = RL_DATA.get(key, 0)
    return max(0, limit - used), limit


_rl_load()


STATE = {
    "stage": "idle",        # idle|opening|code_ready|code_sent|logging_in|logged_in|error
    "message": "未开始",
    "cookie": "",
    "phone": "",
    "diag": "",
    "step": 0,              # 当前步骤，前端展示进度
    "updated": 0,
}
LOCK = threading.Lock()
CMD_Q: "queue.Queue[tuple]" = queue.Queue()


def log(msg: str):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def set_state(**kw):
    with LOCK:
        STATE.update(kw)
        STATE["updated"] = time.time()


def snap():
    with LOCK:
        return dict(STATE)


# 低配优化参数
CHROME_ARGS = [
    "--no-sandbox",
    "--disable-setuid-sandbox",
    "--single-process",
    "--renderer-process-limit=1",
    "--js-flags=--max-old-space-size=160",
    "--memory-pressure-off",
    "--disable-dev-shm-usage",
    "--disk-cache-size=1",
    "--media-cache-size=1",
    "--aggressive-cache-discard",
    "--disable-application-cache",
    "--disable-gpu",
    "--disable-software-rasterizer",
    "--disable-extensions",
    "--disable-plugins",
    "--disable-background-networking",
    "--disable-background-timer-throttling",
    "--disable-backgrounding-occluded-windows",
    "--disable-renderer-backgrounding",
    "--disable-features=TranslateUI,GlobalMediaControls,BackForwardCache,"
                        "CalculateNativeWinOcclusion,MediaRouter,OptimizationHints",
    "--disable-ipc-flooding-protection",
    "--disable-component-update",
    "--disable-default-apps",
    "--disable-domain-reliability",
    "--disable-hang-monitor",
    "--disable-popup-blocking",
    "--disable-sync",
    "--metrics-recording-only",
    "--no-first-run",
    "--no-default-browser-check",
    "--no-zygote",
    "--safebrowsing-disable-auto-update",
    "--password-store=basic",
    "--use-mock-keychain",
    "--window-size=800,600",
]

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")

# 拦截的资源类型（验证码登录页只需要 HTML/JS/XHR）
BLOCK_TYPES = {"image", "media", "font", "stylesheet",
               "texttrack", "manifest", "ping", "csp_report"}

# 额外拦截字节跳动的统计/上报域名（与登录无关，纯浪费带宽和 CPU）
BLOCK_HOSTS = (
    "mon.zijieapi.com", "mcs.zijieapi.com", "log.snssdk.com",
    "mon.snssdk.com", "mssdk.bytedance.com", "api16-normal",
    "vcs.zijieapi.com", "lf-cdn-tos.bytescm.com", "lf3-static.bytednsdoc.com",
    "mon.byteoversea.com", "dig.zjurl.cn", "rtlog",
    "mcs.snssdk.com", "tnc3-bjlgy.zijieapi.com",
)


class Worker:
    def __init__(self):
        self.pw = None
        self.browser = None
        self.ctx = None
        self.page = None
        self.blocked = 0
        threading.Thread(target=self._loop, daemon=True, name="pw-worker").start()

    def _loop(self):
        try:
            from playwright.sync_api import sync_playwright
            self.pw = sync_playwright().start()
            log("Playwright 已启动")
        except Exception as e:
            log(f"Playwright 启动失败: {e}")
            set_state(stage="error", message=f"Playwright 启动失败: {e}")
            return

        while True:
            try:
                name, args = CMD_Q.get(timeout=1.5)
            except queue.Empty:
                self._tick()
                continue
            except Exception:
                continue
            fn = getattr(self, f"_cmd_{name}", None)
            if fn is None:
                continue
            try:
                fn(*args)
            except Exception as e:
                log(f"命令 {name} 失败: {e}\n{traceback.format_exc()[-300:]}")
                set_state(stage="error", message=f"{name} 失败: {str(e)[:160]}")

    def _tick(self):
        """空闲时检查登录状态"""
        if self.page is None:
            return
        if snap()["stage"] in ("logged_in", "idle"):
            return
        try:
            self._harvest()
        except Exception:
            pass

    def _setup_router(self, ctx):
        """context 级拦截：创建上下文时立刻生效，覆盖所有页面和导航"""
        def handler(route):
            try:
                req = route.request
                url = req.url or ""
                # data: URL 放行（登录成功后可能用到）
                if url.startswith("data:"):
                    return route.continue_()
                # 拦统计/上报域名
                if any(h in url for h in BLOCK_HOSTS):
                    self.blocked += 1
                    return route.abort()
                # 拦非必要资源类型
                if req.resource_type in BLOCK_TYPES:
                    self.blocked += 1
                    return route.abort()
                return route.continue_()
            except Exception:
                try:
                    return route.continue_()
                except Exception:
                    pass
        ctx.route("**/*", handler)

    def _ensure_browser(self):
        """用持久化 profile 启动，登录态保存到磁盘，服务重启不丢"""
        if self.page is not None:
            return
        t0 = time.time()
        # 关键：launch_persistent_context 会把 cookie/localStorage 存到 PROFILE_DIR
        self.ctx = self.pw.chromium.launch_persistent_context(
            user_data_dir=PROFILE_DIR,
            headless=True,
            executable_path="/usr/bin/chromium",
            args=CHROME_ARGS,
            viewport={"width": 800, "height": 600},
            user_agent=UA,
            locale="zh-CN",
            timezone_id="Asia/Shanghai",
            timeout=90000,
        )
        # 持久化上下文自带一个 page，没有就新建
        self.page = self.ctx.pages[0] if self.ctx.pages else self.ctx.new_page()
        self.page.set_default_timeout(45000)
        # 路由要在导航前装好
        self._setup_router(self.ctx)
        log(f"浏览器就绪 {time.time()-t0:.1f}s (profile={PROFILE_DIR})")

    # ---------- 新增：读取已有登录态（免费，秒出）----------
    def _cmd_get_cookie(self):
        """不打开抖音登录页，直接从持久化 profile 读 Cookie"""
        set_state(stage="checking", message="读取已保存的登录态…", cookie="", diag="")
        t0 = time.time()

        try:
            self._ensure_browser()
        except Exception as e:
            log(f"浏览器启动失败: {e}")
            set_state(stage="need_login", message="浏览器启动失败，需要重新登录")
            return

        try:
            cookies = self.ctx.cookies()
            dy = [c for c in cookies if "douyin" in (c.get("domain") or "")]
            names = {c["name"] for c in dy}
            has_session = bool(names & {"sessionid", "sessionid_ss", "sid_tt"})
            cookie_str = "; ".join(f"{c['name']}={c['value']}" for c in dy)

            log(f"本地 cookie: {len(dy)} 个, sessionid={has_session}, {time.time()-t0:.2f}s")

            if has_session and len(dy) >= 4 and len(cookie_str) > 150:
                set_state(stage="logged_in", cookie=cookie_str, step=4,
                          message=f"已读取保存的 Cookie（{len(dy)} 项，无需重新登录）")
                log(f"✅ 直接返回已保存 Cookie ({len(cookie_str)} 字符)")
                return
            else:
                set_state(stage="need_login", message="没有可用的登录态，需要重新登录",
                          diag=f"本地 cookie {len(dy)} 个，sessionid={has_session}")
        except Exception as e:
            log(f"读取 cookie 失败: {e}")
            set_state(stage="need_login", message=f"读取失败: {str(e)[:100]}")

    # ---------- 步骤 1: 打开并切到验证码登录 ----------
    def _cmd_start(self):
        set_state(stage="opening", message="正在打开抖音…", cookie="", diag="", step=1)
        self._ensure_browser()
        page = self.page
        t0 = time.time()

        set_state(message="加载抖音首页…")
        # 只等首字节（commit），不等 DOM —— 快 8 倍
        page.goto("https://www.douyin.com/", wait_until="commit", timeout=90000)
        log(f"首字节 {time.time()-t0:.2f}s，拦截 {self.blocked} 资源")

        # 主动轮询登录按钮出现（最多 20 秒）
        set_state(message="等待页面渲染…")
        ready = False
        for i in range(40):
            try:
                cnt = page.evaluate("""() => {
                    const all=[...document.querySelectorAll('button,div,span,a')];
                    return all.filter(e=>{
                        const x=(e.innerText||'').trim();
                        const r=e.getBoundingClientRect();
                        return x==='登录' && r.width>0;
                    }).length;
                }""")
                if cnt > 0:
                    ready = True
                    break
            except Exception:
                pass
            page.wait_for_timeout(500)
        log(f"页面就绪 {time.time()-t0:.2f}s 拦截={self.blocked} 登录按钮={ready}")

        set_state(message="点击登录按钮…")
        # 点登录
        clicked = False
        for sel in ["button:has-text('登录')", "div:text-is('登录')"]:
            try:
                loc = page.locator(sel)
                n = loc.count()
                if n > 0:
                    loc.nth(n - 1).click(timeout=6000, force=True)
                    clicked = True
                    break
            except Exception:
                continue
        if not clicked:
            page.evaluate("""() => {
                const all=[...document.querySelectorAll('button,div,span,a')];
                const t=all.filter(e=>{
                    const x=(e.innerText||'').trim();
                    const r=e.getBoundingClientRect();
                    return x==='登录' && r.width>0;
                });
                if(t.length) t[t.length-1].click();
            }""")
        # 等弹窗出现（轮询而不是死等）
        for _ in range(20):
            try:
                has = page.evaluate("""() => {
                    const b=document.body.innerText||'';
                    return /验证码登录|手机号登录|扫码登录/.test(b);
                }""")
                if has:
                    break
            except Exception:
                pass
            page.wait_for_timeout(400)

        # 切验证码登录
        set_state(message="切换到验证码登录…")
        switched = False
        for i in range(10):
            for txt in ["验证码登录", "手机号登录", "短信登录"]:
                try:
                    r = page.evaluate("""(txt) => {
                        const all=[...document.querySelectorAll('span,div,button,a')];
                        const t=all.filter(e=>{
                            const x=(e.innerText||'').trim();
                            const rc=e.getBoundingClientRect();
                            return x===txt && rc.width>0;
                        });
                        if(t.length){ t[0].click(); return true; }
                        return false;
                    }""", txt)
                    if r:
                        switched = True
                        log(f"已切换到「{txt}」")
                        break
                except Exception:
                    continue
            if switched:
                break
            page.wait_for_timeout(800)

        page.wait_for_timeout(1200)

        # 检查输入框
        info = page.evaluate("""() => {
            const ins=[...document.querySelectorAll('input')].filter(e=>{
                const r=e.getBoundingClientRect();
                return r.width>30 && r.height>8;
            });
            return {
                count: ins.length,
                types: ins.map(e=>e.type),
                phs: ins.map(e=>e.placeholder || ''),
                bodyLen: (document.body.innerText||'').length
            };
        }""")

        log(f"输入框 {info['count']} 个: {info['phs']}")
        diag = f"输入框={info['count']} {info['phs']}"

        if switched and info["count"] > 0:
            set_state(stage="code_ready", step=2,
                      message="请输入手机号，然后点「获取验证码」",
                      diag=diag)
            log(f"✅ 验证码登录就绪 {time.time()-t0:.1f}s")
        else:
            set_state(stage="error",
                      message=f"切换失败（找到 {info['count']} 个输入框）",
                      diag=diag)
            log(f"❌ 切换失败: {diag}")

    # ---------- 步骤 2: 发送验证码 ----------
    def _cmd_send_code(self, phone):
        if self.page is None:
            set_state(message="请先点「打开登录页」")
            return
        page = self.page
        set_state(stage="code_ready", message="正在填手机号…", step=2)

        # 填手机号
        filled = page.evaluate("""(phone) => {
            const ins=[...document.querySelectorAll('input')].filter(e=>{
                const r=e.getBoundingClientRect();
                return r.width>30 && r.height>8 && !['checkbox','radio','password'].includes(e.type);
            });
            if(!ins.length) return {ok:false, reason:'no-input'};
            const el=ins[0];
            el.focus();
            const d=Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype,'value');
            d.set.call(el, phone);
            el.dispatchEvent(new Event('input',{bubbles:true}));
            el.dispatchEvent(new Event('change',{bubbles:true}));
            el.dispatchEvent(new Event('blur',{bubbles:true}));
            return {ok:true, val: el.value, total: ins.length};
        }""", phone)

        log(f"填手机号: {filled}")
        if not filled.get("ok"):
            set_state(stage="error", message="未找到手机号输入框")
            return

        page.wait_for_timeout(1500)
        set_state(message="点击获取验证码…")

        # 点获取验证码
        sent = page.evaluate("""() => {
            const all=[...document.querySelectorAll('button,span,div,a')];
            const t=all.filter(e=>{
                const x=(e.innerText||'').trim();
                const r=e.getBoundingClientRect();
                return /获取验证码|发送验证码|免费获取/.test(x) && r.width>0;
            });
            if(t.length){ t[0].click(); return {ok:true, text:t[0].innerText.trim()}; }
            return {ok:false};
        }""")

        log(f"点获取验证码: {sent}")
        page.wait_for_timeout(3000)

        # 看是否有错误提示
        err = page.evaluate("""() => {
            const b=document.body.innerText||'';
            const m=b.match(/(错误|失败|频繁|格式|请输入|不支持)[^\\n]{0,40}/g);
            return m ? m.slice(0,3) : [];
        }""")

        if sent.get("ok"):
            msg = "验证码已发送，请查收短信"
            if err:
                msg += f"（提示: {err[0]}）"
            set_state(stage="code_sent", message=msg, phone=phone, step=3,
                      diag=f"已点「{sent.get('text','')}」" + (f" 警告={err}" if err else ""))
            log(f"✅ 验证码已发送 {err}")
        else:
            set_state(stage="code_ready", message="未找到「获取验证码」按钮",
                      diag=str(err))

    # ---------- 步骤 3: 提交验证码 ----------
    def _cmd_submit_code(self, code):
        if self.page is None:
            set_state(message="请先打开登录页")
            return
        page = self.page
        set_state(stage="logging_in", message="正在填验证码并登录…", step=3)

        # 填验证码（最后一个输入框）
        filled = page.evaluate("""(code) => {
            const ins=[...document.querySelectorAll('input')].filter(e=>{
                const r=e.getBoundingClientRect();
                return r.width>30 && r.height>8 && !['checkbox','radio','password'].includes(e.type);
            });
            if(ins.length < 2) return {ok:false, count: ins.length};
            const el=ins[ins.length-1];
            el.focus();
            const d=Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype,'value');
            d.set.call(el, code);
            el.dispatchEvent(new Event('input',{bubbles:true}));
            el.dispatchEvent(new Event('change',{bubbles:true}));
            el.dispatchEvent(new Event('blur',{bubbles:true}));
            return {ok:true, val: el.value, count: ins.length};
        }""", code)

        log(f"填验证码: {filled}")
        if not filled.get("ok"):
            set_state(stage="code_sent", message=f"未找到验证码输入框（只有 {filled.get('count')} 个）")
            return

        page.wait_for_timeout(1000)

        # 点登录
        clicked = page.evaluate("""() => {
            const all=[...document.querySelectorAll('button,span,div,a')];
            const t=all.filter(e=>{
                const x=(e.innerText||'').trim();
                const r=e.getBoundingClientRect();
                return /^(登录|立即登录|确认登录|提交|下一步)$/.test(x) && r.width>0;
            });
            if(t.length){ 
                const b=t[t.length-1];
                b.click(); 
                return {ok:true, text:b.innerText.trim()}; 
            }
            return {ok:false};
        }""")

        log(f"点登录: {clicked}")
        page.wait_for_timeout(6000)

        # 抓 cookie
        ok = self._harvest()
        if not ok:
            # 可能还在跳转，再等
            for i in range(5):
                page.wait_for_timeout(2000)
                if self._harvest():
                    break

            # 检查错误提示
            err = page.evaluate("""() => {
                const b=document.body.innerText||'';
                const m=b.match(/(验证码错误|验证码已失效|请输入正确|错误|失败)[^\\n]{0,40}/g);
                return m ? m.slice(0,2) : [];
            }""")
            if err:
                set_state(stage="code_sent", message=f"登录失败: {err[0]}")
                log(f"❌ 登录失败: {err}")

    def _cmd_reset(self):
        try:
            if self.ctx:
                self.ctx.close()
        except Exception:
            pass
        self.ctx = None
        self.page = None
        self.blocked = 0
        # 注意：不删除 PROFILE_DIR，保留登录态
        set_state(stage="idle", message="已重置（登录态保留）", cookie="", phone="", diag="", step=0)

    def _harvest(self):
        page, ctx = self.page, self.ctx
        if page is None or ctx is None:
            return False
        cookies = ctx.cookies()
        dy = [c for c in cookies if "douyin" in (c.get("domain") or "")]
        names = {c["name"] for c in dy}
        has_session = bool(names & {"sessionid", "sessionid_ss", "sid_tt"})
        cookie_str = "; ".join(f"{c['name']}={c['value']}" for c in dy)

        if has_session and len(dy) >= 5 and len(cookie_str) > 200:
            set_state(stage="logged_in", cookie=cookie_str, step=4,
                      message=f"🎉 登录成功！共 {len(dy)} 个 cookie")
            log(f"✅ 登录成功 cookie={len(cookie_str)} 项={len(dy)}")
            return True
        return False


WORKER = Worker()


def submit(name, *args):
    CMD_Q.put((name, args))


HTML_PATH = "/opt/douyin-cookie/panel.html"


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _cors(self):
        """允许 GitHub Pages 等外部页面调用"""
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Max-Age", "86400")

    def do_OPTIONS(self):
        """预检请求"""
        self.send_response(204)
        self._cors()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _send(self, body: bytes, ctype: str, code=200):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self._cors()
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code=200):
        self._send(json.dumps(obj, ensure_ascii=False).encode(),
                   "application/json; charset=utf-8", code)

    def _client_ip(self):
        """取真实客户端 IP（支持 Worker 转发）"""
        for h in ("X-Real-IP", "X-Forwarded-For", "CF-Connecting-IP"):
            v = self.headers.get(h)
            if v:
                return v.split(",")[0].strip()
        return self.client_address[0]

    def _limit_page(self, kind, used, limit):
        """限流提示页"""
        reset_sec = 86400 - (int(time.time()) + 8 * 3600) % 86400
        h, m = reset_sec // 3600, (reset_sec % 3600) // 60
        what = "获取抖音 Cookie" if kind == "start" else "访问页面"
        msg = "每个 IP 每天只能获取 1 次抖音 Cookie" if kind == "start" else f"每个 IP 每天最多访问 {limit} 次"
        html = f"""<!DOCTYPE html><html lang="zh-CN"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>今日次数已用完</title><style>
body{{margin:0;font-family:-apple-system,"PingFang SC",sans-serif;background:#0b1220;color:#e6edf7;
display:flex;align-items:center;justify-content:center;min-height:100vh;padding:20px;box-sizing:border-box}}
.box{{background:#151f32;border:1px solid #243349;border-radius:16px;padding:28px;max-width:420px;width:100%;text-align:center}}
.icon{{font-size:46px;margin-bottom:12px}}h1{{font-size:18px;margin:0 0 10px;color:#f59e0b}}
p{{color:#8ea3c0;font-size:14px;line-height:1.8;margin:8px 0}}
.stat{{background:#0b1220;border-radius:10px;padding:14px;margin:16px 0;font-size:14px;line-height:2}}
.stat b{{color:#00d4ff}}.tip{{font-size:12px;color:#5a7290;margin-top:16px;line-height:1.7}}
</style></head><body><div class="box">
<div class="icon">⏳</div><h1>今日次数已用完</h1>
<p>{msg}</p>
<div class="stat">已使用：<b>{used}</b> / {limit}<br>重置倒计时：<b>{h} 小时 {m} 分</b></div>
<p class="tip">按北京时间每天 0 点重置。如需多次使用，可切换网络环境。</p>
</div></body></html>"""
        return html

    def do_GET(self):
        p = urlparse(self.path).path
        ip = self._client_ip()

        if p in ("/", "/index.html"):
            ok, used, limit = rl_check(ip, "page")
            if not ok:
                log(f"限流拦截[page] {ip} {used}/{limit}")
                html = self._limit_page("page", used, limit)
                return self._send(html.encode(), "text/html; charset=utf-8", 429)
            try:
                html = open(HTML_PATH, encoding="utf-8").read()
            except Exception:
                html = "<h1>panel.html 缺失</h1>"
            return self._send(html.encode(), "text/html; charset=utf-8")

        if p == "/api/state":
            s = snap()
            rem, lim = rl_remaining(ip, "start")
            s["quota_remain"] = rem
            s["quota_limit"] = lim
            return self._json(s)

        if p == "/health":
            return self._json({"ok": True, "stage": snap()["stage"]})

        self.send_error(404)

    def do_POST(self):
        p = urlparse(self.path).path
        ip = self._client_ip()
        n = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(n).decode("utf-8", "replace") if n else "{}"
        try:
            data = json.loads(raw)
        except Exception:
            data = {}

        if p == "/api/start":
            ok, used, limit = rl_check(ip, "start")
            if not ok:
                log(f"限流拦截[start] {ip} {used}/{limit}")
                return self._json({
                    "ok": False,
                    "error": "rate_limited",
                    "message": "每个 IP 每天只能重新登录 1 次抖音，明天再试",
                    "used": used, "limit": limit,
                }, 429)
            log(f"限流通过[start] {ip} {used}/{limit}")
            submit("start")
            return self._json({"ok": True, "used": used, "limit": limit})

        # 读取已保存的登录态：不限流（不消耗服务器资源，只是读本地文件）
        if p == "/api/get_cookie":
            submit("get_cookie")
            return self._json({"ok": True})
        if p == "/api/send_code":
            ph = (data.get("phone") or "").strip()
            if not ph or not ph.isdigit() or len(ph) != 11:
                return self._json({"ok": False, "message": "手机号格式错误"}, 400)
            submit("send_code", ph)
            return self._json({"ok": True})
        if p == "/api/submit_code":
            cd = (data.get("code") or "").strip()
            if not cd:
                return self._json({"ok": False, "message": "验证码为空"}, 400)
            submit("submit_code", cd)
            return self._json({"ok": True})
        if p == "/api/reset":
            submit("reset")
            return self._json({"ok": True})
        self.send_error(404)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8766)
    ap.add_argument("--host", default="0.0.0.0")
    a = ap.parse_args()
    srv = ThreadingHTTPServer((a.host, a.port), H)
    log(f"服务已启动 http://{a.host}:{a.port}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        log("停止")


if __name__ == "__main__":
    main()
