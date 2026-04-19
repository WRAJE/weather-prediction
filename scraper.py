"""
天气二四网 (tianqi24.com) 历史页爬虫。
单个城市只需抓取一次 /{city}/history.html，再过滤最近 12 个月月度数据。
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import date
from typing import Callable

import requests
from bs4 import BeautifulSoup

from weather_service import open_meteo_pipeline

log = logging.getLogger(__name__)

BASE = "https://www.tianqi24.com"

# 与前端热门城市一致；拼音与站点路径一致
CITY_PINYIN: dict[str, str] = {
    "北京": "beijing",
    "上海": "shanghai",
    "广州": "guangzhou",
    "深圳": "shenzhen",
    "杭州": "hangzhou",
    "南京": "nanjing",
    "成都": "chengdu",
    "重庆": "chongqing",
    "西安": "xian",
    "哈尔滨": "haerbin",
    "昆明": "kunming",
    "拉萨": "lasa",
    "武汉": "wuhan",
    "青岛": "qingdao",
    "天津": "tianjin",
    "苏州": "suzhou",
    "郑州": "zhengzhou",
    "长沙": "changsha",
    "济南": "jinan",
    "福州": "fuzhou",
    "厦门": "xiamen",
    "南昌": "nanchang",
    "沈阳": "shenyang",
    "长春": "changchun",
    "大连": "dalian",
    "石家庄": "shijiazhuang",
    "太原": "taiyuan",
    "合肥": "hefei",
    "南宁": "nanning",
    "贵阳": "guiyang",
    "海口": "haikou",
    "兰州": "lanzhou",
    "银川": "yinchuan",
    "乌鲁木齐": "wulumuqi",
}

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    "Connection": "keep-alive",
    "Referer": "https://www.tianqi24.com/",
}


def classify_weather_text(text: str) -> str:
    t = (text or "").strip()
    if "雪" in t:
        return "snowy"
    if "雨" in t or "雷" in t:
        return "rainy"
    if "雾" in t or "霾" in t:
        return "foggy"
    if "阴" in t and "云" not in t:
        return "overcast"
    if "云" in t:
        return "cloudy"
    return "sunny"


def _parse_temp(s: str) -> float | None:
    s = (s or "").replace("℃", "").replace("°", "").strip()
    m = re.search(r"-?\d+", s)
    if not m:
        return None
    return float(m.group())


def fetch_history_page(
    session: requests.Session,
    pinyin: str,
    timeout: int = 25,
) -> str:
    url = f"{BASE}/{pinyin}/history.html"
    r = session.get(url, timeout=timeout)
    if r.status_code != 200:
        raise RuntimeError(f"HTTP {r.status_code} for {url}")
    r.encoding = r.apparent_encoding or "utf-8"
    return r.text


@dataclass
class ScrapeConfig:
    interval_sec: float = 1.0
    jitter: float = 0.0


def _month_days(year: int, month: int) -> int:
    if month == 2:
        leap = year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)
        return 29 if leap else 28
    return 30 if month in {4, 6, 9, 11} else 31


def _normalize_counts(counts: dict[str, int], total_days: int) -> dict[str, int]:
    total = sum(counts.values())
    if total <= 0:
        counts["sunny"] = total_days
        return counts
    scaled = {
        k: int(round(v / total * total_days))
        for k, v in counts.items()
    }
    diff = total_days - sum(scaled.values())
    order = sorted(scaled, key=lambda k: scaled[k], reverse=True) or ["sunny"]
    idx = 0
    while diff != 0:
        k = order[idx % len(order)]
        if diff > 0:
            scaled[k] += 1
            diff -= 1
        elif scaled[k] > 0:
            scaled[k] -= 1
            diff += 1
        idx += 1
    return scaled


def estimate_monthly_weather_counts(
    annual_counts: dict[str, int],
    year: int,
    month: int,
    avg_high: float,
    avg_low: float,
    rainfall: float,
) -> dict[str, int]:
    days = _month_days(year, month)
    rain_bias = max(0.0, min(1.0, rainfall / max(days * 10.0, 1.0)))

    rainy = min(days, int(round(days * (0.08 + 0.45 * rain_bias))))
    snowy = 0
    foggy = 0

    if avg_low <= 0 or avg_high <= 6:
        snowy = min(days - rainy, max(0, int(round(annual_counts.get("snowy", 0) / 5))))
    if month in {11, 12, 1, 2, 3}:
        foggy = min(days - rainy - snowy, max(0, int(round((annual_counts.get("foggy", 0) / 6)))))

    remain = max(0, days - rainy - snowy - foggy)
    sun_w = annual_counts.get("sunny", 0) + max(0.0, 20 - rain_bias * 10 - max(0, month - 6))
    cloud_w = annual_counts.get("cloudy", 0) + 5
    over_w = annual_counts.get("overcast", 0) + rain_bias * 12
    denom = max(sun_w + cloud_w + over_w, 1)
    sunny = int(round(remain * sun_w / denom))
    cloudy = int(round(remain * cloud_w / denom))
    overcast = max(0, remain - sunny - cloudy)

    return _normalize_counts(
        {
            "sunny": sunny,
            "cloudy": cloudy,
            "overcast": overcast,
            "rainy": rainy,
            "snowy": snowy,
            "foggy": foggy,
        },
        days,
    )


def parse_history_html(html: str, months_yyyymm: list[str]) -> dict:
    try:
        soup = BeautifulSoup(html, "lxml")
    except Exception:
        soup = BeautifulSoup(html, "html.parser")

    page_text = " ".join(soup.get_text(" ", strip=True).split())

    annual_counts = {
        "sunny": 0,
        "cloudy": 0,
        "foggy": 0,
        "rainy": 0,
        "overcast": 0,
        "snowy": 0,
    }
    for pat, key in [
        (r"晴(\d+)天", "sunny"),
        (r"多云(\d+)天", "cloudy"),
        (r"(?:沙雾霾|雾霾|雾|霾)(\d+)天", "foggy"),
        (r"雨(\d+)天", "rainy"),
        (r"阴(\d+)天", "overcast"),
        (r"雪(\d+)天", "snowy"),
    ]:
        m = re.search(pat, page_text)
        if m:
            annual_counts[key] = int(m.group(1))

    article = None
    for a in soup.find_all("article"):
        txt = " ".join(a.get_text(" ", strip=True).split())
        if "全年每月平均气温数据" in txt and "总降雨" in txt:
            article = a
            break
    if article is None:
        raise RuntimeError("未找到 tianqi24 月度历史气温数据区块")

    rows = []
    for li in article.find_all("li"):
        cols = [x.get_text(" ", strip=True) for x in li.find_all("div", recursive=False)]
        if len(cols) < 7:
            continue
        month_label = cols[0].strip()
        if not re.match(r"^\d{4}年\d{2}月$", month_label):
            continue
        y, m = map(int, re.findall(r"\d+", month_label)[:2])
        yyyymm = f"{y}{m:02d}"
        if yyyymm not in months_yyyymm:
            continue
        hi = _parse_temp(cols[1])
        lo = _parse_temp(cols[2])
        if hi is None or lo is None:
            continue
        rainfall_match = re.search(r"-?\d+(?:\.\d+)?", cols[6])
        rainfall = float(rainfall_match.group()) if rainfall_match else 0.0
        counts = estimate_monthly_weather_counts(annual_counts, y, m, hi, lo, rainfall)
        rows.append(
            {
                "year": y,
                "month": m,
                "label": f"{y}年{m}月",
                "stats": [
                    round((hi + lo) / 2.0, 1),
                    round(hi, 1),
                    round(lo, 1),
                    counts["sunny"],
                    counts["cloudy"],
                    counts["overcast"],
                    counts["rainy"],
                    counts["snowy"],
                    counts["foggy"],
                ],
                "days_in_month": _month_days(y, m),
                "rainfall_mm": rainfall,
            }
        )

    if not rows:
        raise RuntimeError("tianqi24 历史页未解析到最近 12 个月数据")

    rows.sort(key=lambda x: (x["year"], x["month"]))
    by_cal = {str(x["month"]): x["stats"] for x in rows}
    totals = [0, 0, 0, 0, 0, 0]
    for row in rows:
        stats = row["stats"]
        totals[0] += stats[3]
        totals[1] += stats[4]
        totals[2] += stats[5]
        totals[3] += stats[6]
        totals[4] += stats[7]
        totals[5] += stats[8]
    return {
        "rolling_months": rows,
        "by_calendar_month": by_cal,
        "year_totals_by_type": totals,
        "daily_count": sum(x["days_in_month"] for x in rows),
        "annual_weather_counts": annual_counts,
    }


def supplement_missing_months(city_zh: str, payload: dict, months_yyyymm: list[str]) -> dict:
    existing = {
        f"{row['year']}{row['month']:02d}": row
        for row in payload["rolling_months"]
    }
    missing = [key for key in months_yyyymm if key not in existing]
    if not missing:
        return payload

    api = open_meteo_pipeline(city_zh)
    api_rows = {
        f"{row['year']}{row['month']:02d}": row
        for row in api.get("rolling_months", [])
    }
    for key in missing:
        row = api_rows.get(key)
        if row:
            row = dict(row)
            row["source_note"] = "open-meteo supplement"
            payload["rolling_months"].append(row)

    payload["rolling_months"].sort(key=lambda x: (x["year"], x["month"]))
    payload["by_calendar_month"] = {
        str(row["month"]): row["stats"] for row in payload["rolling_months"]
    }
    totals = [0, 0, 0, 0, 0, 0]
    for row in payload["rolling_months"]:
        stats = row["stats"]
        totals[0] += stats[3]
        totals[1] += stats[4]
        totals[2] += stats[5]
        totals[3] += stats[6]
        totals[4] += stats[7]
        totals[5] += stats[8]
    payload["year_totals_by_type"] = totals
    payload["daily_count"] = sum(row["days_in_month"] for row in payload["rolling_months"])
    if missing:
        payload["source"] = "tianqi24.com + open-meteo"
    return payload


def scrape_city_year(
    city_zh: str,
    months_yyyymm: list[str],
    config: ScrapeConfig | None = None,
    on_progress: Callable[[int, int, str], None] | None = None,
) -> dict:
    """
    爬取 tianqi24 历史总览页并过滤出滚动 12 个月。
    months_yyyymm: ['202505', '202506', ...]
    """
    cfg = config or ScrapeConfig()
    py = CITY_PINYIN.get(city_zh)
    if not py:
        raise ValueError(f"未配置拼音的城市: {city_zh}，请在 CITY_PINYIN 中添加或使用 API 城市搜索")

    session = requests.Session()
    session.headers.update(DEFAULT_HEADERS)

    total = 1
    if on_progress:
        on_progress(1, total, "history")
    html = fetch_history_page(session, py)
    parsed = parse_history_html(html, months_yyyymm)
    parsed = supplement_missing_months(city_zh, parsed, months_yyyymm)

    return {
        "city": city_zh,
        "geo": {"name": city_zh, "latitude": None, "longitude": None},
        "source": parsed.get("source", "tianqi24.com"),
        "rolling_months": parsed["rolling_months"],
        "by_calendar_month": parsed["by_calendar_month"],
        "year_totals_by_type": parsed["year_totals_by_type"],
        "daily_count": parsed["daily_count"],
        "annual_weather_counts": parsed["annual_weather_counts"],
        "range": {"months": months_yyyymm, "path": f"/{py}/history.html"},
    }


def months_for_rolling_window(today: date | None = None) -> list[str]:
    from weather_service import build_rolling_window

    start, end = build_rolling_window(today)
    out: list[str] = []
    y, m = start.year, start.month
    while date(y, m, 1) <= date(end.year, end.month, 1):
        out.append(f"{y}{m:02d}")
        m += 1
        if m > 12:
            m = 1
            y += 1
    return out
