# 云函数版部署说明（腾讯云 SCF）

## 限制（先读）

SCF 免费额度已取消（2024-04 起按量计费），但每次调用几秒到几十秒、每天几次，
月成本低到可忽略。真正的限制是：

1. **单函数代码包 50MB 限制** —— Playwright Chromium 有 200MB+，**无法直接打进 SCF**。
2. **执行时长上限 900s** —— 抖音抓取一次可能 10-40 分钟，会超时。

## 因此云函数版的实际架构

```
腾讯云 SCF（定时器，只负责触发）
    ↓ 发 HTTP 请求
GitHub Actions workflow_dispatch（真正干活的算力）
    ↓
douyin-daily 主程序（在 GitHub 的 Ubuntu 上跑，无超时/体积问题）
```

SCF 只做「准点发令枪」，用它的 timer 触发器解决 GitHub schedule 不靠谱的问题。
这也和项目现有的 dumate/monkeycode 方案一致。

## 部署步骤

### 方案 A：SCF 只当定时器（推荐）

1. SCF 控制台新建函数 `douyin-trigger`，Python 3.11，空白函数。
2. 代码填 `scf_trigger.py`（本目录）。
3. 环境变量：
   - `GH_TOKEN`：GitHub PAT（需要 repo / workflow 权限）
   - `GH_REPO`：`adgykun/douyin-daily`
   - `GH_WORKFLOW`：`douyin-daily.yml`
4. 添加定时触发器，例如 `0 0 22 * * *`（每天 3 档，UTC 对齐北京时间）。
5. 由于 SCF 的 timer 也可能丢，建议同时在 cron-job.org 配一个同款 job 兜底。

### 方案 B：GitHub Actions + cron-job.org（已在用，最稳）

不依赖 SCF，直接在 cron-job.org 建 job：

```
POST https://api.github.com/repos/adgykun/douyin-daily/actions/workflows/douyin-daily.yml/dispatches
Headers:
  Authorization: Bearer <GH_TOKEN>
  Accept: application/vnd.github+json
  Content-Type: application/json
Body: {"ref":"main"}
Cron: 17 22 * * *   (时区 Asia/Shanghai)
```

## 纯 SCF 跑主程序（不推荐）

如果一定要在 SCF 里直接跑 `scf_handler.py`：
- 用 **SCF 自定义运行时 / 容器镜像**，把 Chromium 放进镜像层（突破 50MB）
- 或用 COS 挂载 + 执行时 `playwright install`（冷启动慢）
- 执行超时设为 900s，并把 `MAX_PER_RUN` 调小（如 5）以压缩单轮耗时

代码入口：`scf_handler.main_handler(event, context)`
环境变量：与 `.env.example` 同名（`DOUYIN_COOKIE` / `DOUYIN_URL` / `WEBDAV_*` / `FEISHU_WEBHOOK` / `MAX_PER_RUN`），
另可选 `DOUYIN_HTTP_TOKEN`（HTTP 手动触发的口令）。
