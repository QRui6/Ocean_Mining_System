-- 迁移 V20261202_01：合同区采样点与点级预报（结构）
-- 目标库：远程 ship_monitoring
-- 幂等：全部使用 IF NOT EXISTS / OR REPLACE
-- 依赖：PostGIS、public.update_updated_at_column()（远程已存在）
-- 依赖：PostGIS、update_updated_at_column() 触发器函数（库内已有）

BEGIN;

-- 1. 合同区主表：一个 area_id 一行（多边形的并集）
CREATE TABLE IF NOT EXISTS mining_contracts (
    area_id     varchar(50) PRIMARY KEY,
    area_name   varchar(100) NOT NULL,
    sponsor     varchar(100),
    mineral     varchar(200),
    ocean       varchar(50),
    boundary    geometry(MultiPolygon, 4326),
    area_km2    numeric(12,2),
    is_active   boolean NOT NULL DEFAULT true,
    created_at  timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at  timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP
);
COMMENT ON TABLE mining_contracts IS '合同区（按 area_id 聚合后的唯一区域）';

-- 2. 采样点
CREATE TABLE IF NOT EXISTS forecast_points (
    id          bigserial PRIMARY KEY,
    area_id     varchar(50) NOT NULL REFERENCES mining_contracts(area_id) ON DELETE CASCADE,
    point_code  varchar(64) NOT NULL,
    point_name  varchar(100),
    lng         numeric(10,6) NOT NULL,
    lat         numeric(10,6) NOT NULL,
    point_type  varchar(20) NOT NULL DEFAULT 'grid',   -- grid / representative
    spacing_km  smallint,
    is_active   boolean NOT NULL DEFAULT true,
    geom        geometry(Point, 4326),
    created_at  timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at  timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uk_forecast_points_area_code UNIQUE (area_id, point_code),
    CONSTRAINT chk_forecast_points_lng CHECK (lng >= -180 AND lng <= 180),
    CONSTRAINT chk_forecast_points_lat CHECK (lat >= -90 AND lat <= 90)
);
CREATE INDEX IF NOT EXISTS idx_forecast_points_area ON forecast_points (area_id);
CREATE INDEX IF NOT EXISTS idx_forecast_points_geom ON forecast_points USING gist (geom);
COMMENT ON TABLE forecast_points IS '合同区内的采样点（严格落在多边形内）';

-- 3. 点级逐时预报
CREATE TABLE IF NOT EXISTS point_forecasts_hourly (
    id              bigserial PRIMARY KEY,
    point_id        bigint NOT NULL REFERENCES forecast_points(id) ON DELETE CASCADE,
    area_id         varchar(50) NOT NULL,
    base_date       date NOT NULL,
    run_cycle       varchar(10) NOT NULL DEFAULT 't12',
    forecast_date   date NOT NULL,
    forecast_time   timestamptz NOT NULL,
    forecast_hour   integer NOT NULL,
    data_source     varchar(20) NOT NULL,             -- coawst / hws945 / copernicus
    wind_speed      numeric(8,3),
    wind_dir        numeric(8,3),
    gust            numeric(8,3),
    gust_source     varchar(20),   -- model / estimated / hws945
    wave_height     numeric(8,3),
    wave_period     numeric(8,3),
    wave_dir        numeric(8,3),
    current_speed   numeric(8,3),
    current_dir     numeric(8,3),
    is_latest       boolean NOT NULL DEFAULT true,
    created_at      timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at      timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uk_point_fc_hourly UNIQUE (point_id, base_date, run_cycle, forecast_time)
);
CREATE INDEX IF NOT EXISTS idx_point_fc_hourly_area_time ON point_forecasts_hourly (area_id, forecast_time);
CREATE INDEX IF NOT EXISTS idx_point_fc_hourly_latest ON point_forecasts_hourly (is_latest);
COMMENT ON TABLE point_forecasts_hourly IS '采样点逐时风浪流';

-- 4. 点级逐日预报
CREATE TABLE IF NOT EXISTS point_forecasts_daily (
    id              bigserial PRIMARY KEY,
    point_id        bigint NOT NULL REFERENCES forecast_points(id) ON DELETE CASCADE,
    area_id         varchar(50) NOT NULL,
    base_date       date NOT NULL,
    run_cycle       varchar(10) NOT NULL DEFAULT 't12',
    forecast_date   date NOT NULL,
    data_source     varchar(20) NOT NULL,
    wind_speed_avg  numeric(8,3),
    wind_speed_max  numeric(8,3),
    wind_dir_mean   numeric(8,3),
    gust_max        numeric(8,3),
    gust_source     varchar(20),   -- model / estimated / hws945
    wave_height_avg numeric(8,3),
    wave_height_max numeric(8,3),
    wave_period_avg numeric(8,3),
    wave_dir_mean   numeric(8,3),
    current_speed_avg numeric(8,3),
    current_speed_max numeric(8,3),
    current_dir_mean  numeric(8,3),
    hour_count      integer NOT NULL DEFAULT 0,
    is_latest       boolean NOT NULL DEFAULT true,
    created_at      timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at      timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uk_point_fc_daily UNIQUE (point_id, base_date, run_cycle, forecast_date)
);
CREATE INDEX IF NOT EXISTS idx_point_fc_daily_area_date ON point_forecasts_daily (area_id, forecast_date);
CREATE INDEX IF NOT EXISTS idx_point_fc_daily_latest ON point_forecasts_daily (is_latest);
COMMENT ON TABLE point_forecasts_daily IS '采样点逐日风浪流统计';

-- 5. 复用表加外键列
ALTER TABLE mining_regions ADD COLUMN IF NOT EXISTS contract_id varchar(50);
CREATE UNIQUE INDEX IF NOT EXISTS uk_mining_regions_contract
    ON mining_regions (contract_id) WHERE contract_id IS NOT NULL;
ALTER TABLE mining_regions
    DROP CONSTRAINT IF EXISTS fk_mining_regions_contract;
ALTER TABLE mining_regions
    ADD CONSTRAINT fk_mining_regions_contract FOREIGN KEY (contract_id)
    REFERENCES mining_contracts(area_id) ON DELETE SET NULL;

ALTER TABLE forecast_sites ADD COLUMN IF NOT EXISTS contract_id varchar(50);
CREATE INDEX IF NOT EXISTS idx_forecast_sites_contract ON forecast_sites (contract_id);

-- 6. updated_at 触发器
DROP TRIGGER IF EXISTS trg_mining_contracts_updated ON mining_contracts;
CREATE TRIGGER trg_mining_contracts_updated BEFORE UPDATE ON mining_contracts
    FOR EACH ROW EXECUTE FUNCTION update_updated_at_column();
DROP TRIGGER IF EXISTS trg_forecast_points_updated ON forecast_points;
CREATE TRIGGER trg_forecast_points_updated BEFORE UPDATE ON forecast_points
    FOR EACH ROW EXECUTE FUNCTION update_updated_at_column();
DROP TRIGGER IF EXISTS trg_point_fc_hourly_updated ON point_forecasts_hourly;
CREATE TRIGGER trg_point_fc_hourly_updated BEFORE UPDATE ON point_forecasts_hourly
    FOR EACH ROW EXECUTE FUNCTION update_updated_at_column();
DROP TRIGGER IF EXISTS trg_point_fc_daily_updated ON point_forecasts_daily;
CREATE TRIGGER trg_point_fc_daily_updated BEFORE UPDATE ON point_forecasts_daily
    FOR EACH ROW EXECUTE FUNCTION update_updated_at_column();

COMMIT;
