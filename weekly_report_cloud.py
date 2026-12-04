#!/usr/bin/env python3
"""
GMVMAX 周度投放报告 — 云端版（飞书 Open API + Webhook）
每周一 16:20~20:00 由 cron-job.org 触发，计算【上周一~上周日】的周度数据。
数据源与日报一致：
  主表「GMVMAX后台数据」(WBx2Yz)  → 美区(1店)/墨区(MX)/巴西(BR) GMV 周度 + 品类
  总数据表 (1edd5d)               → VSA 周度（SUM 消耗 + SUM 实时GMV）
输出格式见 generate_report()，金额取整（跟日报一致），美区品类顺序=按摩霜→泡腾片→大促-US DEALS。

环境变量（与日报共用 GitHub Secrets，另加可选）：
  FEISHU_APP_ID / FEISHU_APP_SECRET / FEISHU_WIKI_TOKEN / FEISHU_SHEET_ID / WEBHOOK_URL
  FEISHU_TO_OPEN_ID  — 验证期设置：发给该 open_id 个人消息（需应用有 im:message:send_as_bot 权限）；不设置则发群 webhook

用法：
  python weekly_report_cloud.py                          # 默认：最近一个完整周（上周一~上周日）
  python weekly_report_cloud.py --target-week 2026/8/3   # 指定上周一，区间=[8/3, 8/9]
  python weekly_report_cloud.py --force                  # 强制重发（忽略 weekly_state.json，仍受发送窗口限制）
  python weekly_report_cloud.py --bypass-window          # 绕过发送窗口（仅供人工补发，正常情况不要用）
  python weekly_report_cloud.py --no-check               # 跳过「底表无数据」检查
  python weekly_report_cloud.py --dry-run                # 只打印报告，不发送、不写状态

发送窗口（2026-12-01 新增硬保护）：
  周报只允许在【北京时间周一 16:00~21:00】真正发给群。其余时间（含周二凌晨、
  GitHub Actions 延迟触发、任何人工/游离调用）一律拒绝发送，仅打印跳过原因。
  目的：杜绝非周一下午误发周报（2026-12-01 05:29 曾误发一次）。
  唯一例外是显式 --bypass-window，用于确需人工补发的场景。
"""
import json
import os
import re
import sys
import datetime
import urllib.request
import urllib.parse
import urllib.error

# ============== 配置 ==============
APP_ID = os.environ.get("FEISHU_APP_ID", "")
APP_SECRET = os.environ.get("FEISHU_APP_SECRET", "")
WIKI_TOKEN = os.environ.get("FEISHU_WIKI_TOKEN", "BWDPwP8gvirqj8kIHzUcTaZ5nNf")
SHEET_ID = os.environ.get("FEISHU_SHEET_ID", "WBx2Yz")
WEBHOOK_URL = os.environ.get("WEBHOOK_URL", "")
# 验证期发送目标：设置后改用应用 bot 给该 open_id 发个人消息（不开则发群 webhook）
FEISHU_TO_OPEN_ID = os.environ.get("FEISHU_TO_OPEN_ID", "")
READ_RANGE = "A1:K600"

# VSA 周度：读「总数据」表（A=日期, B=消耗, L=实时GMV）
VSA_WEEK_SHEET_ID = os.environ.get("VSA_WEEK_SHEET_ID", "1edd5d")
VSA_WEEK_RANGE = "A1:L744"

# 状态文件：记录本周是否已发送（独立于日报 state.json，互不干扰）
STATE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "weekly_state.json")

BASE = "https://open.feishu.cn/open-apis"
BJ_OFFSET = datetime.timedelta(hours=8)

# 周报品类顺序（用户确认：美区按示例 按摩霜→泡腾片→大促；墨区 牙贴→泡腾片→牙膏→洁牙片→头皮精华）
# （2026-11-17 美区新增「洁牙片」「漱口水」：底表 07aclQ 洁牙片块关键词=AF4、漱口水块关键词=AR4）
US_CAT_ORDER = ["按摩霜", "泡腾片", "大促", "洁牙片", "漱口水", "头皮精华"]
# 墨区品类顺序与底表 GMVMAX数据(07aclQ) 品类块排列一致；2026-10-26 新增「洁牙片」「头皮精华」
MX_CAT_ORDER = ["PAP", "泡腾片", "牙膏", "洁牙片", "头皮精华"]
# 巴西（2026-12-01 新增）：只有牙膏一个产品，识别关键词仍为「牙膏」
BR_CAT_ORDER = ["牙膏"]
CAT_DISPLAY = {
    "PAP": "牙贴",
    "泡腾片": "泡腾片",
    "牙膏": "牙膏",
    "洁牙片": "洁牙片",
    "漱口水": "漱口水",
    "头皮精华": "头皮精华",
    "按摩霜": "按摩霜",
    "大促": "大促-US DEALS",
}
# 品类识别别名（与日报脚本一致）
# ⚠️ 关键词以底表 GMVMAX数据(07aclQ) 各品类块的 SUMIFS 条件为准，不要自行猜测英文前缀
CAT_ALIASES = {
    "洁牙片": ["洁牙片"],       # ⚠️ 必须排第一：含「洁牙片」的一律归洁牙片，含「洁牙片+漱口水」组合（2026-11-19 确认）
    "漱口水": ["漱口水"],       # 美区新品（底表 07aclQ 漱口水块品类单元格=AR4「漱口水」）
    "头皮精华": ["头皮精华"],   # 墨区新品（底表 07aclQ 头皮精华块 SUMIFS 关键词=AL4「头皮精华」）
    "牙膏": ["牙膏"],         # 墨区/巴西牙膏（Campaign name 关键词都是「牙膏」）
    "PAP": ["PAP"],
    "泡腾片": ["泡腾片"],
    "按摩霜": ["按摩霜"],
    "大促": ["大促"],
}


def now_beijing():
    return datetime.datetime.now(datetime.timezone.utc) + BJ_OFFSET


def in_send_window(now):
    """发送窗口：北京时间周一 16:00~21:00。
    周报只允许此时段发群；其余时间（含周二凌晨、GitHub 延迟触发、人工误调）一律拒绝。
    now 为带时区 aware 的 datetime。
    """
    return now.weekday() == 0 and 16 <= now.hour < 21


def read_state():
    if not os.path.exists(STATE_FILE):
        return {}
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        return {}


def write_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2, ensure_ascii=False)


# ============== 飞书 API ==============
def feishu_post(url, data, token=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    payload = json.dumps(data).encode("utf-8")
    req = urllib.request.Request(url, data=payload, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode("utf-8"))


def feishu_get(url, token):
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"}, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8")
        try:
            return json.loads(body)
        except json.JSONDecodeError:
            return {"code": -1, "msg": f"HTTP {e.code}: {body[:300]}"}


def get_tenant_token():
    resp = feishu_post(f"{BASE}/auth/v3/tenant_access_token/internal", {
        "app_id": APP_ID, "app_secret": APP_SECRET
    })
    if resp.get("code") != 0:
        print(f"获取 token 失败: {resp}")
        sys.exit(1)
    return resp["tenant_access_token"]


def get_spreadsheet_token(token):
    resp = feishu_get(f"{BASE}/wiki/v2/spaces/get_node?token={WIKI_TOKEN}&obj_type=wiki", token)
    if resp.get("code") != 0:
        print(f"获取 wiki node 失败: {resp.get('msg', '')}")
        sys.exit(1)
    node = resp["data"]["node"]
    if node.get("obj_type") != "sheet":
        print(f"Wiki 文档类型不是 sheet: {node.get('obj_type')}")
        sys.exit(1)
    return node["obj_token"]


def fetch_sheet_data(token, spreadsheet_token):
    """读主表，ToString 模式（日期显示为 2026/8/6）"""
    range_encoded = urllib.parse.quote(f"{SHEET_ID}!{READ_RANGE}", safe="")
    url = (f"{BASE}/sheets/v2/spreadsheets/{spreadsheet_token}/values/{range_encoded}"
           f"?valueRenderOption=ToString")
    resp = feishu_get(url, token)
    if resp.get("code") != 0:
        print(f"读取 sheet 失败: code={resp.get('code')} msg={resp.get('msg', '')}")
        sys.exit(1)
    values = resp.get("data", {}).get("valueRange", {}).get("values", [])
    rows = []
    for row in values:
        rows.append([str(v).strip() if v is not None else "" for v in row])
    return rows


def fetch_sheet_formatted(token, spreadsheet_token, sheet_id, cell_range):
    """读任意 sheet，FormattedValue 模式（公式表返回计算值）。失败返回 []。"""
    range_encoded = urllib.parse.quote(f"{sheet_id}!{cell_range}", safe="")
    url = (f"{BASE}/sheets/v2/spreadsheets/{spreadsheet_token}/values/{range_encoded}"
           f"?valueRenderOption=FormattedValue")
    resp = feishu_get(url, token)
    if resp.get("code") != 0:
        print(f"  ⚠️ 读取 sheet {sheet_id} 失败: code={resp.get('code')} msg={resp.get('msg', '')}")
        return []
    return resp.get("data", {}).get("valueRange", {}).get("values", [])


def normalize_date(s):
    """'2026/8/1' / '2026/08/01' / '2026-8-1' → '2026/8/1'；无法解析返回 None"""
    if s is None:
        return None
    m = re.match(r"^\s*(\d{4})[/\-.](\d{1,2})[/\-.](\d{1,2})\s*$", str(s))
    if m:
        return f"{m.group(1)}/{int(m.group(2))}/{int(m.group(3))}"
    return None


def excel_serial_to_date(serial):
    """Excel 日期序列号 → 'YYYY/M/D' 字符串"""
    try:
        n = int(float(serial))
    except (ValueError, TypeError):
        return None
    if n < 40000 or n > 60000:
        return None
    base = datetime.date(1899, 12, 30)
    d = base + datetime.timedelta(days=n)
    return f"{d.year}/{d.month}/{d.day}"


def str_to_date(s):
    """'2026/8/3' → datetime.date；失败返回 None"""
    d = normalize_date(s)
    if not d:
        return None
    try:
        y, m, day = map(int, d.split("/"))
        return datetime.date(y, m, day)
    except ValueError:
        return None


# ============== 数据处理（与日报一致）=============
def parse_rows(rows):
    campaigns = []
    for cols in rows:
        if len(cols) < 11:
            continue
        shop = cols[0].strip()
        campaign_name = cols[2].strip()
        cost_str = cols[3].strip()
        gmv_str = cols[7].strip()
        date_str = cols[10].strip()

        if "日期" in date_str or "Cost" in cost_str or shop == "店铺":
            continue
        if not shop or not date_str:
            continue
        if "/" not in date_str:
            converted = excel_serial_to_date(date_str)
            if converted:
                date_str = converted
            else:
                continue

        try:
            cost = float(cost_str) if cost_str else 0.0
        except ValueError:
            cost = 0.0
        try:
            gmv = float(gmv_str) if gmv_str else 0.0
        except ValueError:
            gmv = 0.0

        country = ("US" if ("1" in shop and "店" in shop)
                   else "MX" if shop == "MX"
                   else "BR" if shop == "BR" else None)
        if not country:
            continue

        campaigns.append({
            "shop": shop, "country": country, "name": campaign_name,
            "cost": cost, "gmv": gmv, "date": date_str,
        })
    return campaigns


def match_category(name):
    low = str(name).lower()
    for cat, aliases in CAT_ALIASES.items():
        for a in aliases:
            if a.lower() in low:
                return cat
    return None


def roas(cost, gmv):
    return gmv / cost if cost > 0 else 0.0


def aggregate_week(campaigns, start, end):
    """按 [start, end] 日期区间聚合主表数据。
    返回 (us, mx, br, row_count)：
      us/mx/br = {"cost": float, "gmv": float, "cats": {品类: [cost, gmv]}}
      row_count = 区间内有效行数（用于「底表无数据」检查）"""
    us = {"cost": 0.0, "gmv": 0.0, "cats": {}}
    mx = {"cost": 0.0, "gmv": 0.0, "cats": {}}
    br = {"cost": 0.0, "gmv": 0.0, "cats": {}}
    buckets = {"US": us, "MX": mx, "BR": br}
    row_count = 0
    for c in campaigns:
        d = str_to_date(c["date"])
        if not d or not (start <= d <= end):
            continue
        row_count += 1
        bucket = buckets[c["country"]]
        bucket["cost"] += c["cost"]
        bucket["gmv"] += c["gmv"]
        cat = match_category(c["name"])
        if cat:
            if cat not in bucket["cats"]:
                bucket["cats"][cat] = [0.0, 0.0]
            bucket["cats"][cat][0] += c["cost"]
            bucket["cats"][cat][1] += c["gmv"]
    return us, mx, br, row_count


def fetch_vsa_week(token, spreadsheet_token, start, end):
    """VSA 周度：读「总数据」表(1edd5d)，区间内 SUM(B列消耗)+SUM(L列实时GMV)。
    返回 (cost, gmv)；区间内无数据或表读失败返回 None（省略 VSA 行）。"""
    values = fetch_sheet_formatted(token, spreadsheet_token, VSA_WEEK_SHEET_ID, VSA_WEEK_RANGE)
    if not values:
        return None
    cost_sum = 0.0
    gmv_sum = 0.0
    found = False
    for r in values[1:]:  # 跳过表头
        if len(r) < 12:
            continue
        d = str_to_date(r[0])
        if not d or not (start <= d <= end):
            continue
        found = True
        try:
            cost_sum += float(r[1]) if str(r[1]).strip() else 0.0
        except (ValueError, TypeError):
            pass
        try:
            gmv_sum += float(r[11]) if r[11] is not None and str(r[11]).strip() else 0.0
        except (ValueError, TypeError):
            pass
    if not found:
        return None
    return cost_sum, gmv_sum


# ============== 周报生成 ==============
def format_week_range(start, end):
    """标题日期：'8月3日-8月9日'（跨月自动 '7月28日-8月3日'）"""
    return f"{start.month}月{start.day}日-{end.month}月{end.day}日"


def generate_report(us, mx, br, vsa, start, end):
    out = []
    out.append(f"周度数据（{format_week_range(start, end)}）")

    # ---- 美区（主表 1店）----
    if us["cost"] > 0:
        out.append(f"【美区】总消耗${us['cost']:.0f} ，ROAS {roas(us['cost'], us['gmv']):.2f}")
        idx = 0
        for cat in US_CAT_ORDER:
            if cat in us["cats"]:
                c, g = us["cats"][cat]
                if c > 0:
                    idx += 1
                    out.append(f"{idx}. {CAT_DISPLAY[cat]}：消耗${c:.0f}，ROAS {roas(c, g):.2f}")

    # ---- 墨区（主表 MX = GMV 部分 + 总数据表 = VSA 部分）----
    vsa_cost = vsa[0] if vsa else 0.0
    vsa_gmv = vsa[1] if vsa else 0.0
    mx_total_cost = mx["cost"] + vsa_cost
    mx_total_gmv = mx["gmv"] + vsa_gmv

    if mx_total_cost > 0:
        if us["cost"] > 0:
            out.append("")
        out.append(f"【墨区】总消耗${mx_total_cost:.0f} ，ROAS {roas(mx_total_cost, mx_total_gmv):.2f}")
        if mx["cost"] > 0:
            out.append(f"（GMV）总消耗：${mx['cost']:.0f} ，ROAS {roas(mx['cost'], mx['gmv']):.2f}")
            idx = 0
            for cat in MX_CAT_ORDER:
                if cat in mx["cats"]:
                    c, g = mx["cats"][cat]
                    if c > 0:
                        idx += 1
                        out.append(f"{idx}. {CAT_DISPLAY[cat]}：消耗${c:.0f}，ROAS {roas(c, g):.2f}")
        if vsa is not None:
            out.append(f"（VSA）总消耗：${vsa_cost:.0f} ，ROAS {roas(vsa_cost, vsa_gmv):.2f}")

    # ---- 巴西（GMVMAX，只有牙膏一个产品）----
    if br["cost"] > 0 or br["gmv"] > 0:
        if us["cost"] > 0 or mx_total_cost > 0:
            out.append("")
        out.append(f"【巴西】GMVMAX总消耗${br['cost']:.0f} ，ROAS {roas(br['cost'], br['gmv']):.2f}")
        idx = 0
        for cat in BR_CAT_ORDER:
            if cat in br["cats"]:
                c, g = br["cats"][cat]
                if c > 0:
                    idx += 1
                    out.append(f"{idx}. {CAT_DISPLAY[cat]}：消耗${c:.0f}，ROAS {roas(c, g):.2f}")

    return "\n".join(out)


def _md(content):
    return {"tag": "markdown", "content": content}


def _card_table(cols, rows, page_size=20):
    return {
        "tag": "table",
        "page_size": page_size,
        "row_height": "auto",
        "header_style": {"text_align": "left", "background_style": "grey",
                         "text_color": "default", "bold": True},
        "columns": cols,
        "rows": rows,
    }


def _num_col(name, display_name, width, precision=0):
    return {"name": name, "display_name": display_name, "data_type": "number",
            "format": {"precision": precision, "separator": precision == 0},
            "width": width, "horizontal_align": "right"}


def build_weekly_card(us, mx, br, vsa, start, end):
    """周报卡片：周度总览 + 三国「合计小标题 + 紧凑明细表」。"""
    elements = [_md(f"**周度数据（{format_week_range(start, end)}）**")]

    vsa_cost = vsa[0] if vsa else 0.0
    vsa_gmv = vsa[1] if vsa else 0.0
    mx_total_cost = mx["cost"] + vsa_cost
    mx_total_gmv = mx["gmv"] + vsa_gmv
    total_cost = us["cost"] + mx_total_cost + br["cost"]
    total_gmv = us["gmv"] + mx_total_gmv + br["gmv"]
    if total_cost > 0:
        elements.append(_md(f"总消耗 **${total_cost:,.0f}** ，ROAS **{roas(total_cost, total_gmv):.2f}**"))

    def add_region(label, color, total_c, total_g, items):
        if total_c <= 0:
            return
        elements.append(_md(
            f"<font color='{color}'>**【{label}】合计 ${total_c:,.0f} · ROAS {roas(total_c, total_g):.2f}**</font>"))
        if items:
            elements.append(_card_table([
                {"name": "product", "display_name": "产品", "data_type": "text", "width": "120px"},
                _num_col("cost", "消耗", "90px"),
                _num_col("roas", "ROAS", "80px", precision=2),
            ], items, page_size=10))

    items = []
    idx = 0
    for cat in US_CAT_ORDER:
        if cat in us["cats"]:
            c, g = us["cats"][cat]
            if c > 0:
                idx += 1
                items.append({"product": f"{idx}. {CAT_DISPLAY[cat]}",
                              "cost": round(c, 2), "roas": round(roas(c, g), 2)})
    add_region("美区", "blue", us["cost"], us["gmv"], items)

    items = []
    if mx["cost"] > 0:
        items.append({"product": "GMVMAX",
                      "cost": round(mx["cost"], 2), "roas": round(roas(mx["cost"], mx["gmv"]), 2)})
        idx = 0
        for cat in MX_CAT_ORDER:
            if cat in mx["cats"]:
                c, g = mx["cats"][cat]
                if c > 0:
                    idx += 1
                    items.append({"product": f"{idx}. {CAT_DISPLAY[cat]}",
                                  "cost": round(c, 2), "roas": round(roas(c, g), 2)})
    if vsa is not None:
        items.append({"product": "VSA（泡腾片）",
                      "cost": round(vsa_cost, 2), "roas": round(roas(vsa_cost, vsa_gmv), 2)})
    add_region("墨区", "green", mx_total_cost, mx_total_gmv, items)

    items = []
    idx = 0
    for cat in BR_CAT_ORDER:
        if cat in br["cats"]:
            c, g = br["cats"][cat]
            if c > 0:
                idx += 1
                items.append({"product": f"{idx}. {CAT_DISPLAY[cat]}",
                              "cost": round(c, 2), "roas": round(roas(c, g), 2)})
    add_region("巴西", "orange", br["cost"], br["gmv"], items)

    return {
        "schema": "2.0",
        "header": {"template": "blue",
                   "title": {"tag": "plain_text", "content": "📈 GMVMAX 周报"}},
        "body": {"elements": elements},
    }


def send_report(report_text):
    """发送周报：
    - 设置了 FEISHU_TO_OPEN_ID → 用应用 bot API 发个人消息（验证期用）
    - 否则 → 用 WEBHOOK_URL 发群（正式上线用）"""
    if FEISHU_TO_OPEN_ID:
        token = get_tenant_token()
        url = (f"{BASE}/im/v1/messages?receive_id_type=open_id")
        payload = {
            "receive_id": FEISHU_TO_OPEN_ID,
            "msg_type": "text",
            "content": json.dumps({"text": report_text}, ensure_ascii=False),
        }
        resp = feishu_post(url, payload, token=token)
        if resp.get("code") != 0:
            print(f"  ❌ 发个人消息失败: code={resp.get('code')} msg={resp.get('msg', '')}")
            return False
        return True

    payload = json.dumps({"msg_type": "text", "content": {"text": report_text}}).encode("utf-8")
    req = urllib.request.Request(WEBHOOK_URL, data=payload,
                                  headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=15) as resp:
        result = json.loads(resp.read().decode("utf-8"))
        return result.get("code") == 0 or result.get("StatusCode") == 0


def send_card(card):
    """自定义机器人发卡片 2.0：card 字段直接传对象。"""
    payload = json.dumps({"msg_type": "interactive", "card": card},
                         ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(WEBHOOK_URL, data=payload,
                                  headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=15) as resp:
        result = json.loads(resp.read().decode("utf-8"))
        return result.get("code") == 0 or result.get("StatusCode") == 0


# ============== 主流程 ==============
def main():
    if not APP_ID or not APP_SECRET:
        print("错误: 请设置 FEISHU_APP_ID 和 FEISHU_APP_SECRET 环境变量")
        sys.exit(1)

    # 解析参数
    target_week = None
    force = False
    no_check = False
    dry_run = False
    bypass_window = False
    args = sys.argv[1:]
    i = 0
    while i < len(args):
        if args[i] == "--target-week" and i + 1 < len(args):
            target_week = args[i + 1]
            i += 2
        elif args[i] == "--force":
            force = True
            i += 1
        elif args[i] == "--bypass-window":
            bypass_window = True
            i += 1
        elif args[i] == "--no-check":
            no_check = True
            i += 1
        elif args[i] == "--dry-run":
            dry_run = True
            i += 1
        else:
            i += 1

    # === 硬守卫 0：发送时段检查（最高优先级，在一切发送动作之前）===
    # 只有北京时间周一 16:00~21:00 允许真正发群；--bypass-window 仅供人工补发。
    # dry-run 只打印不发送，不受此限制。
    now0 = now_beijing()
    if not dry_run and not bypass_window and not in_send_window(now0):
        weekday_cn = "一二三四五六日"[now0.weekday()]
        print(f"⏭️ 非周报发送窗口，拒绝发送：当前北京时间 "
              f"{now0.strftime('%Y-%m-%d %H:%M')}（周{weekday_cn}）。"
              f"周报仅允许周一 16:00~21:00 发送；如确需补发请显式加 --bypass-window。")
        return

    # 周区间：指定 target-week（上周一）→ [target, target+6]；否则最近完整周
    if target_week:
        start = str_to_date(target_week)
        if not start:
            print(f"错误: 无法解析 --target-week {target_week}（格式 2026/8/3）")
            sys.exit(1)
        end = start + datetime.timedelta(days=6)
    else:
        today = now_beijing().date()
        end = today - datetime.timedelta(days=today.weekday() + 1)  # 最近一个周日
        start = end - datetime.timedelta(days=6)
    week_key = start.isoformat()  # 如 "2026-08-03"

    print(f"当前北京时间: {now_beijing().strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"周度区间: {start} ~ {end}")

    # === 检查 1：本周是否已发送 ===
    if not force:
        state = read_state()
        if state.get("last_sent_week_start") == week_key:
            print(f"⏭️ 本周（{week_key}）周报已发送，跳过（用 --force 可强制重发）")
            return

    # 1. 获取 token
    print("[1/4] 获取飞书 token...")
    token = get_tenant_token()
    print("  OK")

    # 2. 获取 spreadsheet token
    print("[2/4] 获取表格 token...")
    spreadsheet_token = get_spreadsheet_token(token)
    print(f"  OK: {spreadsheet_token}")

    # 3. 拉数据 + 聚合
    print("[3/4] 拉取数据并聚合周度...")
    rows = fetch_sheet_data(token, spreadsheet_token)
    print(f"  主表拉取 {len(rows)} 行")
    campaigns = parse_rows(rows)
    us, mx, br, row_count = aggregate_week(campaigns, start, end)
    print(f"  区间内主表 {row_count} 行（美区${us['cost']:.0f} / "
          f"墨区GMV${mx['cost']:.0f} / 巴西${br['cost']:.0f}）")

    # === 检查 2：底表区间内是否有数据 ===
    if not no_check and not force and row_count == 0:
        print(f"⏭️ 底表中暂无 {start}~{end} 的数据，跳过（等你贴数据后下次轮询自动发）")
        return

    vsa = fetch_vsa_week(token, spreadsheet_token, start, end)
    if vsa:
        print(f"  VSA周度: 消耗${vsa[0]:.0f} / GMV${vsa[1]:.0f}")
    else:
        print("  VSA周度: 区间内无数据")

    report_text = generate_report(us, mx, br, vsa, start, end)
    print("---")
    print(report_text)
    print("---")

    if dry_run:
        print("(dry-run) 不发送、不写状态。")
        return

    # 4. 发送
    if not WEBHOOK_URL and not FEISHU_TO_OPEN_ID:
        print("错误: 请设置 WEBHOOK_URL 或 FEISHU_TO_OPEN_ID 环境变量")
        sys.exit(1)
    print("[4/4] 发送飞书消息...")
    weekly_card = build_weekly_card(us, mx, br, vsa, start, end)
    try:
        sent = send_card(weekly_card)
    except Exception as e:
        print(f"  ⚠️ 卡片发送失败，降级为纯文本: {str(e)[:200]}")
        sent = False
    if not sent:
        sent = send_report(report_text)
    if sent:
        print("  ✅ 周报已发送")
        state = read_state()
        state["last_sent_week_start"] = week_key
        state["last_sent_at"] = now_beijing().strftime("%Y-%m-%d %H:%M:%S")
        write_state(state)
        print(f"  已更新 weekly_state.json: {state}")
    else:
        print("  ❌ 发送失败")
        sys.exit(1)


if __name__ == "__main__":
    main()
