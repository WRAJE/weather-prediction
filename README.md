# WeatherMine — 历史天气采集与趋势分析

基于「天气二四网」网站爬取与 **Open-Meteo** 开放数据回退的 Web 应用：选择城市后拉取**过去约 12 个月**的日级天气，进行月度聚合、图表展示，并对**未来数月与逐日**给出统计推断与短期数值预报（Open-Meteo Forecast）。

## 功能概览

- **数据采集**：`auto` 模式优先按 `tianqi24.com/{城市拼音}/history.html` 逐月请求（可配置间隔）；若遇反爬/解析失败则自动改用 Open-Meteo Archive API。
- **数据处理**：天气文本分类、温度清洗、按自然月聚合为 9 维向量（均温、高低温均值、六类天气日数）。
- **分析展示**：月度温度曲线、天气类型分布、未来 6 个月同期统计推断、未来 30 天（含最多 16 天官方预报 + 其余统计模拟）。

## 环境要求

- Python 3.10+
- 现代浏览器（Chrome / Edge / Safari）

## 本地运行

```bash
cd "/path/to/weather prediction"
pip install -r requirements.txt
python app.py
```

浏览器打开 **http://127.0.0.1:5346/** （由 Flask 托管 `前端.html`）。

### API 说明

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/cities` | 内置可爬城市列表（拼音映射） |
| POST | `/api/weather` | JSON：`{"city":"北京","mode":"auto"}`，`mode` 可选 `auto` / `scrape` / `api` |

前端也可通过 `?api=http://127.0.0.1:5346` 指定后端基地址（用于静态托管场景）。

## 合规与伦理（课程报告可用要点）

- 爬取前查阅目标站 **robots.txt**；本项目对天气二四网采用**有限频次**（默认约 3s/页）、**浏览器 UA**，仅访问公开历史天气页。
- 数据为**公开气象记录**，不涉及个人隐私。
- 预测部分明确区分：**Open-Meteo 短期预报**与**基于历史同期的统计推断**，非官方气象服务。

## 部署提示

- 若目标站结构调整或访问异常，生产环境可仅使用 `mode=api`（Open-Meteo），或在本地网络运行爬虫模式。
- 勿在仓库中提交密钥；本项未使用需保密的 API Key。

## 项目结构

| 文件 | 说明 |
|------|------|
| `app.py` | Flask 入口、静态页、REST API |
| `scraper.py` | 天气二四网月度页解析与调度 |
| `weather_service.py` | Open-Meteo 地理编码、历史/预报聚合 |
| `前端.html` | 单页 UI（Tailwind CDN + Chart.js） |
| `requirements.txt` | Python 依赖 |

## 许可证

仅供课程学习与学术展示使用。
