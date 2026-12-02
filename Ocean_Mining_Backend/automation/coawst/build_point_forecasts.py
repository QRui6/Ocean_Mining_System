#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""COAWST 数据 -> 采样点点级预报 SQL（本地实验）。

读取本地已下载的 20261125 数据，对 forecast_points 中的点取最近格点，
输出 point_forecasts_hourly/daily 与 region_forecasts_hourly/daily 的 SQL。

依赖：numpy pandas h5py netCDF4
"""
from __future__ import annotations

import argparse
import json
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import h5py
from netCDF4 import Dataset, num2date

CST = timezone(timedelta(hours=8))
STEP = 3
GUST_FACTOR = 1.3  # 海上阵风因子：模式未输出阵风，用平均风速经验放大


def num(v):
    if v is None:
        return "NULL"
    f = float(v)
    if not math.isfinite(f):
        return "NULL"
    return f"{f:.3f}"


def q(v):
    return "NULL" if v is None else "'" + str(v).replace("'", "''") + "'"


def circ_mean(vals):
    a = [v for v in vals if v is not None and math.isfinite(v)]
    if not a:
        return None
    rad = np.deg2rad(np.array(a))
    s, c = float(np.mean(np.sin(rad))), float(np.mean(np.cos(rad)))
    if s == 0 and c == 0:
        return None
    return (math.degrees(math.atan2(s, c)) + 360.0) % 360.0


def parse_times(arr):
    out = []
    for row in arr:
        t = "".join(c.decode() if isinstance(c, bytes) else str(c) for c in row)
        out.append(datetime.strptime(t, "%Y-%m-%d_%H:%M:%S").replace(tzinfo=timezone.utc))
    return out


def s_mean(vals):
    a = [v for v in vals if v is not None and math.isfinite(v)]
    return sum(a) / len(a) if a else None


def s_max(vals):
    a = [v for v in vals if v is not None and math.isfinite(v)]
    return max(a) if a else None


def load_swan(folder: Path, name: str):
    df = pd.read_csv(folder / name, sep=r"\s+", header=None, dtype=np.float32, engine="c")
    v = df.to_numpy().ravel()
    v = v[~np.isnan(v)]
    return v.reshape(-1, 505, 397)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default="20261125")
    ap.add_argument("--data-root", default="E:/OceanMiningData")
    ap.add_argument("--points", default="E:/OceanMiningData/_meta/points_wp.json")
    ap.add_argument("--regions", default="E:/OceanMiningData/_meta/region_map.json")
    ap.add_argument("--out", default="E:/OceanMiningData/sql/point_forecasts_20261125.sql")
    args = ap.parse_args()

    folder = Path(args.data_root) / args.date
    points = json.load(open(args.points, encoding="utf-8"))
    region_map = {x["area_id"]: x["region_id"] for x in json.load(open(args.regions, encoding="utf-8"))}

    # ---------- 探测可用要素（风/浪/流各自独立，缺哪个就写 NULL） ----------
    wrf_files = sorted(folder.glob("wrfout_d01_*"))
    roms_path = folder / "roms_his.nc"
    swan_path = {k: folder / f"wave.{k}" for k in ("hs", "pp", "dp")}
    has_wind = bool(wrf_files)
    has_current = roms_path.exists()
    has_wave = {k: p.exists() for k, p in swan_path.items()}

    if not (has_wind or has_current or any(has_wave.values())):
        raise SystemExit(f"{args.date}: 没有任何可用要素文件（wrfout / roms_his / wave.*）")

    lacking = [name for name, ok in (("风", has_wind), ("流", has_current),
                                     ("浪高", has_wave["hs"]), ("浪周期", has_wave["pp"]),
                                     ("浪向", has_wave["dp"])) if not ok]
    if lacking:
        print(f"[WARN] {args.date} 缺少: {', '.join(lacking)} -> 对应字段写 NULL")

    # ---------- 风 ----------
    times = []
    wlat = wlon = u10 = v10 = None
    if has_wind:
        with open(wrf_files[0], "rb") as fh, h5py.File(fh, "r") as h:
            times = parse_times(h["Times"][:])
            wlat = np.asarray(h["XLAT"][0]); wlon = np.asarray(h["XLONG"][0])
            u10 = np.asarray(h["U10"][:]); v10 = np.asarray(h["V10"][:])

    # ---------- 流 ----------
    rtimes, rlon, rlat = [], None, None
    u_rho = v_rho = None
    if has_current:
        nc = Dataset(str(roms_path))
        try:
            rt = num2date(nc["ocean_time"][:], nc["ocean_time"].units, only_use_cftime_datetimes=False)
            rtimes = [datetime(x.year, x.month, x.day, x.hour, x.minute, tzinfo=timezone.utc) for x in rt]
            rlon = np.asarray(nc["lon_rho"][:]); rlat = np.asarray(nc["lat_rho"][:])
            mask = np.asarray(nc["mask_rho"][:]) > 0.5
            u = np.asarray(nc["u"][:, -1, :, :], dtype=np.float32)
            v = np.asarray(nc["v"][:, -1, :, :], dtype=np.float32)
        finally:
            nc.close()
        u_rho = np.empty((u.shape[0], 505, 397), dtype=np.float32)
        u_rho[:, :, 1:-1] = 0.5 * (u[:, :, :-1] + u[:, :, 1:]); u_rho[:, :, 0] = u[:, :, 0]; u_rho[:, :, -1] = u[:, :, -1]
        v_rho = np.empty((v.shape[0], 505, 397), dtype=np.float32)
        v_rho[:, 1:-1, :] = 0.5 * (v[:, :-1, :] + v[:, 1:, :]); v_rho[:, 0, :] = v[:, 0, :]; v_rho[:, -1, :] = v[:, -1, :]
        u_rho = np.where(mask[None], u_rho, np.nan); v_rho = np.where(mask[None], v_rho, np.nan)
    else:
        # 没有 roms_his 时用 SWAN 网格坐标（与 ROMS rho 网格一致）定位采样点
        coord = np.fromstring((Path(args.data_root) / "_shared" / "swan_coord.grd").read_text("ascii", "ignore"), sep=" ").astype(np.float32)
        rlon = coord[: 505 * 397].reshape(505, 397)
        rlat = coord[505 * 397: 2 * 505 * 397].reshape(505, 397)

    # ---------- 采样点索引 ----------
    px = np.array([float(p["lng"]) for p in points])
    py = np.array([float(p["lat"]) for p in points])
    if has_wind:
        wi = [np.unravel_index(int(np.argmin((wlon - x) ** 2 + (wlat - y) ** 2)), wlon.shape) for x, y in zip(px, py)]
        wiy = np.array([i[0] for i in wi]); wix = np.array([i[1] for i in wi])
    ci = [np.unravel_index(int(np.argmin((rlon - x) ** 2 + (rlat - y) ** 2)), rlon.shape) for x, y in zip(px, py)]
    ciy = np.array([i[0] for i in ci]); cix = np.array([i[1] for i in ci])

    # ---------- 时间轴：取各要素里最长的那个 ----------
    hs_all = load_swan(folder, "wave.hs") if has_wave["hs"] else None
    n_t = max(len(times), hs_all.shape[0] if hs_all is not None else 0, 1)
    if len(times) < n_t:
        # 起点优先取 WRF 时间；没有 WRF 时以目录日期(00Z)为准。
        # 不能用 roms 的 ocean_time——热启动续算时它可能停留在很早的基准日（1119 就错成了 2026-09-01）。
        dir_t0 = datetime.strptime(args.date, "%Y%m%d").replace(tzinfo=timezone.utc)
        if times:
            t0 = times[0]
        else:
            t0 = dir_t0
            if rtimes and abs((rtimes[0] - dir_t0).total_seconds()) > 86400:
                print(f"[WARN] roms ocean_time 起点 {rtimes[0]:%Y-%m-%d %H:%M} 与目录日期 {args.date} 相差超过 1 天，以目录日期为准")
        times = [t0 + timedelta(hours=i) for i in range(n_t)]
    hours = list(range(0, min(n_t, 121), STEP))

    # ---------- 风 ----------
    if has_wind:
        wu = u10[:, wiy, wix][hours]; wv = v10[:, wiy, wix][hours]
        wind_speed = np.hypot(wu, wv)
        wind_dir = (np.degrees(np.arctan2(-wu, -wv)) + 360) % 360
    else:
        wind_speed = np.full((len(hours), len(points)), np.nan)
        wind_dir = np.full((len(hours), len(points)), np.nan)

    # ---------- 浪（每个要素独立） ----------
    def swan_series(key, preloaded=None):
        if preloaded is None:
            if not has_wave.get(key):
                return np.full((len(hours), len(points)), np.nan, dtype=np.float32)
            preloaded = load_swan(folder, f"wave.{key}")
        if preloaded.shape[0] < max(hours) + 1:
            return np.full((len(hours), len(points)), np.nan, dtype=np.float32)
        return preloaded[:, ciy, cix][hours]

    hs_s = swan_series("hs", hs_all)
    pp_s = swan_series("pp")
    dp_s = swan_series("dp")

    # ---------- 流（6h -> 3h 线性插值） ----------
    if has_current and len(rtimes) > 1:
        rh = np.array([(t - rtimes[0]).total_seconds() / 3600 for t in rtimes])
        hu = np.array(hours, dtype=float)
        uu = u_rho[:, ciy, cix]; vv = v_rho[:, ciy, cix]
        cu = np.vstack([np.interp(hu, rh, uu[:, k]) for k in range(len(points))]).T
        cv = np.vstack([np.interp(hu, rh, vv[:, k]) for k in range(len(points))]).T
        cur_speed = np.hypot(cu, cv)
        cur_dir = (np.degrees(np.arctan2(cu, cv)) + 360) % 360
    else:
        cur_speed = np.full((len(hours), len(points)), np.nan)
        cur_dir = np.full((len(hours), len(points)), np.nan)

    base_date = datetime.strptime(args.date, "%Y%m%d").date()
    run_cycle = "t00"

    # 点级行
    hourly_rows = []
    for k, p in enumerate(points):
        for j, h in enumerate(hours):
            t = times[h]
            local = t.astimezone(CST)
            ws_val = float(wind_speed[j, k])
            wh = float(hs_s[j, k]); wp = float(pp_s[j, k]); wd = float(dp_s[j, k])
            hourly_rows.append({
                "point_id": p["id"], "area_id": p["area_id"],
                "forecast_date": t.astimezone(timezone.utc).date().isoformat(),
                "forecast_time": local.strftime("%Y-%m-%d %H:%M:%S+08"),
                "forecast_hour": h,
                "wind_speed": float(wind_speed[j, k]), "wind_dir": float(wind_dir[j, k]),
                "wave_height": wh if wh >= 0 else None,
                "wave_period": wp if wp > 0 else None,
                "wave_dir": wd if wd > -900 else None,
                "current_speed": float(cur_speed[j, k]), "current_dir": float(cur_dir[j, k]),
                "gust": ws_val * GUST_FACTOR if math.isfinite(ws_val) else None,
                "gust_source": "estimated" if math.isfinite(ws_val) else None,
            })

    # 点级日聚合
    daily_rows = []
    by_point = {}
    for r in hourly_rows:
        by_point.setdefault(r["point_id"], {}).setdefault(r["forecast_date"], []).append(r)
    for pid, days in by_point.items():
        area_id = next(r["area_id"] for r in hourly_rows if r["point_id"] == pid)
        for d, items in days.items():
            wmax = s_max([x["wind_speed"] for x in items])
            cmax = s_max([x["current_speed"] for x in items])
            daily_rows.append({
                "point_id": pid, "area_id": area_id, "forecast_date": d,
                "wind_speed_avg": s_mean([x["wind_speed"] for x in items]),
                "wind_speed_max": wmax,
                "gust_max": wmax * GUST_FACTOR if wmax is not None else None,
                "gust_source": "estimated" if wmax is not None else None,
                "wind_dir_mean": circ_mean([x["wind_dir"] for x in items]),
                "wave_height_avg": sum(x["wave_height"] for x in items if x["wave_height"] is not None) / max(1, sum(1 for x in items if x["wave_height"] is not None)),
                "wave_height_max": max([x["wave_height"] for x in items if x["wave_height"] is not None], default=None),
                "wave_period_avg": sum(x["wave_period"] for x in items if x["wave_period"] is not None) / max(1, sum(1 for x in items if x["wave_period"] is not None)),
                "wave_dir_mean": circ_mean([x["wave_dir"] for x in items]),
                "current_speed_avg": s_mean([x["current_speed"] for x in items]),
                "current_speed_max": cmax,
                "current_dir_mean": circ_mean([x["current_dir"] for x in items]),
                "hour_count": len(items),
            })

    # 区域聚合
    area_hourly = {}
    for r in hourly_rows:
        key = (r["area_id"], r["forecast_hour"])
        area_hourly.setdefault(key, []).append(r)
    region_hourly = []
    for (area_id, h), items in sorted(area_hourly.items()):
        t = datetime.strptime(items[0]["forecast_time"], "%Y-%m-%d %H:%M:%S+08").replace(tzinfo=CST)
        region_hourly.append({
            "region_id": region_map[area_id], "area_id": area_id,
            "forecast_date": items[0]["forecast_date"], "forecast_time": items[0]["forecast_time"],
            "forecast_hour": h,
            "wind_speed_avg": s_mean([x["wind_speed"] for x in items]),
            "wind_speed_max": s_max([x["wind_speed"] for x in items]),
            "gust_max": (s_max([x["wind_speed"] for x in items]) * GUST_FACTOR
                         if s_max([x["wind_speed"] for x in items]) is not None else None),
            "wind_dir_mean": circ_mean([x["wind_dir"] for x in items]),
            "wave_height_avg": sum(x["wave_height"] for x in items if x["wave_height"] is not None) / max(1, sum(1 for x in items if x["wave_height"] is not None)),
            "wave_height_max": max([x["wave_height"] for x in items if x["wave_height"] is not None], default=None),
            "wave_period_avg": sum(x["wave_period"] for x in items if x["wave_period"] is not None) / max(1, sum(1 for x in items if x["wave_period"] is not None)),
            "wave_dir_mean": circ_mean([x["wave_dir"] for x in items]),
            "current_speed_avg": s_mean([x["current_speed"] for x in items]),
            "current_speed_max": s_max([x["current_speed"] for x in items]),
            "current_dir_mean": circ_mean([x["current_dir"] for x in items]),
        })

    region_daily = []
    for area_id, rid in region_map.items():
        rows = [r for r in region_hourly if r["area_id"] == area_id]
        if not rows:
            continue
        for d in sorted({r["forecast_date"] for r in rows}):
            items = [r for r in rows if r["forecast_date"] == d]
            region_daily.append({
                "region_id": rid, "forecast_date": d,
                "wind_speed_avg": s_mean([x["wind_speed_avg"] for x in items]),
                "wind_speed_max": s_max([x["wind_speed_max"] for x in items]),
                "gust_max": (s_max([x["wind_speed_max"] for x in items]) * GUST_FACTOR
                             if s_max([x["wind_speed_max"] for x in items]) is not None else None),
                "wind_dir_mean": circ_mean([x["wind_dir_mean"] for x in items]),
                "wave_height_avg": sum(x["wave_height_avg"] for x in items if x["wave_height_avg"] is not None) / max(1, sum(1 for x in items if x["wave_height_avg"] is not None)),
                "wave_height_max": max([x["wave_height_max"] for x in items if x["wave_height_max"] is not None], default=None),
                "wave_period_avg": sum(x["wave_period_avg"] for x in items if x["wave_period_avg"] is not None) / max(1, sum(1 for x in items if x["wave_period_avg"] is not None)),
                "wave_dir_mean": circ_mean([x["wave_dir_mean"] for x in items]),
                "current_speed_avg": s_mean([x["current_speed_avg"] for x in items]),
                "current_speed_max": s_max([x["current_speed_max"] for x in items]),
                "current_dir_mean": circ_mean([x["current_dir_mean"] for x in items]),
                "hour_count": len(items),
            })

    # SQL
    bd = base_date.isoformat()
    pids = [p["id"] for p in points]
    rids = sorted({r["region_id"] for r in region_hourly})
    L = ["-- COAWST 点级预报（本地实验）", f"-- base_date={bd} run_cycle={run_cycle}", "BEGIN;"]

    def chunk(rows, n=200):
        for i in range(0, len(rows), n):
            yield rows[i:i + n]

    for part in chunk(hourly_rows):
        vals = [f"({r['point_id']}, '{r['area_id']}', DATE '{bd}', '{run_cycle}', DATE '{r['forecast_date']}', "
                f"TIMESTAMPTZ '{r['forecast_time']}', {r['forecast_hour']}, 'coawst', "
                f"{num(r['wind_speed'])}, {num(r['wind_dir'])}, {num(r['gust'])}, {q(r['gust_source'])}, "
                f"{num(r['wave_height'])}, {num(r['wave_period'])}, {num(r['wave_dir'])}, "
                f"{num(r['current_speed'])}, {num(r['current_dir'])}, TRUE)" for r in part]
        L.append("INSERT INTO point_forecasts_hourly (point_id, area_id, base_date, run_cycle, forecast_date, forecast_time, forecast_hour, data_source, wind_speed, wind_dir, gust, gust_source, wave_height, wave_period, wave_dir, current_speed, current_dir, is_latest) VALUES\n"
                 + ",\n".join(vals) +
                 "\nON CONFLICT (point_id, base_date, run_cycle, forecast_time) DO UPDATE SET area_id=EXCLUDED.area_id, forecast_date=EXCLUDED.forecast_date, forecast_hour=EXCLUDED.forecast_hour, data_source=EXCLUDED.data_source, wind_speed=EXCLUDED.wind_speed, wind_dir=EXCLUDED.wind_dir, gust=EXCLUDED.gust, gust_source=EXCLUDED.gust_source, wave_height=EXCLUDED.wave_height, wave_period=EXCLUDED.wave_period, wave_dir=EXCLUDED.wave_dir, current_speed=EXCLUDED.current_speed, current_dir=EXCLUDED.current_dir, is_latest=TRUE;")

    for part in chunk(daily_rows):
        vals = [f"({r['point_id']}, '{r['area_id']}', DATE '{bd}', '{run_cycle}', DATE '{r['forecast_date']}', 'coawst', "
                f"{num(r['wind_speed_avg'])}, {num(r['wind_speed_max'])}, {num(r['wind_dir_mean'])}, {num(r['gust_max'])}, {q(r['gust_source'])}, "
                f"{num(r['wave_height_avg'])}, {num(r['wave_height_max'])}, {num(r['wave_period_avg'])}, {num(r['wave_dir_mean'])}, "
                f"{num(r['current_speed_avg'])}, {num(r['current_speed_max'])}, {num(r['current_dir_mean'])}, {r['hour_count']}, TRUE)" for r in part]
        L.append("INSERT INTO point_forecasts_daily (point_id, area_id, base_date, run_cycle, forecast_date, data_source, wind_speed_avg, wind_speed_max, wind_dir_mean, gust_max, gust_source, wave_height_avg, wave_height_max, wave_period_avg, wave_dir_mean, current_speed_avg, current_speed_max, current_dir_mean, hour_count, is_latest) VALUES\n"
                 + ",\n".join(vals) +
                 "\nON CONFLICT (point_id, base_date, run_cycle, forecast_date) DO UPDATE SET area_id=EXCLUDED.area_id, data_source=EXCLUDED.data_source, wind_speed_avg=EXCLUDED.wind_speed_avg, wind_speed_max=EXCLUDED.wind_speed_max, wind_dir_mean=EXCLUDED.wind_dir_mean, gust_max=EXCLUDED.gust_max, gust_source=EXCLUDED.gust_source, wave_height_avg=EXCLUDED.wave_height_avg, wave_height_max=EXCLUDED.wave_height_max, wave_period_avg=EXCLUDED.wave_period_avg, wave_dir_mean=EXCLUDED.wave_dir_mean, current_speed_avg=EXCLUDED.current_speed_avg, current_speed_max=EXCLUDED.current_speed_max, current_dir_mean=EXCLUDED.current_dir_mean, hour_count=EXCLUDED.hour_count, is_latest=TRUE;")

    for part in chunk(region_hourly, 100):
        vals = [f"({r['region_id']}, DATE '{bd}', '{run_cycle}', DATE '{r['forecast_date']}', TIMESTAMPTZ '{r['forecast_time']}', {r['forecast_hour']}, "
                f"{num(r['wind_speed_avg'])}, {num(r['wind_speed_max'])}, {num(r['wind_dir_mean'])}, {num(r['gust_max'])}, "
                f"{num(r['wave_height_avg'])}, {num(r['wave_height_max'])}, {num(r['wave_period_avg'])}, {num(r['wave_dir_mean'])}, "
                f"{num(r['current_speed_avg'])}, {num(r['current_speed_max'])}, {num(r['current_dir_mean'])}, '[]'::jsonb, TRUE)" for r in part]
        L.append("INSERT INTO region_forecasts_hourly (region_id, base_date, run_cycle, forecast_date, forecast_time, forecast_hour, wind_speed_avg, wind_speed_max, wind_dir_mean, gust_max, wave_height_avg, wave_height_max, wave_period_avg, wave_dir_mean, current_speed_avg, current_speed_max, current_dir_mean, source_file_ids, is_latest) VALUES\n"
                 + ",\n".join(vals) +
                 "\nON CONFLICT (region_id, base_date, run_cycle, forecast_time) DO UPDATE SET forecast_date=EXCLUDED.forecast_date, forecast_hour=EXCLUDED.forecast_hour, wind_speed_avg=EXCLUDED.wind_speed_avg, wind_speed_max=EXCLUDED.wind_speed_max, wind_dir_mean=EXCLUDED.wind_dir_mean, wave_height_avg=EXCLUDED.wave_height_avg, wave_height_max=EXCLUDED.wave_height_max, wave_period_avg=EXCLUDED.wave_period_avg, wave_dir_mean=EXCLUDED.wave_dir_mean, current_speed_avg=EXCLUDED.current_speed_avg, current_speed_max=EXCLUDED.current_speed_max, current_dir_mean=EXCLUDED.current_dir_mean, is_latest=TRUE;")

    for part in chunk(region_daily, 100):
        vals = [f"({r['region_id']}, DATE '{bd}', '{run_cycle}', DATE '{r['forecast_date']}', "
                f"{num(r['wind_speed_avg'])}, {num(r['wind_speed_max'])}, {num(r['gust_max'])}, {num(r['wind_dir_mean'])}, "
                f"{num(r['wave_height_avg'])}, {num(r['wave_height_max'])}, {num(r['wave_period_avg'])}, {num(r['wave_dir_mean'])}, "
                f"{num(r['current_speed_avg'])}, {num(r['current_speed_max'])}, {num(r['current_dir_mean'])}, {r['hour_count']}, '[]'::jsonb, TRUE)" for r in part]
        L.append("INSERT INTO region_forecasts_daily (region_id, base_date, run_cycle, forecast_date, wind_speed_avg, wind_speed_max, gust_max, wind_dir_mean, wave_height_avg, wave_height_max, wave_period_avg, wave_dir_mean, current_speed_avg, current_speed_max, current_dir_mean, hour_count, source_file_ids, is_latest) VALUES\n"
                 + ",\n".join(vals) +
                 "\nON CONFLICT (region_id, base_date, run_cycle, forecast_date) DO UPDATE SET wind_speed_avg=EXCLUDED.wind_speed_avg, wind_speed_max=EXCLUDED.wind_speed_max, wind_dir_mean=EXCLUDED.wind_dir_mean, wave_height_avg=EXCLUDED.wave_height_avg, wave_height_max=EXCLUDED.wave_height_max, wave_period_avg=EXCLUDED.wave_period_avg, wave_dir_mean=EXCLUDED.wave_dir_mean, current_speed_avg=EXCLUDED.current_speed_avg, current_speed_max=EXCLUDED.current_speed_max, current_dir_mean=EXCLUDED.current_dir_mean, hour_count=EXCLUDED.hour_count, is_latest=TRUE;")

    # 入库后按点/区域重算唯一最新批次，避免先入新批次再入旧批次时出现多个 is_latest
    L.append("UPDATE point_forecasts_hourly f SET is_latest = (f.base_date = m.mb) FROM (SELECT point_id, max(base_date) mb FROM point_forecasts_hourly WHERE point_id IN (%s) GROUP BY point_id) m WHERE f.point_id = m.point_id;" % ",".join(map(str, pids)))
    L.append("UPDATE point_forecasts_daily f SET is_latest = (f.base_date = m.mb) FROM (SELECT point_id, max(base_date) mb FROM point_forecasts_daily WHERE point_id IN (%s) GROUP BY point_id) m WHERE f.point_id = m.point_id;" % ",".join(map(str, pids)))
    L.append("UPDATE region_forecasts_hourly f SET is_latest = (f.base_date = m.mb) FROM (SELECT region_id, max(base_date) mb FROM region_forecasts_hourly WHERE region_id IN (%s) GROUP BY region_id) m WHERE f.region_id = m.region_id;" % ",".join(map(str, rids)))
    L.append("UPDATE region_forecasts_daily f SET is_latest = (f.base_date = m.mb) FROM (SELECT region_id, max(base_date) mb FROM region_forecasts_daily WHERE region_id IN (%s) GROUP BY region_id) m WHERE f.region_id = m.region_id;" % ",".join(map(str, rids)))

    L.append("COMMIT;")
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text("\n".join(L) + "\n", encoding="utf-8")
    print(f"points={len(points)} hours={len(hours)} point_rows={len(hourly_rows)} daily={len(daily_rows)} "
          f"region_rows={len(region_hourly)}/{len(region_daily)} -> {args.out}")


if __name__ == "__main__":
    main()
