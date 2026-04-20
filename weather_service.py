"""
聚合过去约 12 个月的气象日数据，生成与前端一致的月度统计向量。
优先使用 Open-Meteo Archive API（无需密钥、适合部署）；与爬虫结果结构一致。
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

import requests

log = logging.getLogger(__name__)

# 避免「北京」等短名称匹配到同名小地点；与爬虫城市列表一致
PRESET_COORDS: dict[str, tuple[float, float]] = {
    "北京": (39.9042, 116.4074),
    "上海": (31.2304, 121.4737),
    "广州": (23.1291, 113.2644),
    "深圳": (22.5431, 114.0579),
    "杭州": (30.2741, 120.1551),
    "南京": (32.0603, 118.7969),
    "成都": (30.5728, 104.0668),
    "重庆": (29.563, 106.5516),
    "西安": (34.3416, 108.9398),
    "哈尔滨": (45.8038, 126.535),
    "昆明": (25.0389, 102.7183),
    "拉萨": (29.65, 91.1),
    "武汉": (30.5928, 114.3055),
    "青岛": (36.0671, 120.3826),
    "天津": (39.0842, 117.2009),
    "苏州": (31.2989, 120.5853),
    "郑州": (34.7466, 113.6254),
    "长沙": (28.2282, 112.9388),
    "济南": (36.6512, 117.1201),
    "福州": (26.0745, 119.2965),
    "厦门": (24.4798, 118.0894),
    "南昌": (28.6829, 115.8582),
    "沈阳": (41.8057, 123.4315),
    "长春": (43.8171, 125.3235),
    "大连": (38.914, 121.6147),
    "石家庄": (38.0428, 114.5149),
    "太原": (37.8706, 112.5489),
    "合肥": (31.8206, 117.2272),
    "南宁": (22.817, 108.3669),
    "贵阳": (26.647, 106.6302),
    "海口": (20.0442, 110.1999),
    "兰州": (36.0611, 103.8343),
    "银川": (38.4872, 106.2309),
    "乌鲁木齐": (43.8256, 87.6168),
}

GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"

# 与前端 WEATHER 行一致: [avgT, maxT, minT, sunny, cloudy, overcast, rainy, snowy, foggy]


def wmo_to_bucket(code: float | int) -> str:
    c = int(code)
    if c == 0:
        return "sunny"
    if c in (1, 2):
        return "cloudy"
    if c == 3:
        return "overcast"
    if c in (45, 48):
        return "foggy"
    if c in (71, 73, 75, 77, 85, 86):
        return "snowy"
    # 雨、阵雨、雷暴、冻雨等
    if c in (
        51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 80, 81, 82, 95, 96, 99,
    ):
        return "rainy"
    return "cloudy"


def first_day_n_months_before(today: date, n: int) -> date:
    y, m = today.year, today.month
    m -= n
    while m <= 0:
        m += 12
        y -= 1
    return date(y, m, 1)


@dataclass
class DailyRow:
    day: date
    t_mean: float
    t_max: float
    t_min: float
    wtype: str


@dataclass
class MonthAgg:
    year: int
    month: int
    label: str
    avg_t: float = 0.0
    mean_of_max: float = 0.0
    mean_of_min: float = 0.0
    sunny: int = 0
    cloudy: int = 0
    overcast: int = 0
    rainy: int = 0
    snowy: int = 0
    foggy: int = 0
    days: int = 0

    def to_vector(self) -> list[float | int]:
        return [
            round(self.avg_t, 1),
            round(self.mean_of_max, 1),
            round(self.mean_of_min, 1),
            self.sunny,
            self.cloudy,
            self.overcast,
            self.rainy,
            self.snowy,
            self.foggy,
        ]


def _month_key(d: date) -> tuple[int, int]:
    return (d.year, d.month)


def aggregate_months(rows: list[DailyRow]) -> dict[tuple[int, int], MonthAgg]:
    buckets: dict[tuple[int, int], MonthAgg] = {}
    for r in rows:
        key = _month_key(r.day)
        if key not in buckets:
            y, m = key
            buckets[key] = MonthAgg(
                year=y,
                month=m,
                label=f"{y}年{m}月",
            )
        b = buckets[key]
        b.days += 1
        b.avg_t += r.t_mean
        b.mean_of_max += r.t_max
        b.mean_of_min += r.t_min
        if r.wtype == "sunny":
            b.sunny += 1
        elif r.wtype == "cloudy":
            b.cloudy += 1
        elif r.wtype == "overcast":
            b.overcast += 1
        elif r.wtype == "rainy":
            b.rainy += 1
        elif r.wtype == "snowy":
            b.snowy += 1
        elif r.wtype == "foggy":
            b.foggy += 1
    for b in buckets.values():
        if b.days:
            b.avg_t /= b.days
            b.mean_of_max /= b.days
            b.mean_of_min /= b.days
    return buckets


def _archive_end_date_allowed(today: date | None = None) -> date:
    """
    Open-Meteo Archive API rejects end_date on or after 'today':
    error example: end_date out of range ... to YYYY-MM-DD (yesterday).
    """
    t = today or date.today()
    return t - timedelta(days=1)


def fetch_open_meteo_daily(
    lat: float,
    lon: float,
    start: date,
    end: date,
    timeout: int = 60,
) -> list[DailyRow]:
    end_eff = min(end, _archive_end_date_allowed())
    if end_eff < start:
        log.warning(
            "archive range empty after clamp: start=%s end_req=%s end_eff=%s",
            start,
            end,
            end_eff,
        )
        return []

    params = {
        "latitude": lat,
        "longitude": lon,
        "start_date": start.isoformat(),
        "end_date": end_eff.isoformat(),
        "daily": [
            "weather_code",
            "temperature_2m_max",
            "temperature_2m_min",
            "temperature_2m_mean",
        ],
    }
    r = requests.get(ARCHIVE_URL, params=params, timeout=timeout)
    r.raise_for_status()
    j = r.json()
    daily = j.get("daily") or {}
    times = daily.get("time") or []
    codes = daily.get("weather_code") or []
    tmax = daily.get("temperature_2m_max") or []
    tmin = daily.get("temperature_2m_min") or []
    tmean = daily.get("temperature_2m_mean") or []
    out: list[DailyRow] = []
    for i, t in enumerate(times):
        d = date.fromisoformat(t)
        tm = tmean[i] if i < len(tmean) and tmean[i] is not None else None
        if tm is None:
            hi = float(tmax[i])
            lo = float(tmin[i])
            tm = (hi + lo) / 2.0
        out.append(
            DailyRow(
                day=d,
                t_mean=float(tm),
                t_max=float(tmax[i]),
                t_min=float(tmin[i]),
                wtype=wmo_to_bucket(codes[i] if i < len(codes) else 0),
            )
        )
    return out


def geocode_city(name: str) -> dict[str, Any] | None:
    if name in PRESET_COORDS:
        lat, lon = PRESET_COORDS[name]
        return {
            "name": name,
            "latitude": lat,
            "longitude": lon,
            "country": "中国",
            "admin1": None,
        }
    r = requests.get(
        GEOCODE_URL,
        params={"name": name, "count": 10, "language": "zh"},
        timeout=15,
    )
    r.raise_for_status()
    res = r.json().get("results") or []
    if not res:
        return None
    top = res[0]
    for item in res:
        nm = item.get("name") or ""
        if nm == name or name in nm:
            top = item
            break
    return {
        "name": top.get("name"),
        "latitude": top["latitude"],
        "longitude": top["longitude"],
        "country": top.get("country"),
        "admin1": top.get("admin1"),
    }


def build_rolling_window(today: date | None = None) -> tuple[date, date]:
    t = today or date.today()
    start = first_day_n_months_before(t, 11)
    return start, t


def open_meteo_pipeline(city_zh: str) -> dict[str, Any]:
    geo = geocode_city(city_zh)
    if not geo:
        raise ValueError(f"无法解析城市: {city_zh}")

    lat, lon = float(geo["latitude"]), float(geo["longitude"])
    start, end = build_rolling_window()
    end_archive = min(end, _archive_end_date_allowed())
    rows = fetch_open_meteo_daily(lat, lon, start, end)
    buckets = aggregate_months(rows)

    # 按时间顺序排列 12 个自然月桶（窗口内每月一条）
    ordered_keys = sorted(buckets.keys())
    rolling: list[dict[str, Any]] = []
    for key in ordered_keys:
        b = buckets[key]
        rolling.append(
            {
                "year": b.year,
                "month": b.month,
                "label": b.label,
                "stats": b.to_vector(),
                "days_in_month": b.days,
            }
        )

    by_cal: dict[str, list[float | int]] = {}
    for item in rolling:
        by_cal[str(item["month"])] = item["stats"]

    order = ["sunny", "cloudy", "overcast", "rainy", "snowy", "foggy"]
    totals = [0, 0, 0, 0, 0, 0]
    for r in rows:
        if r.wtype in order:
            totals[order.index(r.wtype)] += 1
        else:
            totals[1] += 1

    return {
        "city": city_zh,
        "geo": geo,
        "source": "open-meteo-archive",
        "range": {
            "start": start.isoformat(),
            "end": end_archive.isoformat(),
            "end_requested": end.isoformat(),
        },
        "rolling_months": rolling,
        "by_calendar_month": by_cal,
        "year_totals_by_type": totals,
        "daily_count": len(rows),
    }


def fetch_forecast_short(lat: float, lon: float, days: int = 16) -> list[dict[str, Any]]:
    """官方预报（未来数天），用于「未来逐日」展示。"""
    r = requests.get(
        FORECAST_URL,
        params={
            "latitude": lat,
            "longitude": lon,
            "daily": ["weather_code", "temperature_2m_max", "temperature_2m_min"],
            "forecast_days": min(days, 16),
            "timezone": "Asia/Shanghai",
        },
        timeout=30,
    )
    r.raise_for_status()
    j = r.json()
    d = j.get("daily") or {}
    times = d.get("time") or []
    codes = d.get("weather_code") or []
    tmax = d.get("temperature_2m_max") or []
    tmin = d.get("temperature_2m_min") or []
    out = []
    for i, t in enumerate(times):
        hi = float(tmax[i]) if i < len(tmax) else 0
        lo = float(tmin[i]) if i < len(tmin) else 0
        code = codes[i] if i < len(codes) else 0
        wt = wmo_to_bucket(code)
        out.append(
            {
                "date": t,
                "t_max": hi,
                "t_min": lo,
                "t_avg": (hi + lo) / 2,
                "wtype": wt,
                "weather_code": int(code),
            }
        )
    return out
