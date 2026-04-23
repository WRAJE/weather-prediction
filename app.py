"""
WeatherMine API：天气二四网爬虫 + Open-Meteo 回退，服务单页前端。
"""
from __future__ import annotations

import logging
import traceback
from pathlib import Path

from flask import Flask, jsonify, request, send_from_directory
from flask_cors import CORS

from scraper import CITY_PINYIN, months_for_rolling_window, scrape_city_year
from weather_service import fetch_forecast_short, geocode_city, open_meteo_pipeline

logging.basicConfig(level=logging.INFO)
log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent
app = Flask(__name__, static_folder=str(ROOT))
CORS(app, resources={r"/api/*": {"origins": "*"}})


@app.route("/")
def index():
    return send_from_directory(ROOT, "前端.html")


@app.get("/api/cities")
def cities():
    return jsonify(
        {
            "cities": list(CITY_PINYIN.keys()),
            "pinyin": CITY_PINYIN,
            "note": "爬虫路径需拼音（如 /beijing/history.html）；其他城市可通过 Open-Meteo 地理编码扩展",
        }
    )


@app.post("/api/weather")
def weather():
    body = request.get_json(silent=True) or {}
    city = (body.get("city") or "").strip()
    mode = (body.get("mode") or "auto").lower()
    log.info("weather request city=%s mode=%s", city, mode)
    if not city:
        return jsonify({"error": "缺少 city"}), 400

    geo = geocode_city(city)
    payload: dict

    def attach_forecast(p: dict) -> dict:
        coord = geo if geo and geo.get("latitude") is not None else p.get("geo")
        if coord and coord.get("latitude") is not None:
            p["geo"] = {
                "name": coord.get("name") or city,
                "latitude": coord["latitude"],
                "longitude": coord["longitude"],
                "country": coord.get("country"),
                "admin1": coord.get("admin1"),
            }
            try:
                p["forecast_days"] = fetch_forecast_short(
                    float(coord["latitude"]),
                    float(coord["longitude"]),
                    days=16,
                )
            except Exception as e:
                log.warning("forecast failed: %s", e)
                p["forecast_days"] = []
        else:
            p.setdefault("forecast_days", [])
        return p

    if mode == "api":
        try:
            payload = open_meteo_pipeline(city)
            return jsonify(attach_forecast(payload))
        except Exception as e:
            log.exception("open-meteo")
            return jsonify({"error": str(e), "trace": traceback.format_exc()}), 500

    if mode == "scrape":
        try:
            months = months_for_rolling_window()
            payload = scrape_city_year(city, months)
            if not payload.get("rolling_months"):
                raise RuntimeError("解析结果为空，可能被反爬或页面结构变更")
            return jsonify(attach_forecast(payload))
        except Exception as e:
            log.exception("scrape")
            return jsonify(
                {"error": str(e), "hint": "可改用 mode=api 或检查网络/robots 合规性"}
            ), 502

    # auto：先爬后 API
    try:
        log.info("auto mode: trying scrape first for city=%s", city)
        months = months_for_rolling_window()
        payload = scrape_city_year(city, months)
        if payload.get("rolling_months") and payload.get("daily_count", 0) > 0:
            log.info(
                "auto mode: scrape succeeded city=%s source=%s daily_count=%s",
                city,
                payload.get("source"),
                payload.get("daily_count"),
            )
            return jsonify(attach_forecast(payload))
        log.info(
            "auto mode: scrape returned empty/insufficient data for city=%s, fallback to api",
            city,
        )
    except Exception as e:
        log.info("scrape fallback to api: %s", e)

    try:
        log.info("auto mode: requesting open-meteo for city=%s", city)
        payload = open_meteo_pipeline(city)
        log.info(
            "auto mode: open-meteo succeeded city=%s daily_count=%s",
            city,
            payload.get("daily_count"),
        )
        return jsonify(attach_forecast(payload))
    except Exception as e:
        log.exception("open-meteo")
        return jsonify({"error": str(e)}), 500


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5277, debug=True)
