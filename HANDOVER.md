# GMVMAX 日报/周报系统 · 交接手册

> 交接人：<原负责人>（BJX）　接收人：____________　交接日期：____________
> 本手册面向接手人，按顺序走完 §2 就能完全接管；日常修改看 §3-§4，出问题查 §7。

---

## 0. 一句话说明

每天 16:10 自动从飞书底表拉 TikTok 投放数据 → 按品类聚合（消耗/ROI/GMV）→ 推送飞书群。**代码在 GitHub 仓库，由 cron-job.org 定时触发 GitHub Actions 在云端执行，不依赖任何一台电脑**——<原负责人>电脑上那份只是改代码用的副本。

```
cron-job.org（每30分钟轮询 16:10~22:30）
        │ workflow_dispatch（GitHub API）
        ▼
GitHub Actions（云端执行，免运维）
        │ 读飞书底表
        ▼
脚本 daily_report_cloud.py / weekly_report_cloud.py
        │ 聚合 + 生成文案
        ▼
飞书群机器人 Webhook（推送日报/周报）
```

- **日报**：每天 16:10~22:30 每 30 分钟轮询一轮，发**昨日**的数据；底表里还没数据时自动跳过，等下次轮询（所以贴完数据不用等第二天）
- **周报**：周一 16:20~20:00 轮询，算周一~周日
- **兜底**：GitHub Actions 自带 schedule（日报北京时间 23:20 一轮），cron-job.org 全挂时补发；防重发标记会让白天已发过的轮次跳过
- **防重发**：`state.json` / `weekly_state.json` 由 workflow 自动提交回仓库，记录"最近一次发送"，同一目标日期不会发两次

---

## 2. 你需要接手的东西（按此清单逐项打勾）

| # | 资产 | 在哪 | 怎么接手 |
|---|------|------|---------|
| 1 | GitHub 仓库 `<你的GitHub账号>/feishu-daily-report`（私有） | github.com | <原负责人>把你加为 collaborator（Settings → Collaborators）；若公司要用统一账号，可整库 Transfer |
| 2 | GitHub Secrets × 5 | 仓库 Settings → Secrets and variables → Actions | `FEISHU_APP_ID` / `FEISHU_APP_SECRET`（日报机器人应用）、`FEISHU_WIKI_TOKEN`（GMVMAX Wiki 节点）、`FEISHU_SHEET_ID`、`WEBHOOK_URL`（群机器人）。Secrets 只能写不能读 → **<原负责人>私下发你明文**；要换群/换应用时自己 Update 即可 |
| 3 | cron-job.org 定时任务 ×2 | cron-job.org 网站 | 最省事：<原负责人>把账号密码交给你；或者你按 §5 自己重建（5 分钟） |
| 4 | 飞书机器人应用 | 飞书开放平台 (open.feishu.cn) | 应用 `<新应用App ID>`（日报智能体），secret <原负责人>私下发。**建议正式接手后自己新建一个应用**，凭据就完全归你 |
| 5 | 底表权限 | 飞书 Wiki「GMVMAX数据」 | <原负责人>把你加为协作者。两个 sheet：`GMVMAX数据`(07aclQ，公式看板，增品类时要在**这里**复制品类块) + `GMVMAX后台数据`(WBx2Yz，脚本实际读取的原始行) |
| 6 | 群机器人 Webhook | 飞书群 → 设置 → 群机器人 | 如果换群，新建自定义机器人拿新 Webhook，更新 Secret `WEBHOOK_URL` |

---

## 3. 最常用：增加品类（以 2026-11 美区「洁牙片」「漱口水」为例）

**第一步永远是去底表拿关键词，不要自己猜英文前缀**：底表 `GMVMAX数据`(07aclQ) 每个品类占 6 列一个块，块内**第 4 行**的「品类」单元格就是要复制的关键词（SUMIFS 用 `*"关键词"*` 模糊匹配 Campaign name）。已确认位置：H4=PAP、N4=大促、T4=泡腾片、Z4=牙膏、AF4=洁牙片、AL4=头皮精华、AR4=漱口水。

然后**两个脚本都要改**（`daily_report_cloud.py` 和 `weekly_report_cloud.py`），各改三处：

1. **`CAT_ALIASES`**：加 `品类: ["关键词"]`。新项放字典**最前面**（顺序=匹配优先级）
2. **`CAT_DISPLAY`**：加显示名（一般和 key 相同）
3. **`US_CAT_ORDER`（美区）/ `MX_CAT_ORDER`（墨区）**：把新品类插到对应位置。日报和周报顺序不同是历史习惯（见 §8），保持即可
4. 同时在底表 `07aclQ` 复制一个品类块、把关键词单元格改成新品类词（<原负责人>交接前已建好洁牙片/漱口水块）

改完 `git push` 到 master，**下一个轮询轮自动生效**（无需重启任何东西）。

## 4. 调格式 / 改文案

- 日报板块标题、行格式在 `daily_report_cloud.py` 的文案拼接处（搜板块中文名定位）
- VSA 区块有 `if vd_cost > 0` 闸门：消耗为 0 的天只发月度行，不逐日刷 $0——这是设计不是 bug
- 品类行序号**从 1 连续编号**（2026-11-19 大宝确认）：只对当日有消耗的品类计数，不再沿用底表品类位次。日报与周报均已改，不要再改回跳号。
- 注意极小值：cost 为 $0.01~$0.49 时 `c > 0` 成立但取整显示成 `$0`，ROAS 会显得异常大，是历史测试 campaign，不是归类错误。

## 5. cron-job.org 重建教程（新账号用）

1. 注册 cron-job.org → Create Cronjob
2. URL：`https://api.github.com/repos/<你的GitHub账号>/feishu-daily-report/actions/workflows/daily-report.yml/dispatches`
   （仓库 Transfer 后把 `<你的GitHub账号>` 换成新 owner；周报 job 把 `daily-report.yml` 换成 `weekly-report.yml`）
3. Method：POST；Headers：`Authorization: Bearer <你的GitHub PAT>`、`Accept: application/vnd.github+json`
4. Body（JSON）：`{"ref":"master"}`
5. Schedule：日报 job = 每天 16:10~22:30 每 30 分钟；周报 job = 周一 16:20~20:00 每 30 分钟 + 20:00 一轮
6. GitHub PAT 自己新建：github.com → Settings → Developer settings → Personal access tokens（勾 repo + workflow 权限）

## 6. 试跑 / 手动补发

**本地试跑（不会真发到群）**——日报没有 dry-run 参数，必须用假 Webhook 骗过发送步骤：

```bash
FEISHU_APP_ID=xxx FEISHU_APP_SECRET=xxx \
WEBHOOK_URL=https://invalid.example/noop \
python daily_report_cloud.py --target-date "2026/11/16"
```

跑到第 4 步因假域名报错 = 取数和聚合已验证正常，**不会发消息**。
⚠️ 千万不要不带 `WEBHOOK_URL` 环境变量裸跑，会真发到群。

**线上补发**：仓库 → Actions → GMVMAX Daily Report → Run workflow → 填 `target_date`（如 `2026/11/16`）；发错了/漏发了用 `force=true` 强制重发（忽略防重发）。周报同理，`target_week` 填周一日期。

## 7. 常见坑（血泪教训，遇到先查这里）

1. **底表数字突然"变小/漏算"**：先查 `WBx2Yz` 的 L 列（日期转换）最新几行是否有值——导入回填有延迟，等几分钟再核对；别急着改公式
2. **用 API 读 07aclQ 计算值**要用 `valueRenderOption=FormattedValue`（ToString 对刚编辑过的公式格会返回公式文本，看起来像"全是 0"）
3. **GitHub schedule 会延迟数小时**：不要往 yml 里加白天时段的 schedule（曾导致凌晨误发），兜底只留深夜一轮（yml 注释里有详细说明）
4. **防重发把补发拦了**：手动补发时勾 `force=true`
5. **数据异常处理铁律**：底表数据缺失/疑似有误时，**先逐行核对原始数据，再单独飞书私聊负责人**（不能只在群里说一声了事）。接手后把"核对完发个人飞书"这个习惯建立起来——脚本不会自动发预警，这一步是人工的
6. 试跑必须绕系统代理：环境变量加 `NO_PROXY='*'`（本地网络走代理时）
7. 周报日期参数 = **周一**的日期（算当周一~周日）

## 8. 当前品类配置快照（2026-11-19 更新）

| 区域 | 日报顺序 | 周报顺序 |
|------|---------|---------|
| 美区 | 泡腾片 → 大促 → 洁牙片 → 漱口水 → 头皮精华 → 按摩霜 | 按摩霜 → 泡腾片 → 大促 → 洁牙片 → 漱口水 → 头皮精华 |
| 墨区 | 牙贴(PAP) → 泡腾片 → 牙膏 → 洁牙片 → 头皮精华 | 同日报 |

**匹配优先级：`CAT_ALIASES` 里「洁牙片」必须排第一**（2026-11-19 大宝确认）。含「洁牙片」的 campaign 一律归洁牙片，包括 `洁牙片5099+漱口水6427-1118` 这类组合；只含漱口水的仍归漱口水。改品类时两个脚本都要同步。

## 9. 交接后<原负责人>部分（写给<原负责人>）

- [ ] 把同事加为 GitHub collaborator（或 Transfer 仓库）
- [ ] 5 个 Secrets 的明文私下发同事
- [ ] cron-job.org 账号密码交接（或告知同事按 §5 自建）
- [ ] 底表（Wiki）加协作者
- [ ] 确认同事接手第一周内，自己每天抽查日报数字是否与底表一致（信任建立期）
