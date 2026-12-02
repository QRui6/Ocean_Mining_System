# 数据库脚本目录

```
db/
├── local/                                  # 本地开发库初始化（一次性执行）
│   ├── forecast-points.sql                 # 4 张点级表 + contract_id 列
│   └── forecast-contracts.sql              # 合同区 / 预报区域 / 站点绑定
└── migrations/                             # 生产库迁移（按版本号顺序执行）
    └── 20261202_forecast_points/
        ├── README.md                       # 执行顺序、检查项、回滚、定时任务
        ├── V20261202_01_schema.sql         # 表结构
        ├── V20261202_02_seed.sql           # 合同区/区域/站点/采样点
        ├── V20261202_03_forecasts.sql      # 预报数据（22 MB）
        └── V20261202_99_verify.sql         # 校验
```

## 两者的区别

| | `local/` | `migrations/` |
|---|---|---|
| 用途 | 本机开发库从零搭建 | 远程生产库增量升级 |
| 幂等性 | 是（IF NOT EXISTS） | 是（01 幂等，02/03 有唯一约束兜底） |
| 数据量 | 仅基础数据 | 含 11.4 万行预报数据 |
| 执行时机 | 开发环境初始化一次 | 发版时按 README 顺序执行 |

## 本地初始化

```bash
export PGPASSWORD=<本地密码>
psql -h 127.0.0.1 -U postgres -d ship_monitoring -f db/local/forecast-points.sql
psql -h 127.0.0.1 -U postgres -d ship_monitoring -f db/local/forecast-contracts.sql
```

## 生产迁移

见 `migrations/20261202_forecast_points/README.md`。

## 相关自动化

| 脚本 | 作用 |
|---|---|
| `automation/coawst/generate_points.py` | 按合同区多边形生成采样点 |
| `automation/coawst/build_point_forecasts.py` | COAWST 原始文件 → 点级预报 SQL |
| `automation/coawst/pipeline_daily.sh` | 下载 → 构建 → 入库 → 删原始 |
| `automation/coawst/daily_update.sh` | 每日定时触发（供计划任务/cron 调用） |
