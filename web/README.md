# 🎵 抖音 Cookie 获取工具（自托管版）

手机号 + 短信验证码登录，自动提取抖音 Cookie。带 **IP 限流**，可公网部署。

## 在线使用

**<https://adgykun.github.io/douyin-daily/>**

> 每 IP 每天可获取 1 次 Cookie，页面每天可访问 10 次。

## 为什么需要自托管后端

抖音的登录接口有 `secsdk` / `bdms` / `TTGCaptcha` 三套风控 SDK，必须由真实浏览器执行 JS 才能拿到 Cookie。纯 HTTP 请求（`requests`）会被返回反爬 HTML。

所以需要一台能跑 Chromium 的服务器。

## 部署

### 环境要求

| 项 | 最低 | 说明 |
|---|---|---|
| 内存 | **1 GB + 2 GB swap** | Chromium 空载约 150 MB，加载抖音后 400 MB+ |
| CPU | 2 核 | |
| 系统 | Debian 12 / Ubuntu 22.04 | |
| 磁盘 | 10 GB | |

> **1 GB 内存必须配 swap**，否则 Chromium 会被 OOM killer 杀掉。

### 步骤

```bash
# 1. 装依赖
apt-get update
apt-get install -y python3 python3-pip chromium fonts-wqy-zenhei

# 2. 装 Playwright（用系统 Chromium，不用再下载）
pip3 install --break-system-packages playwright

# 3. 加 2GB swap（1GB 内存机器必做）
dd if=/dev/zero of=/swapfile bs=1M count=2048 status=none
chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile
echo '/swapfile none swap sw 0 0' >> /etc/fstab

# 4. 放文件
mkdir -p /opt/douyin-cookie
cp cookie_server.py panel.html /opt/douyin-cookie/

# 5. 启动
cd /opt/douyin-cookie
python3 cookie_server.py --port 8766
```

### 常驻运行（systemd）

```ini
# /etc/systemd/system/douyin-cookie.service
[Unit]
Description=Douyin Cookie Tool
After=network.target

[Service]
Type=simple
WorkingDirectory=/opt/douyin-cookie
ExecStart=/usr/bin/python3 /opt/douyin-cookie/cookie_server.py --port 8766
Restart=always
RestartSec=5
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=multi-user.target
```

```bash
systemctl daemon-reload
systemctl enable --now douyin-cookie
```

### 放通端口

云服务器需在**安全组**放通 `8766`（TCP，0.0.0.0/0）。

## 限流规则

在 `cookie_server.py` 顶部可调：

```python
RL_LIMITS = {
    "page": 10,    # 每 IP 每天访问页面次数
    "start": 1,    # 每 IP 每天获取 Cookie 次数
}
```

- 按**北京时间**（UTC+8）每天 0 点重置
- 计数持久化到 `/opt/douyin-cookie/ratelimit.json`，重启不丢
- 超限返回 HTTP 429 + 友好提示页

## 性能优化要点

代码里做了这几件事，把首次打开从 **23 秒降到 11 秒**：

| 优化 | 效果 |
|---|---|
| `ctx.route()` 而非 `page.route()` | 拦截器在导航前生效，拦截数 0 → 400+ |
| `wait_until="commit"` 而非 `domcontentloaded` | 页面加载 20.8s → 2.6s |
| 拦截 `image/media/font/stylesheet` + 字节跳动统计域名 | 省带宽省 CPU |
| 固定等待改成轮询 | 减少无谓 sleep |

## 接口

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/` | 页面 |
| GET | `/api/state` | 当前状态（含 `quota_remain`） |
| GET | `/health` | 健康检查 |
| POST | `/api/start` | 打开抖音并切到验证码登录 |
| POST | `/api/send_code` | `{"phone":"13800138000"}` |
| POST | `/api/submit_code` | `{"code":"123456"}` |
| POST | `/api/reset` | 重置会话 |

## 已知限制

- 抖音风控会检测无头浏览器，偶尔需要重试
- 二维码登录已移除，只保留验证码登录（路径更短、成功率更高）
- 单实例同时只能服务一个登录会话（内存限制）
