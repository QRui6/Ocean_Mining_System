-- 迁移校验：结构 + 数据完整性
-- 用法：psql -h <host> -U postgres -d ship_monitoring -f V20261202_99_verify.sql

\echo '=== 1. 表结构（应返回 4 行）'
SELECT table_name FROM information_schema.tables
WHERE table_schema = 'public'
  AND table_name IN ('mining_contracts','forecast_points','point_forecasts_hourly','point_forecasts_daily')
ORDER BY 1;

\echo '=== 2. contract_id 列（应返回 2 行）'
SELECT table_name, column_name, data_type
FROM information_schema.columns
WHERE table_schema='public' AND column_name='contract_id'
ORDER BY 1;

\echo '=== 3. 数据量（期望 5 / 542 / 99261 / 14526 / 738 / 108 / 10）'
SELECT 'mining_contracts' AS item, count(*) FROM mining_contracts
UNION ALL SELECT 'forecast_points', count(*) FROM forecast_points
UNION ALL SELECT 'point_forecasts_hourly', count(*) FROM point_forecasts_hourly
UNION ALL SELECT 'point_forecasts_daily', count(*) FROM point_forecasts_daily
UNION ALL SELECT 'region_fc_hourly(52,54)', count(*) FROM region_forecasts_hourly WHERE region_id IN (52,54)
UNION ALL SELECT 'region_fc_daily(52,54)', count(*) FROM region_forecasts_daily WHERE region_id IN (52,54)
UNION ALL SELECT 'mining_regions', count(*) FROM mining_regions;

\echo '=== 4. 合同区与采样点分布（点应严格落在边界内）'
SELECT c.area_id, count(p.*) AS points,
       count(*) FILTER (WHERE ST_Contains(c.boundary, p.geom)) AS inside
FROM mining_contracts c
LEFT JOIN forecast_points p ON p.area_id = c.area_id
GROUP BY c.area_id ORDER BY c.area_id;

\echo '=== 5. 区域映射（52-56 应对应 5 个合同区）'
SELECT id, region_code, contract_id, is_active
FROM mining_regions WHERE contract_id IS NOT NULL ORDER BY id;

\echo '=== 6. 批次与最新标记（只有最新批次 is_latest=true）'
SELECT base_date, count(*) AS rows,
       count(*) FILTER (WHERE is_latest) AS latest_rows,
       count(wind_speed) AS wind, count(wave_height) AS wave, count(current_speed) AS cur
FROM point_forecasts_hourly
GROUP BY base_date ORDER BY base_date;

\echo '=== 7. 数值抽样（2026-12-01 首个点首时次）'
SELECT p.point_code, f.forecast_time, f.wind_speed, f.gust, f.wave_height, f.current_speed
FROM point_forecasts_hourly f
JOIN forecast_points p ON p.id = f.point_id
WHERE f.base_date = DATE '2026-12-01' AND f.is_latest
ORDER BY p.point_code, f.forecast_time
LIMIT 3;

\echo '=== 8. 孤立引用检查（应为 0）'
SELECT
  (SELECT count(*) FROM point_forecasts_hourly f LEFT JOIN forecast_points p ON p.id=f.point_id WHERE p.id IS NULL) AS orphan_hourly,
  (SELECT count(*) FROM point_forecasts_daily f LEFT JOIN forecast_points p ON p.id=f.point_id WHERE p.id IS NULL) AS orphan_daily,
  (SELECT count(*) FROM forecast_points p LEFT JOIN mining_contracts c ON c.area_id=p.area_id WHERE c.area_id IS NULL) AS orphan_points;
