#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""按合同区生成采样点 SQL（点严格落在矿区多边形内）。

规则：
  1. 在矿区 bbox 内铺规则网格；
  2. 只保留中心落在多边形内的格点；
  3. 对没有命中任何格点的独立多边形，补一个 representative_point（保证在区内）；
  4. 面积小于阈值的合同区自动加密网格。

用法：
  python generate_points.py --areas-file E:/OceanMiningData/_meta/areas_cn_all.json \
      --out E:/OceanMiningData/sql/forecast_points.sql
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import numpy as np
from shapely import contains_xy, prepare
from shapely.geometry import shape


def area_km2(geom) -> float:
    # 近似面积：按纬度缩放，误差 <0.5%
    lat = geom.centroid.y
    return geom.area * (111.32 ** 2) * math.cos(math.radians(lat))


def build_points(geom, spacing_km: int):
    prepare(geom)
    parts = list(geom.geoms) if geom.geom_type == "MultiPolygon" else [geom]
    minx, miny, maxx, maxy = geom.bounds
    latc = (miny + maxy) / 2
    dlat = spacing_km / 111.0
    dlon = spacing_km / (111.0 * math.cos(math.radians(latc)))

    xs = np.arange(minx + dlon / 2, maxx, dlon)
    ys = np.arange(miny + dlat / 2, maxy, dlat)
    points = []
    if xs.size and ys.size:
        X, Y = np.meshgrid(xs, ys)
        inside = contains_xy(geom, X, Y)
        points = [(float(x), float(y), "grid") for x, y in zip(X[inside], Y[inside])]
        px = X[inside]
        py = Y[inside]
    else:
        px = py = np.array([])

    for part in parts:
        if px.size == 0 or not contains_xy(part, px, py).any():
            rp = part.representative_point()
            points.append((float(rp.x), float(rp.y), "representative"))
    return points


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--areas-file", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--default-spacing", type=int, default=25)
    ap.add_argument("--small-spacing", type=int, default=10)
    ap.add_argument("--small-threshold-km2", type=float, default=3000.0)
    args = ap.parse_args()

    areas = json.load(open(args.areas_file, encoding="utf-8"))
    area_list = ", ".join(f"'{a['area_id']}'" for a in areas)
    lines = [
        "-- 采样点（严格落在合同区多边形内）",
        "-- 生成规则：网格中心在区内；无格点的独立多边形补 representative_point",
        "BEGIN;",
        "-- 先把本批合同区的旧点置为失效（不删除，避免级联删掉历史预报）",
        f"UPDATE forecast_points SET is_active = FALSE WHERE area_id IN ({area_list});",
    ]
    summary = []
    for a in areas:
        geom = shape(a["geojson"])
        km2 = area_km2(geom)
        spacing = args.small_spacing if km2 < args.small_threshold_km2 else args.default_spacing
        pts = build_points(geom, spacing)
        pts.sort(key=lambda p: (-p[1], p[0]))
        n_grid = sum(1 for p in pts if p[2] == "grid")
        n_rep = len(pts) - n_grid
        summary.append((a["area_id"], round(km2), spacing, n_grid, n_rep, len(pts)))
        values = []
        for i, (x, y, kind) in enumerate(pts, start=1):
            code = f"{a['area_id']}-P{i:03d}"
            values.append(
                f"('{a['area_id']}', '{code}', '{code}', {x:.6f}, {y:.6f}, '{kind}', {spacing}, TRUE, "
                f"ST_SetSRID(ST_MakePoint({x:.6f}, {y:.6f}), 4326))"
            )
        lines.append(
            "INSERT INTO forecast_points (area_id, point_code, point_name, lng, lat, point_type, spacing_km, is_active, geom) VALUES\n"
            + ",\n".join(values)
            + "\nON CONFLICT (area_id, point_code) DO UPDATE SET lng = EXCLUDED.lng, lat = EXCLUDED.lat, "
              "point_type = EXCLUDED.point_type, spacing_km = EXCLUDED.spacing_km, is_active = TRUE, geom = EXCLUDED.geom;"
        )
    lines.append("COMMIT;")
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text("\n".join(lines) + "\n", encoding="utf-8")

    print(f"{'area_id':<12}{'km2':>9}{'spacing':>8}{'grid':>7}{'rep':>5}{'total':>7}")
    for row in summary:
        print(f"{row[0]:<12}{row[1]:>9}{row[2]:>8}{row[3]:>7}{row[4]:>5}{row[5]:>7}")
    print("total points:", sum(r[5] for r in summary))


if __name__ == "__main__":
    main()
