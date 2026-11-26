# 新电脑 / 新设备配置指南（WorkBuddy 迁移）

> 适用场景：换电脑登录 WorkBuddy 账号后，想在**这台新电脑**上继续管理 GMVMAX 日报项目。
> 核心事实：**日报运行与本地电脑无关**（跑在 GitHub Actions 云端），新电脑只是用来「看状态 / 改代码 / 测试」。即使什么都不配置，日报也照常每天发送。

## 一、先确认日报在正常运行（不需要任何配置）

任何电脑打开浏览器，登录 GitHub，访问：
https://github.com/<你的GitHub账号>/feishu-daily-report/actions

即可看到每天的运行记录。绿色 ✓ = 正常。

## 二、在新电脑的 WorkBuddy 里恢复项目（二选一）

### 方式 A：直接让 WorkBuddy 帮我配（推荐）

在新电脑的 WorkBuddy 对话里说：

> 帮我配置 GMVMAX 日报项目。请先读 https://github.com/<你的GitHub账号>/feishu-daily-report 的 README.md 和 SETUP-NEW-PC.md，然后：1) 把项目 clone 到工作区；2) 在本机创建 gmvmax-daily-report skill（内容见仓库说明，或用 .workbuddy/skills/gmvmax-daily-report 目录）；3) 确认本地 Python 环境能跑测试。

### 方式 B：手动配

```bash
# 1. clone 项目（含脚本 + workflow + 文档）
git clone https://github.com/<你的GitHub账号>/feishu-daily-report.git
cd feishu-daily-report

# 2. 本地测试脚本（Windows 用现成 Python）
#    设置 5 个环境变量（见 README「手动测试」一节）后运行：
python daily_report_cloud.py --target-date 2026/8/7
#    只读检查底表数据（不发消息）：
python -c "import sys; sys.path.insert(0,'.'); import daily_report_cloud as m; t=m.get_tenant_token(); sp=m.get_spreadsheet_token(t); rows=m.fetch_sheet_data(t,sp); c=m.parse_rows(rows); print('最近日期:', sorted(set(x['date'] for x in c))[-5:])"
```

## 三、5 个关键值（新电脑测试时要用，勿外传）

> ⚠️ 原交接包里这里的明文值已**全部清空**（<原负责人>离职，凭据可能随账号撤销而失效，
> 且明文外泄有风险）。请在飞书开放平台/群机器人后台取新值后填入下表，不要提交到仓库。

| 环境变量 | 值 |
|---|---|
| FEISHU_APP_ID | `<新建应用的 App ID，cli_ 开头>` |
| FEISHU_APP_SECRET | `<新建应用的 App Secret>` |
| FEISHU_WIKI_TOKEN | `<GMVMAX数据 Wiki 节点 token>` |
| FEISHU_SHEET_ID | `<GMVMAX后台数据 sheet ID>` |
| WEBHOOK_URL | `<群机器人 Webhook URL>` |

⚠️ WEBHOOK_URL 会真实发消息到群里，**只在确认要发时才设置**。
⚠️ 应用身份改造后，还需把新建的自建应用加为底表知识库协作者（见 README）。

## 四、修改代码并上线

```bash
cd feishu-daily-report
# 改 daily_report_cloud.py 或 .github/workflows/daily-report.yml
git add -A
git commit -m "说明"
git push origin master   # 推送后 GitHub Actions 自动用新代码，无需其他操作
```

## 五、注意事项

- WorkBuddy 的「定时任务列表」存在各台电脑本地（SQLite），**不会跨电脑同步**——但日报不依赖它，无需在新电脑重建定时任务。
- 本项目配套运维手册 skill：`gmvmax-daily-report`（含全部配置 + 历史问题排查记录）。在新电脑重建方式：让 WorkBuddy 从本文件所在仓库的说明同步，或手动在 `~/.workbuddy/skills/gmvmax-daily-report/` 下重建 SKILL.md + references/troubleshooting.md + scripts/daily_report_cloud.py。
- 有疑问先读仓库 README.md；排查问题对照 skill 里的 troubleshooting 清单。
