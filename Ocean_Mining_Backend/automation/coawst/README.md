# COAWST 点级预报流水线

把远程超算上的 COAWST 原始输出（WRF / ROMS / SWAN）转成采样点风浪流，写入数据库。

## 脚本

| 文件 | 作用 |
|---|---|
| `generate_points.py` | 按合同区多边形生成采样点（25 km 网格 + 代表点兜底），输出 `forecast_points` 的 SQL |
| `build_point_forecasts.py` | 读取一天的原始文件，对 269 个采样点取值，生成点级/区域级预报 SQL |
| `pipeline_daily.sh` | 串联：下载 → 构建 → 入库 → 删除原始大文件 |
| `daily_update.sh` | 每日定时入口：检查最近 N 天，缺哪补哪（供计划任务 / cron 调用） |

## 配置

复制 `.env.example` 为 `.env` 并填写（`.env` 已在 `.gitignore` 中，不会进仓库）：

```bash
cp .env.example .env
vi .env
```

| 变量 | 说明 |
|---|---|
| `COAWST_SSH_KEY` | SSH 私钥路径 |
| `COAWST_SSH_HOST` / `COAWST_SSH_PORT` | 登录节点与端口 |
| `COAWST_REMOTE_ROOT` | 远程 COAWST 根目录（下含 `2026MMDD/` 日期目录） |
| `COAWST_DATA_ROOT` | 本地下载根目录 |
| `COAWST_PYTHON` | Python 解释器路径 |
| `COAWST_DB_*` | 数据库连接 |

## 依赖

`numpy` `pandas` `h5py` `netCDF4` `shapely`（生成点位时需要）。

本机可放在脚本同目录的 `.pydeps/`（已忽略），通过 `PYTHONPATH` 加载：

```bash
pip install --target .pydeps numpy pandas h5py netCDF4
```

## 使用

```bash
# 指定日期（可多个）
bash pipeline_daily.sh 20261201 20261202

# 每日自动：补今天和昨天
bash daily_update.sh 2
```

## 要素缺失的处理

原始运行可能是残缺的（某次 WRF 没出结果、SWAN 提前中断），脚本按**要素独立**装配：

| 缺失 | 行为 |
|---|---|
| 无 `wrfout` | 风速/风向/阵风写 NULL，浪流正常 |
| 无 `roms_his.nc` | 流速/流向写 NULL，用 `_shared/swan_coord.grd` 定位采样点 |
| 缺 `wave.pp` | 波周期写 NULL，浪高/波向正常 |
| 时间帧数不足 | 时间轴取 WRF / SWAN / ROMS 中最长者，按实际帧数出时次 |

不会因为缺一个要素就整批跳过，也不会用插值编造缺失值。

## 已知限制

- `gust` 为经验估算（`平均风速 × 1.3`），`gust_source='estimated'` 标记；接入真实阵风后应覆盖该字段。
- 时间轴以目录日期（00Z）为准，不使用 `roms_his.nc` 的 `ocean_time`（热启动时它可能停留在很早的基准日）。
- 续传按 1 MB 对齐；`.part` 不是整数倍时先 `truncate` 再续写，避免字节重复导致 HDF5 损坏。
