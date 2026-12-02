package com.oceanmining.monitoring.service;

import com.oceanmining.monitoring.dto.response.SiteForecastDailyDTO;
import com.oceanmining.monitoring.dto.response.SiteForecastHourlyDTO;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;

import java.math.BigDecimal;
import java.time.LocalDate;
import java.time.OffsetDateTime;
import java.time.ZoneId;
import java.time.ZonedDateTime;
import java.util.List;

/**
 * 合同区采样点与点级预报查询。
 * pointId 为空时，按 area_id 对所有采样点做聚合（均值 / 最大值 / 圆周平均）。
 */
@Service
public class PointForecastService {

    public record PointStation(Long id, String areaId, String code, BigDecimal lng, BigDecimal lat) {}

    private static final ZoneId REPORT_ZONE = ZoneId.of("Asia/Shanghai");
    private static final String DIR_AVG =
            "mod(degrees(atan2(avg(sin(radians(%s))), avg(cos(radians(%s))))) + 360, 360)";

    private final JdbcTemplate db;

    public PointForecastService(JdbcTemplate db) {
        this.db = db;
    }

    public List<PointStation> stations() {
        return db.query("""
                SELECT p.id, p.area_id, p.point_code, p.lng, p.lat
                FROM forecast_points p
                WHERE p.is_active
                ORDER BY p.area_id, p.point_code
                """, (rs, i) -> new PointStation(rs.getLong(1), rs.getString(2), rs.getString(3),
                rs.getBigDecimal(4), rs.getBigDecimal(5)));
    }

    public List<SiteForecastHourlyDTO> hourly(String areaId, Long pointId) {
        if (pointId != null) {
            return db.query("""
                    SELECT f.point_id, r.id, r.region_name, p.point_code, p.lng, p.lat,
                           f.base_date, f.run_cycle, f.forecast_date, f.forecast_time, f.forecast_hour,
                           f.wind_speed, f.wind_dir, f.gust, f.wave_height, f.wave_period, f.wave_dir,
                           f.current_speed, f.current_dir
                    FROM point_forecasts_hourly f
                    JOIN forecast_points p ON p.id = f.point_id
                    JOIN mining_regions r ON r.contract_id = f.area_id
                    WHERE f.point_id = ? AND f.is_latest
                    ORDER BY f.forecast_time
                    """, (rs, i) -> {
                SiteForecastHourlyDTO d = new SiteForecastHourlyDTO();
                d.setSiteId(rs.getLong(1));
                d.setRegionId(rs.getLong(2));
                d.setRegionName(rs.getString(3));
                d.setSiteCode(rs.getString(4));
                d.setBaseDate(rs.getObject(7, LocalDate.class));
                d.setRunCycle(rs.getString(8));
                d.setForecastDate(rs.getObject(9, LocalDate.class));
                d.setForecastTime(toZoned(rs.getObject(10, OffsetDateTime.class)));
                d.setForecastHour(rs.getInt(11));
                d.setWindSpeed(rs.getBigDecimal(12));
                d.setWindDir(rs.getBigDecimal(13));
                d.setGust(rs.getBigDecimal(14));
                d.setWaveHeight(rs.getBigDecimal(15));
                d.setWavePeriod(rs.getBigDecimal(16));
                d.setWaveDir(rs.getBigDecimal(17));
                d.setCurrentSpeed(rs.getBigDecimal(18));
                d.setCurrentDir(rs.getBigDecimal(19));
                return d;
            }, pointId);
        }
        return db.query("""
                SELECT r.id, r.region_name, f.base_date, f.run_cycle, f.forecast_date, f.forecast_time, f.forecast_hour,
                       avg(f.wind_speed),
                       ((degrees(atan2(avg(sin(radians(f.wind_dir))), avg(cos(radians(f.wind_dir))))) + 360)::numeric % 360)::float8,
                       max(f.gust),
                       avg(f.wave_height), avg(f.wave_period),
                       avg(f.current_speed),
                       ((degrees(atan2(avg(sin(radians(f.current_dir))), avg(cos(radians(f.current_dir))))) + 360)::numeric % 360)::float8,
                       max(f.wind_speed), max(f.wave_height), max(f.current_speed)
                FROM point_forecasts_hourly f
                JOIN mining_regions r ON r.contract_id = f.area_id
                WHERE f.area_id = ? AND f.is_latest
                GROUP BY r.id, r.region_name, f.base_date, f.run_cycle, f.forecast_date, f.forecast_time, f.forecast_hour
                ORDER BY f.forecast_time
                """, (rs, i) -> {
            SiteForecastHourlyDTO d = new SiteForecastHourlyDTO();
            d.setRegionId(rs.getLong(1));
            d.setRegionName(rs.getString(2));
            d.setBaseDate(rs.getObject(3, LocalDate.class));
            d.setRunCycle(rs.getString(4));
            d.setForecastDate(rs.getObject(5, LocalDate.class));
            d.setForecastTime(toZoned(rs.getObject(6, OffsetDateTime.class)));
            d.setForecastHour(rs.getInt(7));
            d.setWindSpeed(rs.getBigDecimal(8));
            d.setWindDir(rs.getBigDecimal(9));
            d.setGust(rs.getBigDecimal(10));
            d.setWaveHeight(rs.getBigDecimal(11));
            d.setWavePeriod(rs.getBigDecimal(12));
            d.setCurrentSpeed(rs.getBigDecimal(13));
            d.setCurrentDir(rs.getBigDecimal(14));
            return d;
        }, areaId);
    }

    public List<SiteForecastDailyDTO> daily(String areaId, Long pointId) {
        if (pointId != null) {
            return db.query("""
                    SELECT f.point_id, r.id, r.region_name, p.point_code, p.lng, p.lat,
                           f.base_date, f.run_cycle, f.forecast_date,
                           f.wind_speed_avg, f.wind_speed_max, f.gust_max, f.wave_height_avg, f.wave_height_max,
                           f.wave_period_avg, f.wind_dir_mean, f.wave_dir_mean,
                           f.current_speed_avg, f.current_speed_max, f.current_dir_mean, f.hour_count
                    FROM point_forecasts_daily f
                    JOIN forecast_points p ON p.id = f.point_id
                    JOIN mining_regions r ON r.contract_id = f.area_id
                    WHERE f.point_id = ? AND f.is_latest
                    ORDER BY f.forecast_date
                    """, (rs, i) -> {
                SiteForecastDailyDTO d = new SiteForecastDailyDTO();
                d.setSiteId(rs.getLong(1));
                d.setRegionId(rs.getLong(2));
                d.setRegionName(rs.getString(3));
                d.setSiteCode(rs.getString(4));
                d.setBaseDate(rs.getObject(7, LocalDate.class));
                d.setRunCycle(rs.getString(8));
                d.setForecastDate(rs.getObject(9, LocalDate.class));
                d.setWindSpeedAvg(rs.getBigDecimal(10));
                d.setWindSpeedMax(rs.getBigDecimal(11));
                d.setGustMax(rs.getBigDecimal(12));
                d.setWaveHeightAvg(rs.getBigDecimal(13));
                d.setWaveHeightMax(rs.getBigDecimal(14));
                d.setWavePeriodAvg(rs.getBigDecimal(15));
                d.setWindDirMean(rs.getBigDecimal(16));
                d.setWaveDirMean(rs.getBigDecimal(17));
                d.setCurrentSpeedAvg(rs.getBigDecimal(18));
                d.setCurrentSpeedMax(rs.getBigDecimal(19));
                d.setCurrentDirMean(rs.getBigDecimal(20));
                d.setHourCount(rs.getInt(21));
                return d;
            }, pointId);
        }
        return db.query("""
                SELECT r.id, r.region_name, f.base_date, f.run_cycle, f.forecast_date,
                       avg(f.wind_speed_avg), max(f.wind_speed_max), max(f.gust_max),
                       avg(f.wave_height_avg), max(f.wave_height_max), avg(f.wave_period_avg),
                       ((degrees(atan2(avg(sin(radians(f.wind_dir_mean))), avg(cos(radians(f.wind_dir_mean))))) + 360)::numeric % 360)::float8,
                       ((degrees(atan2(avg(sin(radians(f.wave_dir_mean))), avg(cos(radians(f.wave_dir_mean))))) + 360)::numeric % 360)::float8,
                       avg(f.current_speed_avg), max(f.current_speed_max),
                       ((degrees(atan2(avg(sin(radians(f.current_dir_mean))), avg(cos(radians(f.current_dir_mean))))) + 360)::numeric % 360)::float8,
                       max(f.hour_count)
                FROM point_forecasts_daily f
                JOIN mining_regions r ON r.contract_id = f.area_id
                WHERE f.area_id = ? AND f.is_latest
                GROUP BY r.id, r.region_name, f.base_date, f.run_cycle, f.forecast_date
                ORDER BY f.forecast_date
                """, (rs, i) -> {
            SiteForecastDailyDTO d = new SiteForecastDailyDTO();
            d.setRegionId(rs.getLong(1));
            d.setRegionName(rs.getString(2));
            d.setBaseDate(rs.getObject(3, LocalDate.class));
            d.setRunCycle(rs.getString(4));
            d.setForecastDate(rs.getObject(5, LocalDate.class));
            d.setWindSpeedAvg(rs.getBigDecimal(6));
            d.setWindSpeedMax(rs.getBigDecimal(7));
            d.setGustMax(rs.getBigDecimal(8));
            d.setWaveHeightAvg(rs.getBigDecimal(9));
            d.setWaveHeightMax(rs.getBigDecimal(10));
            d.setWavePeriodAvg(rs.getBigDecimal(11));
            d.setWindDirMean(rs.getBigDecimal(12));
            d.setWaveDirMean(rs.getBigDecimal(13));
            d.setCurrentSpeedAvg(rs.getBigDecimal(14));
            d.setCurrentSpeedMax(rs.getBigDecimal(15));
            d.setCurrentDirMean(rs.getBigDecimal(16));
            d.setHourCount(rs.getInt(17));
            return d;
        }, areaId);
    }

    private static ZonedDateTime toZoned(OffsetDateTime value) {
        return value == null ? null : value.atZoneSameInstant(REPORT_ZONE);
    }
}
