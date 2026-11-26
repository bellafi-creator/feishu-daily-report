# GMVMAX 每日投放日报

每天定时从飞书表格拉取 GMVMAX 投放数据，自动生成日报并发送到飞书群。

**特点**：纯 Python 标准库，零依赖，跑在 GitHub Actions 上，电脑关机也照发。

## 日报格式

```
8月GMVMAX总数据
总消耗$4094 ，ROAS 1.44
美区：消耗$3387 ，ROAS 1.56
墨区：消耗$706 ，ROAS 0.90

当日数据（8月6日）
当日总消耗$750 ，ROAS 1.59
【美区】总消耗$645 ，ROAS 1.71
1. 泡腾片：总消耗$143 ，ROAS 0.98
2. 大促-US DEALS：总消耗$297 ，ROAS 2.34
3. 按摩霜：总消耗$205 ，ROAS 1.31

【墨区】GMVMAX总消耗$105 ，ROAS 0.88
1. 牙贴：总消耗$88 ，ROAS 0.94
2. 泡腾片：总消耗$17 ，ROAS 0.57
```

## 快速开始

### 1. Fork 本仓库

点右上角 Fork，复制一份到你自己的 GitHub 账号下。

### 2. 创建飞书自建应用

1. 打开 [飞书开放平台](https://open.feishu.cn/app)，创建一个**自建应用**
2. 记下 **App ID** 和 **App Secret**
3. 进入「权限管理」，开通以下权限：
   - `sheets:spreadsheet:readonly`（查看、评论和导出电子表格）
   - `wiki:wiki:readonly`（读取知识库）
4. 进入「版本管理与发布」，创建版本并发布（企业自建应用需管理员审核）
5. 把这个应用**添加为飞书表格文档的协作者**（在文档右上角「...」→「添加协作者」搜索应用名）

### 3. 创建飞书自定义机器人

1. 在你要接收日报的飞书群里，点「设置」→「群机器人」→「添加机器人」→「自定义机器人」
2. 记下 webhook 地址（格式：`https://open.feishu.cn/open-apis/bot/v2/hook/xxxxx`）

### 4. 配置 GitHub Secrets

在你 fork 的仓库里：Settings → Secrets and variables → Actions → New repository secret

依次添加以下 5 个 secret：

| Secret 名称 | 值 | 说明 |
|---|---|---|
| `FEISHU_APP_ID` | `<新应用 App ID，cli_ 开头>` | 飞书应用 App ID（建议新建，归接手人所有） |
| `FEISHU_APP_SECRET` | `<新应用 App Secret>` | 飞书应用 App Secret |
| `FEISHU_WIKI_TOKEN` | `<GMVMAX数据 Wiki 节点 token>` | 飞书 Wiki 文档 token（URL 中 `/wiki/` 后面的部分） |
| `FEISHU_SHEET_ID` | `<GMVMAX后台数据 sheet ID>` | 目标 sheet ID |
| `WEBHOOK_URL` | `<群机器人 Webhook URL>` | 自定义机器人 webhook 地址 |

### 5. 启用 Actions

1. 进入仓库的 Actions 页面，点「I understand my workflows, go ahead and enable them」
2. 之后按「智能轮询」自动运行（见下），无需任何手动操作
3. 也可以手动触发：Actions → GMVMAX Daily Report → Run workflow（可指定日期/勾选 force 强制重发）

## 运行机制（智能轮询 + 防重发）

- **轮询窗口**：每天北京 16:10 起，每 30 分钟自动检查一次，直到 22:30（当天最后一次）
- **判断逻辑**（脚本自动执行，无需人工干预）：
  1. 底表还没有目标日期（昨天）的数据 → 跳过，等下次轮询
  2. 今天已经发过 → 跳过（靠 `state.json` 标记防重发）
  3. 数据已贴且今天没发过 → 生成日报 → webhook 发送 → 写 `state.json` 标记
- **效果**：你随时贴完数据，下一次轮询（最长等 30 分钟）自动发出去；当天只发一次；22:30 前没贴就当天不发
- **手动重发**：Run workflow 时勾选 `force`，可无视防重发标记强制重发一次

## 手动测试

```bash
# 设置环境变量后直接运行
export FEISHU_APP_ID="<新应用 App ID>"
export FEISHU_APP_SECRET="<新应用 App Secret>"
export FEISHU_WIKI_TOKEN="<GMVMAX数据 Wiki 节点 token>"
export FEISHU_SHEET_ID="<GMVMAX后台数据 sheet ID>"
export WEBHOOK_URL="<群机器人 Webhook URL>"

# 默认取昨天的数据
python daily_report_cloud.py

# 指定日期
python daily_report_cloud.py --target-date 2026/8/6
```

## 自定义修改

### 改品类关键词

编辑 `daily_report_cloud.py` 中的：

```python
US_CAT_ORDER = ["泡腾片", "大促", "按摩霜"]  # 美区品类及输出顺序
MX_CAT_ORDER = ["PAP", "泡腾片"]             # 墨区品类及输出顺序
CAT_DISPLAY = {
    "PAP": "牙贴",
    "泡腾片": "泡腾片",
    "按摩霜": "按摩霜",
    "大促": "大促-US DEALS",
}
```

### 改发送时间

编辑 `.github/workflows/daily-report.yml` 中的 cron 表达式：

```yaml
# 当前：北京 16:10~21:40 每 30 分钟（UTC 08:10~13:40）
- cron: '10,40 8-13 * * *'
# 北京 22:10 和 22:30 最后检查（UTC 14:10 / 14:30）
- cron: '10,30 14 * * *'
```

cron 是 UTC 时间，北京时间 = UTC + 8 小时。轮询窗口改小（如 `'10,40 10-12 * * *'`）可减少空跑，但注意别错过贴数据时间。

### 改数据范围

编辑 `daily_report_cloud.py` 中的 `READ_RANGE`：

```python
READ_RANGE = "A1:K600"  # 当前读取前 600 行
```

## 换电脑 / 新成员上手指南

**这个项目 100% 跑在 GitHub 云端，跟任何人的电脑都无关。** 换电脑后：

1. **看日报运行状态**：任何电脑浏览器打开 https://github.com/<你的GitHub账号>/feishu-daily-report/actions 即可看到每次运行记录和日志，无需本地环境
2. **在本地修改**（新电脑想改代码时）：
   ```bash
   git clone https://github.com/<你的GitHub账号>/feishu-daily-report.git
   cd feishu-daily-report
   # 修改 daily_report_cloud.py 或 .github/workflows/daily-report.yml
   git add -A && git commit -m "说明" && git push
   ```
   push 后 GitHub Actions 自动用新代码，无需其他操作
3. **本地跑测试**：需要设置 5 个环境变量（见「手动测试」）+ Python 3，Windows 可用 `C:\Users\123\.workbuddy\binaries\python\versions\3.13.12\python.exe`
4. **本项目配套 WorkBuddy skill**：`gmvmax-daily-report`（用户级 skills 目录），包含全部配置 + 历史问题排查记录，改代码前先读它

## 技术说明

- 纯 Python 标准库（urllib + json），无需安装任何 pip 包
- 通过飞书 Open API 直接读取表格数据（不依赖 lark-cli）
- 通过自定义机器人 webhook 发送消息（不需要 bot 加群）
- GitHub Actions 免费额度：公开仓库无限次，私有仓库每月 2000 分钟（本任务每次约 30 秒）
