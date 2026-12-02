# 迁移包：合同区采样点 + 点级预报（V20261202）

把本地已跑通的「合同区 → 采样点 → 点级预报」整套模型同步到远程生产库 `ship_monitoring`。

## 一、变更清单

### 新增 4 张表

| 表 | 行数 | 说明 |
|---|---:|---|
| `mining_contracts` | 5 | 合同区主表，`area_id` 主键 |
| `forecast_points` | 542 | 采样点（严格落在合同区内） |
| `point_forecasts_hourly` | 99,261 | 点级逐时风浪流（9 个批次） |
| `point_forecasts_daily` | 14,526 | 点级逐日统计 |

### 修改 2 张已有表

| 表 | 变更 |
|---|---|
| `mining_regions` | 新增列 `contract_id varchar(50)` + 唯一索引 + 外键；**新增 5 行**（id 52–56，`is_active=false`） |
| `forecast_sites` | 新增列 `contract_id varchar(50)` + 索引；**回填 6 行**（锚点站） |

### 已有表的新增数据

| 表 | 新增行数 | 说明 |
|---|---:|---|
| `region_forecasts_hourly` | 738 | region 52 / 54，9 个批次 × 41 时次 |
| `region_forecasts_daily` | 108 | region 52 / 54，9 个批次 × 6 天 |

## 二、执行顺序

```bash
export PGPASSWORD='<生产库密码>'
PSQL="psql -h 121.194.93.61 -p 5432 -U postgres -d ship_monitoring -v ON_ERROR_STOP=1"

# 1. 结构（幂等，可重复执行）
$PSQL -f V20261202_01_schema.sql

# 2. 基础数据（合同区 / 区域 / 站点绑定 / 采样点）
$PSQL -f V20261202_02_seed.sql

# 3. 预报数据（约 21 MB，11.4 万行，约 20 秒）
$PSQL -f V20261202_03_forecasts.sql

# 4. 校验
$PSQL -f V20261202_99_verify.sql
```

**必须按 01 → 02 → 03 顺序**：03 的 `point_id` 依赖 02 建立的采样点，`region_id` 依赖 02 建立的 52–56。

## 三、执行前检查

```sql
-- 1) 确认远程还没有这些表（应为 0 行）
SELECT table_name FROM information_schema.tables
WHERE table_schema='public'
  AND table_name IN ('mining_contracts','forecast_points','point_forecasts_hourly','point_forecasts_daily');

-- 2) 确认 mining_regions 的 id 52-56 未被占用（应为 0 行）
SELECT id FROM mining_regions WHERE id BETWEEN 52 AND 56;

-- 3) 确认 5 个合同区在 mining_areas 中存在（应为 5 行）
SELECT area_id, count(*) FROM mining_areas
WHERE area_id IN ('BPHDCPMN1','COMRACRFC1','COMRAPMN1','CMMPMN1','COMRAPMS1')
GROUP BY 1;

-- 4) 确认 PostGIS 与触发器函数存在（远程已具备）
SELECT extname FROM pg_extension WHERE extname='postgis';
SELECT proname FROM pg_proc WHERE proname='update_updated_at_column';
```

## 四、注意事项

1. **`is_active` 保持 `false`**：5 个新 region 建好后默认不启用，前端列表不会突然多出 5 项。确认数据无误后再执行：
   ```sql
   UPDATE mining_regions SET is_active = true WHERE id BETWEEN 52 AND 56;
   ```
2. **只写 region 52/54 的预报**：其余 3 个合同区（53/55/56）暂无数据，`is_active` 打开后前端会显示"暂无数据"，属于预期。
3. **不覆盖已有区域**：`region_forecasts_*` 只插入 52/54，47–51 的旧数据完全不动。
4. **序列已处理**：`mining_regions_id_seq`、`forecast_points_id_seq` 在 02 末尾 `setval`，后续自增不会撞号。
5. **`is_latest` 唯一性**：只有 `2026-12-01` 批次为 `true`，其余为 `false`，符合"每个点只有一个最新批次"。

## 五、回滚

```sql
BEGIN;
-- 删除新增预报数据（只删 52/54）
DELETE FROM region_forecasts_hourly WHERE region_id IN (52,54);
DELETE FROM region_forecasts_daily  WHERE region_id IN (52,54);

-- 删除新增区域与采样点
DELETE FROM mining_regions WHERE id BETWEEN 52 AND 56;
DROP TABLE IF EXISTS point_forecasts_hourly, point_forecasts_daily, forecast_points, mining_contracts CASCADE;

-- 撤销列变更
ALTER TABLE mining_regions DROP COLUMN IF EXISTS contract_id;
ALTER TABLE forecast_sites  DROP COLUMN IF EXISTS contract_id;
COMMIT;
```

> 回滚会删除 542 个采样点和全部点级预报，不可恢复，执行前请确认。

## 六、每日自动更新

### 脚本

`automation/coawst/daily_update.sh`：检查最近 N 天（默认 2 天），数据库缺哪个批次、远程又有文件，就调用 `pipeline_daily.sh` 补。

```bash
bash daily_update.sh        # 补今天 + 昨天
bash daily_update.sh 3      # 补最近 3 天
```

判断逻辑：

| 情况 | 行为 |
|---|---|
| 数据库已有该 `base_date` | 跳过 |
| 远程没有该日期目录或无 `wrfout` | 跳过，次日重试 |
| 远程有、数据库无 | 下载 → 入库 → 删原始 |

### Windows 计划任务

```powershell
schtasks /create /tn "COAWST每日入库" ^
  /tr "\"C:\Program Files\Git\bin\bash.exe\" \"D:\深海项目\1127\Ocean_Mining_System\Ocean_Mining_Backend\automation\coawst\daily_update.sh\" 2" ^
  /sc daily /st 22:30 /rl highest
```

查看/删除：

```powershell
schtasks /query /tn "COAWST每日入库" /v /fo list
schtasks /delete /tn "COAWST每日入库" /f
```

### Linux cron

```cron
# 每天 22:30 补最近 2 天
30 22 * * * /opt/ocean/automation/coawst/daily_update.sh 2 >> /var/log/coawst_daily.log 2>&1
```

### 时间选择依据

COAWST 当天 case 的 `wrfout` 一般在 **18:00–21:00** 落盘（实测 11-27 的日志 18:07 已可下载）。设 22:30 留出余量；即使当天没跑完，第二天脚本会自动补，不会漏。

## 七、附件

| 文件 | 大小 | 内容 |
|---|---|---|
| `V20261202_01_schema.sql` | 6 KB | 4 表 + 2 列 + 索引 + 触发器 |
| `V20261202_02_seed.sql` | 0.1 MB | 合同区 5 + region 5 + 站点绑定 6 + 采样点 542 |
| `V20261202_03_forecasts.sql` | 21.6 MB | 点级 113,787 + 区域 846 |
| `V20261202_99_verify.sql` | — | 8 项校验 |
