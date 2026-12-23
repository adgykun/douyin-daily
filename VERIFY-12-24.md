# 12-24 验证清单（#11 收尾用）

> 心跳加密到每 5 分钟已上线（2026-12-23），但新 cron 首次调度要 12~24h 才
> 生效，需 12-24 验证。本清单是明天的操作步骤，照做即可勾掉 #11。

## 背景（为什么今天还看不到 schedule 心跳）

- 三仓库（dumate/tiangong/chatglm）各加了 `heartbeat.yml`，每 5 分钟错开
  分钟数发一次 Healthchecks ping（UUID `2bb2cade-...`）。
- **新推送的 cron 首次调度要 12~24h 才生效**：12-23 当天所有 Heartbeat 运行
  全是手动触发（workflow_dispatch），schedule 运行数为 0 属正常。
- 已加关键兜底：签到 workflow 的"Ping Healthchecks on success"步骤，签到成功
  立即 ping，不依赖新心跳 cron 首次调度（12-23 已实测 claim job 该步骤 success）。

## 明天（12-24）照做这三步

### 第 1 步：看飞书还刷不刷屏
打开飞书，看今天是否还收到 Healthchecks 的「Dumate Daily 每日领取 停止响应 /
恢复正常」成对消息。
- **不再刷屏** → #11 基本可勾掉。
- **还频繁** → 截图发我，继续排查（可能要看 Healthchecks 网页上 check 的实际状态）。

### 第 2 步：跑验证脚本确认心跳定时触发
在任意有 GitHub 令牌的环境（或本机 clone 了 douyin-check）：
```bash
export GITHUB_TOKEN="你的令牌"
python3 verify_heartbeat.py
```
- 输出「✅ 心跳已开始定时触发」→ 确认通过。
- 输出「⏳ 定时触发还没出现」→ 再等几小时重跑（GitHub 调度慢，属正常）。

### 第 3 步（可选）：去 Healthchecks 网页确认 check 状态
登录 healthchecks.io，看「Dumate Daily 每日领取」这个 check：
- 状态绿色、最后 ping 时间是最近几分钟 → 心跳在正常打。
- 若显示红色/失败 → 截图发我。

## 三重保障回顾（都已上线）
1. 你改的 Healthchecks：Grace Time 12h + Cron 每 4h（`18 */4 * * *`）
2. 三仓库 heartbeat.yml：每 5 分钟错开分钟数心跳
3. 签到 workflow「Ping Healthchecks on success」兜底（已实测送达）

## 安全事项（别忘）
- 撤销 GitHub 令牌 `ghp_jgTK...`
- 重置 Healthchecks check token（`80723b5e...`）