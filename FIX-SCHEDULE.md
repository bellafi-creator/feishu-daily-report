# 修复日报定时触发问题（GitHub Schedule 不稳定 → 外部定时服务）

> ✅ **已于 8/8 通过 API 配置完成**：任务 jobId `8234493`（16:10-21:40 轮询）+ `8234494`（22:10/22:30），并已手动触发验证链路全通（run #3 success）。
> 以下为操作说明存档，供以后改配置参考。改时间直接调 API（见 SKILL.md「外部定时触发」节），无需再走网页表单。

## 问题背景

GitHub Actions 的 `schedule`（cron）触发**不保证准点**，负载高时会漏触发甚至延迟很久。
8/8 当天 16:10 / 16:40 的轮询就没有触发，导致日报没有自动发送。

workflow 的 cron 配置本身是正确的，是 GitHub 调度服务不稳定导致的。

## 根治方案

**原理**：不依赖 GitHub 的 schedule，改用免费的外部定时服务（cron-job.org）
每天定时调用 GitHub API 的 `workflow_dispatch` 接口手动触发 workflow。

- workflow 已支持 `workflow_dispatch`（手动触发），无需改代码
- 脚本自带防重发逻辑（state.json），即使多次触发也不会重复发日报
- cron-job.org 免费、全球节点、稳定性远超 GitHub schedule

## 你需要做的（约 10 分钟）

### 第 1 步：创建 GitHub Token（一次性）

1. 打开 https://github.com/settings/tokens/new?scopes=workflow,repo&description=feishu-daily-report-cron
   （直接点这个链接，权限已预选好）
2. 拉到页面底部点 **Generate token**
3. **立刻复制** token（只显示一次！）保存到一个记事本里

### 第 2 步：注册 cron-job.org（一次性）

1. 打开 https://cron-job.org ，点 **Sign up** 注册免费账号
2. 登录后点 **Create cronjob**

### 第 3 步：配置定时任务（关键）

按下面填：

| 字段 | 值 |
|---|---|
| Title | GMVMAX 日报触发 |
| URL | `https://api.github.com/repos/<你的GitHub账号>/feishu-daily-report/actions/workflows/daily-report.yml/dispatches` |
| Execution schedule | 每 30 分钟（见下方自定义设置） |
| Request method | POST |
| **Request headers** | 见下方 |

**Request headers（必须加两个）：**

```
Authorization: Bearer 你的GitHubToken
Accept: application/vnd.github+json
X-GitHub-Api-Version: 2022-11-28
```

**Request body（POST 数据）：**

```json
{"ref":"master"}
```

**Execution schedule 设置：**
- 在 schedule 设置里选 Custom
- 用 cron 表达式（cron-job.org 用的是 **UTC**，比北京时间慢 8 小时）：
  ```
  10,40 8-13 * * *
  10,30 14 * * *
  ```
  含义（UTC）：8:10~13:40 每 30 分钟 + 14:10 / 14:30
  = 北京时间 16:10~21:40 每 30 分钟 + 22:10 / 22:30

4. 点 **Create** 保存

### 第 4 步：测试

创建后点 **Run**（或等下一个整点），然后去 GitHub 仓库 Actions 页面
看是否出现新的 run。出现即成功。

## 防重复说明

- 日报脚本发送成功后会更新 `state.json` 并提交到仓库
- 之后每次触发，脚本检测到"今天已发过"会直接跳过（输出 `⏭️ 跳过`）
- 所以外部定时服务每 30 分钟触发一次是安全的，不会重复发日报
- 每天只会发一条：你贴完数据后的下一次触发

## 后续

- 配置好后，GitHub 仓库里的 schedule 配置保留也无妨（双保险），
  即使 GitHub schedule 偶尔触发了，防重发逻辑也会拦截
- 如果想彻底关掉 GitHub schedule，改 yml 删掉 `schedule:` 段落即可，但没必要
