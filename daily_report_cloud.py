#!/usr/bin/env python3
"""
GMVMAX 每日投放日报 — 云端版（飞书 Open API + Webhook）
不依赖 lark-cli，可直接在 GitHub Actions / 云函数 / 任何有 Python 的环境运行。

环境变量：
  FEISHU_APP_ID       — 飞书自建应用 App ID
  FEISHU_APP_SECRET   — 飞书自建应用 App Secret
  FEISHU_WIKI_TOKEN   — 飞书 Wiki 文档 token（URL 中 /wiki/ 后面的部分）
  FEISHU_SHEET_ID     — 目标 sheet ID
  WEBHOOK_URL         — 飞书自定义机器人 webhook 地址

用法：python daily_report_cloud.py [--target-date 2026/8/6]
默认：target-date = 昨天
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
READ_RANGE = "A1:K600"

# ===== VSA 数据（追加在日报末尾的 Ⅱ 段）=====
# 月度：读「总数据」表（本月全量口径，避免 MX-泡腾片表混入其他数据）
VSA_MONTH_SHEET_ID = os.environ.get("VSA_MONTH_SHEET_ID", "1edd5d")   # 总数据
VSA_MONTH_RANGE = "A1:L744"
# 当日：读「MX-泡腾片」表（每天一行，C=消耗，M=ROAS）
VSA_DAY_SHEET_ID = os.environ.get("VSA_DAY_SHEET_ID", "oJfIIQ")       # MX-泡腾片
VSA_DAY_RANGE = "A1:Q214"

# 状态文件：记录今日是否已发送，用于轮询模式防重发
STATE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "state.json")

BASE = "https://open.feishu.cn/open-apis"

# 北京时区（UTC+8），用于判断"昨天"和"今天"
BJ_OFFSET = datetime.timedelta(hours=8)


def now_beijing():
    return datetime.datetime.now(datetime.timezone.utc) + BJ_OFFSET


def yesterday_beijing():
    d = (datetime.datetime.now(datetime.timezone.utc) + BJ_OFFSET - datetime.timedelta(days=1)).date()
    return d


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

# 品类关键词映射（与本地版一致）
US_CAT_ORDER = ["泡腾片", "大促", "洁牙片", "漱口水", "头皮精华", "按摩霜"]
# 墨区品类顺序：牙贴 → 泡腾片 → 牙膏 → 洁牙片 → 头皮精华
# （2026-10-26 墨区新增「洁牙片」「头皮精华」，顺序与底表 GMVMAX数据(07aclQ) 品类块排列一致）
# （2026-11-17 美区新增「洁牙片」「漱口水」：底表 07aclQ 洁牙片块关键词=AF4、漱口水块关键词=AR4）
MX_CAT_ORDER = ["PAP", "泡腾片", "牙膏", "洁牙片", "头皮精华"]
# 巴西（2026-12-01 新增）：目前只有一个牙膏产品，识别关键词仍为「牙膏」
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
# 品类识别别名：Campaign name 含任一别名即归入该品类（顺序=匹配优先级）
# ⚠️ 关键词以底表 GMVMAX数据(07aclQ) 各品类块的 SUMIFS 条件为准（该表各块「品类」单元格的值），
#    不要自行猜测英文前缀。新增品类后若 campaign 命名变了，脚本会打印「未匹配到品类」告警。
CAT_ALIASES = {
    "洁牙片": ["洁牙片"],       # ⚠️ 必须排第一：含「洁牙片」的 campaign 一律归洁牙片，
                                #    包括「洁牙片5099+漱口水6427-1118」这类组合（2026-11-19 大宝确认）
    "漱口水": ["漱口水"],       # 美区新品（底表 07aclQ 漱口水块品类单元格=AR4「漱口水」）
    "头皮精华": ["头皮精华"],   # 墨区新品（底表 07aclQ 头皮精华块 SUMIFS 关键词=AL4「头皮精华」）
    "牙膏": ["牙膏"],         # 墨区/巴西牙膏（Campaign name 关键词都是「牙膏」）
    "PAP": ["PAP"],            # 墨区牙贴
    "泡腾片": ["泡腾片"],
    "按摩霜": ["按摩霜"],
    "大促": ["大促"],
}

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
    # valueRenderOption=ToString: 日期会返回 "2026/8/6" 而非 Excel 序列号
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
    """读任意 sheet，valueRenderOption=FormattedValue（公式表返回计算值）。
    返回原始二维数组（不转 str，保留数值/None）。失败返回 []（不阻断主流程）。"""
    range_encoded = urllib.parse.quote(f"{sheet_id}!{cell_range}", safe="")
    url = (f"{BASE}/sheets/v2/spreadsheets/{spreadsheet_token}/values/{range_encoded}"
           f"?valueRenderOption=FormattedValue")
    resp = feishu_get(url, token)
    if resp.get("code") != 0:
        print(f"  ⚠️ 读取 sheet {sheet_id} 失败: code={resp.get('code')} msg={resp.get('msg', '')}")
        return []
    return resp.get("data", {}).get("valueRange", {}).get("values", [])

def normalize_date(s):
    """'2026/8/1' / '2026/08/01' / '2026-8-1' → '2026/8/1'（无前导零），无法解析返回 None"""
    if s is None:
        return None
    m = re.match(r"^\s*(\d{4})[/\-.](\d{1,2})[/\-.](\d{1,2})\s*$", str(s))
    if m:
        return f"{m.group(1)}/{int(m.group(2))}/{int(m.group(3))}"
    return None

# ============== 数据处理（与本地版逻辑一致）=============
def excel_serial_to_date(serial):
    """Excel 日期序列号 → 'YYYY/M/D' 字符串"""
    try:
        n = int(float(serial))
    except (ValueError, TypeError):
        return None
    if n < 40000 or n > 60000:  # 合理范围检查（约 2009~2064 年）
        return None
    base = datetime.date(1899, 12, 30)
    d = base + datetime.timedelta(days=n)
    return f"{d.year}/{d.month}/{d.day}"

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
        # 归一化日期：统一转为 2026/8/21（无前导零），兼容字符串(2026/08/21)和Excel序列号(46223)
        normalized = normalize_date(date_str)
        if normalized:
            date_str = normalized
        else:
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

def aggregate(campaigns, target_date):
    daily = {"US": {}, "MX": {}, "BR": {}}
    daily_total_cost = 0.0
    daily_total_gmv = 0.0

    for c in campaigns:
        if c["date"] != target_date:
            continue
        country = c["country"]
        cat = match_category(c["name"])
        daily_total_cost += c["cost"]
        daily_total_gmv += c["gmv"]
        if cat:
            if cat not in daily[country]:
                daily[country][cat] = [0.0, 0.0]
            daily[country][cat][0] += c["cost"]
            daily[country][cat][1] += c["gmv"]

    parts = target_date.split("/")
    month_prefix = f"{parts[0]}/{parts[1]}/"
    monthly = {"US": [0.0, 0.0], "MX": [0.0, 0.0], "BR": [0.0, 0.0]}
    monthly_total_cost = 0.0
    monthly_total_gmv = 0.0

    for c in campaigns:
        if not c["date"].startswith(month_prefix):
            continue
        country = c["country"]
        monthly[country][0] += c["cost"]
        monthly[country][1] += c["gmv"]
        monthly_total_cost += c["cost"]
        monthly_total_gmv += c["gmv"]

    return {
        "daily": daily,
        "daily_total_cost": daily_total_cost,
        "daily_total_gmv": daily_total_gmv,
        "monthly": monthly,
        "monthly_total_cost": monthly_total_cost,
        "monthly_total_gmv": monthly_total_gmv,
    }

def roas(cost, gmv):
    return gmv / cost if cost > 0 else 0.0

# ============== VSA 数据（Ⅱ 段）=============
def fetch_vsa_month(token, spreadsheet_token, target_date):
    """8月VSA总消耗/ROAS：读「总数据」表(1edd5d)，当月 SUM(B列消耗) + SUM(L列实时GMV)。
    返回 (cost, gmv)；表读失败返回 (0.0, 0.0)。"""
    parts = target_date.split("/")
    month_prefix = f"{parts[0]}/{int(parts[1])}"
    values = fetch_sheet_formatted(token, spreadsheet_token, VSA_MONTH_SHEET_ID, VSA_MONTH_RANGE)
    if not values:
        return 0.0, 0.0
    cost_sum = 0.0
    gmv_sum = 0.0
    for r in values[1:]:  # 跳过表头
        if len(r) < 12:
            continue
        d = normalize_date(r[0])
        if not d or not d.startswith(month_prefix):
            continue
        try:
            cost_sum += float(r[1]) if str(r[1]).strip() else 0.0
        except (ValueError, TypeError):
            pass
        try:
            gmv_sum += float(r[11]) if r[11] is not None and str(r[11]).strip() else 0.0
        except (ValueError, TypeError):
            pass
    return cost_sum, gmv_sum

def fetch_vsa_day(token, spreadsheet_token, target_date):
    """当日VSA消耗/ROAS：读「MX-泡腾片」表(oJfIIQ)目标日期行，C列消耗 + M列ROAS。
    返回 (cost, roas) 或 None（没找到该日期/表读失败）。"""
    values = fetch_sheet_formatted(token, spreadsheet_token, VSA_DAY_SHEET_ID, VSA_DAY_RANGE)
    if not values:
        return None
    for r in values[1:]:
        if len(r) < 13:
            continue
        d = normalize_date(r[0])
        if d != target_date:
            continue
        try:
            cost = float(r[2]) if str(r[2]).strip() else 0.0
        except (ValueError, TypeError):
            cost = 0.0
        try:
            roas_val = float(r[12]) if str(r[12]).strip() else 0.0
        except (ValueError, TypeError):
            roas_val = 0.0
        return cost, roas_val
    return None

def fetch_vsa(token, spreadsheet_token, target_date):
    """组装 VSA 数据块；任一步失败都不阻断 GMVMAX 主流程。"""
    try:
        month_cost, month_gmv = fetch_vsa_month(token, spreadsheet_token, target_date)
        if month_cost <= 0 and month_gmv <= 0:
            return None
        day = fetch_vsa_day(token, spreadsheet_token, target_date)
        return {
            "month_cost": month_cost,
            "month_roas": roas(month_cost, month_gmv),
            "day": day,
        }
    except Exception as e:
        print(f"  ⚠️ VSA 数据读取异常（忽略，只发 GMVMAX）: {e}")
        return None

def generate_report(agg, target_date, vsa=None):
    parts = target_date.split("/")
    month_disp = f"{parts[1].lstrip('0')}月"
    day_disp = f"{parts[1].lstrip('0')}月{parts[2].lstrip('0')}日"

    out = []
    out.append(f"Ⅰ. {month_disp}GMVMAX总数据")
    mc, mg = agg["monthly_total_cost"], agg["monthly_total_gmv"]
    out.append(f"总消耗${mc:.0f} ，ROAS {roas(mc, mg):.2f}")
    us_mc, us_mg = agg["monthly"]["US"]
    out.append(f"美区：消耗${us_mc:.0f} ，ROAS {roas(us_mc, us_mg):.2f}")
    mx_mc, mx_mg = agg["monthly"]["MX"]
    out.append(f"墨区：消耗${mx_mc:.0f} ，ROAS {roas(mx_mc, mx_mg):.2f}")
    br_mc, br_mg = agg["monthly"]["BR"]
    out.append(f"巴西：消耗${br_mc:.0f} ，ROAS {roas(br_mc, br_mg):.2f}")
    out.append("")

    out.append(f"当日数据（{day_disp}）")
    dc, dg = agg["daily_total_cost"], agg["daily_total_gmv"]
    out.append(f"当日总消耗${dc:.0f} ，ROAS {roas(dc, dg):.2f}")

    us_dc = sum(v[0] for v in agg["daily"]["US"].values())
    us_dg = sum(v[1] for v in agg["daily"]["US"].values())
    out.append(f"【美区】总消耗${us_dc:.0f} ，ROAS {roas(us_dc, us_dg):.2f}")
    # 序号从 1 连续编号（2026-11-19 大宝确认）：只对「当日有消耗」的品类计数，
    # 不再沿用底表品类位次，避免出现 2. / 4. 这类跳号。
    idx = 0
    for cat in US_CAT_ORDER:
        if cat in agg["daily"]["US"]:
            c, g = agg["daily"]["US"][cat]
            if c > 0:
                idx += 1
                out.append(f"{idx}. {CAT_DISPLAY[cat]}：总消耗${c:.0f} ，ROAS {roas(c, g):.2f}")

    out.append("")
    mx_dc = sum(v[0] for v in agg["daily"]["MX"].values())
    mx_dg = sum(v[1] for v in agg["daily"]["MX"].values())
    out.append(f"【墨区】GMVMAX总消耗${mx_dc:.0f} ，ROAS {roas(mx_dc, mx_dg):.2f}")
    idx = 0
    for cat in MX_CAT_ORDER:
        if cat in agg["daily"]["MX"]:
            c, g = agg["daily"]["MX"][cat]
            if c > 0:
                idx += 1
                out.append(f"{idx}. {CAT_DISPLAY[cat]}：总消耗${c:.0f} ，ROAS {roas(c, g):.2f}")

    # ===== 巴西（只有牙膏一个产品）=====
    out.append("")
    br_dc = sum(v[0] for v in agg["daily"]["BR"].values())
    br_dg = sum(v[1] for v in agg["daily"]["BR"].values())
    out.append(f"【巴西】GMVMAX总消耗${br_dc:.0f} ，ROAS {roas(br_dc, br_dg):.2f}")
    idx = 0
    for cat in BR_CAT_ORDER:
        if cat in agg["daily"]["BR"]:
            c, g = agg["daily"]["BR"][cat]
            if c > 0:
                idx += 1
                out.append(f"{idx}. {CAT_DISPLAY[cat]}：总消耗${c:.0f} ，ROAS {roas(c, g):.2f}")

    # ===== Ⅱ. VSA 段（可选，有数据才追加）=====
    if vsa:
        out.append("")
        out.append(f"Ⅱ. {month_disp}VSA总消耗${vsa['month_cost']:.0f} ，ROAS {vsa['month_roas']:.2f}")
        if vsa["day"] is not None:
            vd_cost, vd_roas = vsa["day"]
            if vd_cost > 0:  # VSA 停投后当日消耗为 0，只保留月度行（2026-08-20 白姐确认 VSA 停投）
                out.append("")
                out.append(f"当日VSA数据（{day_disp}）")
                out.append(f"MX-泡腾片：总消耗${vd_cost:.0f} ，ROAS {vd_roas:.2f}")

    return "\n".join(out)

def _md(content):
    """卡片 2.0 markdown 组件。"""
    return {"tag": "markdown", "content": content}


def _card_table(cols, rows, page_size=20):
    """卡片 2.0 table 组件。"""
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


def build_daily_card(agg, target_date, vsa=None):
    """日报卡片：月度汇总表 + 三国「合计小标题 + 紧凑明细表」。"""
    parts = target_date.split("/")
    month_disp = f"{int(parts[1])}月"
    day_disp = f"{int(parts[1])}月{int(parts[2])}日"
    elements = []

    # Ⅰ. 月度汇总表（3 列紧凑）
    elements.append(_md(f"**Ⅰ. {month_disp}GMVMAX总数据**"))
    mc, mg = agg["monthly_total_cost"], agg["monthly_total_gmv"]
    rows = [{"region": "总计", "cost": round(mc, 2), "roas": round(roas(mc, mg), 2)}]
    for key, label in [("US", "美区"), ("MX", "墨区"), ("BR", "巴西")]:
        c, g = agg["monthly"][key]
        rows.append({"region": label, "cost": round(c, 2), "roas": round(roas(c, g), 2)})
    elements.append(_card_table([
        {"name": "region", "display_name": "区域", "data_type": "text", "width": "80px"},
        _num_col("cost", "消耗", "90px"),
        _num_col("roas", "ROAS", "80px", precision=2),
    ], rows, page_size=6))

    # 当日总览
    dc, dg = agg["daily_total_cost"], agg["daily_total_gmv"]
    elements.append(_md(f"**当日数据（{day_disp}）** · 总消耗 **${dc:,.0f}** ，ROAS **{roas(dc, dg):.2f}**"))

    # 各国：彩色合计小标题 + 品类明细表（3 列，无区域列）
    regions = [
        ("US", "美区", "blue", "#185FA5", US_CAT_ORDER),
        ("MX", "墨区", "green", "#3B6D11", MX_CAT_ORDER),
        ("BR", "巴西", "orange", "#854F0B", BR_CAT_ORDER),
    ]
    for key, label, card_color, hex_color, cat_order in regions:
        cats = agg["daily"][key]
        c = sum(v[0] for v in cats.values())
        g = sum(v[1] for v in cats.values())
        elements.append(_md(
            f"<font color='{card_color}'>**【{label}】合计 ${c:,.0f} · ROAS {roas(c, g):.2f}**</font>"))
        detail = []
        idx = 0
        for cat in cat_order:
            if cat in cats:
                cc, gg = cats[cat]
                if cc > 0:
                    idx += 1
                    detail.append({"product": f"{idx}. {CAT_DISPLAY[cat]}",
                                   "cost": round(cc, 2), "roas": round(roas(cc, gg), 2)})
        if detail:
            elements.append(_card_table([
                {"name": "product", "display_name": "产品", "data_type": "text", "width": "120px"},
                _num_col("cost", "消耗", "90px"),
                _num_col("roas", "ROAS", "80px", precision=2),
            ], detail, page_size=10))

    # Ⅱ. VSA（可选）
    if vsa:
        elements.append(_md(f"Ⅱ. {month_disp}VSA总消耗 **${vsa['month_cost']:,.0f}** ，"
                            f"ROAS **{vsa['month_roas']:.2f}**"))
        if vsa["day"] is not None and vsa["day"][0] > 0:
            vd_cost, vd_roas = vsa["day"]
            elements.append(_md(f"当日VSA（{day_disp}）· MX-泡腾片 消耗 **${vd_cost:,.0f}** ，"
                                f"ROAS **{vd_roas:.2f}**"))

    return {
        "schema": "2.0",
        "header": {"template": "blue",
                   "title": {"tag": "plain_text", "content": "📊 GMVMAX 日报"}},
        "body": {"elements": elements},
    }


def send_webhook(report_text):
    payload = json.dumps({"msg_type": "text", "content": {"text": report_text}}).encode("utf-8")
    req = urllib.request.Request(WEBHOOK_URL, data=payload,
                                  headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=15) as resp:
        result = json.loads(resp.read().decode("utf-8"))
        return result.get("code") == 0 or result.get("StatusCode") == 0


def send_card(card):
    """自定义机器人发卡片 2.0：card 字段直接传对象。失败返回 False 走文本兜底。"""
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
    if not WEBHOOK_URL:
        print("错误: 请设置 WEBHOOK_URL 环境变量")
        sys.exit(1)

    # 解析参数
    target_date = None
    force = False          # --force: 跳过"今天已发"检查
    no_check = False       # --no-check: 跳过"底表是否有数据"检查
    args = sys.argv[1:]
    i = 0
    while i < len(args):
        if args[i] == "--target-date" and i + 1 < len(args):
            target_date = args[i + 1]
            i += 2
        elif args[i] == "--force":
            force = True
            i += 1
        elif args[i] == "--no-check":
            no_check = True
            i += 1
        else:
            i += 1

    # 默认目标日期：北京时间昨天
    if not target_date:
        y = yesterday_beijing()
        target_date = f"{y.year}/{y.month}/{y.day}"

    today_str = now_beijing().strftime("%Y-%m-%d")
    print(f"当前北京时间: {now_beijing().strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"目标日期: {target_date}")
    print()

    # === 检查 1：今天是否已发送过该日期的日报 ===
    if not force:
        state = read_state()
        if state.get("last_sent_date") == today_str and state.get("last_sent_target") == target_date:
            print(f"⏭️ 今天已发送过 {target_date} 的日报，跳过（用 --force 可强制重发）")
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
    print("[3/4] 拉取数据并生成日报...")
    rows = fetch_sheet_data(token, spreadsheet_token)
    print(f"  拉取 {len(rows)} 行")
    campaigns = parse_rows(rows)

    # === 检查 2：底表是否有目标日期的数据 ===
    if not no_check and not force:
        has_data = any(c["date"] == target_date for c in campaigns)
        if not has_data:
            print(f"⏭️ 底表中暂无 {target_date} 的数据，跳过（等你贴数据后下次轮询自动发）")
            return

    agg = aggregate(campaigns, target_date)

    # 诊断：当日有消耗但没被归入任何品类的 Campaign（防新增品类命名对不上时静默漏行）
    unmatched = {}
    for c in campaigns:
        if c["date"] != target_date or c["cost"] <= 0:
            continue
        if match_category(c["name"]) is None:
            key = f'{c["country"]} | {c["name"]}'
            unmatched[key] = unmatched.get(key, 0.0) + c["cost"]
    if unmatched:
        print("  ⚠️ 以下 Campaign 有消耗但未匹配到品类（若属新品需在 CAT_ALIASES 加别名）:")
        for k, v in sorted(unmatched.items(), key=lambda x: -x[1]):
            print(f"     {k} | cost=${v:.2f}")

    vsa = fetch_vsa(token, spreadsheet_token, target_date)
    report_text = generate_report(agg, target_date, vsa)
    print("---")
    print(report_text)
    print("---")

    # 4. 发送（卡片优先，失败降级为纯文本）
    print("[4/4] 发送到飞书群...")
    daily_card = build_daily_card(agg, target_date, vsa)
    try:
        sent = send_card(daily_card)
    except Exception as e:
        print(f"  ⚠️ 卡片发送失败，降级为纯文本: {str(e)[:200]}")
        sent = False
    if not sent:
        sent = send_webhook(report_text)
    if sent:
        print("  ✅ 日报已发送")
        # 标记今天已发送，防止后续轮询重复发
        state = read_state()
        state["last_sent_date"] = today_str
        state["last_sent_target"] = target_date
        state["last_sent_at"] = now_beijing().strftime("%Y-%m-%d %H:%M:%S")
        write_state(state)
        print(f"  已更新 state.json: {state}")
    else:
        print("  ❌ 发送失败")
        sys.exit(1)

if __name__ == "__main__":
    main()
