# 槐音工坊·手摇风琴卷纸备料

按曲谱规格预测打孔卷的备料上限，并安排现卷续用或换卷。

## 业务背景

槐音机械乐器修造工坊，8 人，负责旅游演出用手摇风琴的纸卷重制。

打孔员收到曲谱后按过去的同类曲目手算延米数，纸卷开工后才核对余料与宽幅。

- 相同时长的曲目填补接带和重打成本不同。
- 混用平均用量和备料上限，曲目在班次中途断料。
- 看台账只有余长，容易把其他宽幅的卷纸分配给当前打孔机。

- 上游输入为出谱台导出曲谱长度、纸速、拼接数与孔道数，纸料台登记卷芯号、宽幅与余长。
- 下游交付为备料组按同宽余卷的分配顺序发料，需额外取料的曲目从登记库存中找新卷。

## 算法与数据口径

**带 L1 正则的线性分位数回归**

以曲长与纸速的乘积、接带数和孔道数为特征，仅在历史训练曲目上做标准化并拟合线性分位数。独立留出比较 Pinball Loss 与覆盖率。用预测分位数、理论走纸下限与 0.1 米向上取整计算预算，超出训练特征单列人工复核。待排曲目按输入次序扣减同一卷芯的可用长度并核对宽幅。

种子文件名为 `槐音_风琴曲谱备料_2026-11-25.csv`。CSV 按下表顺序提供字段，最多 5,000 行。样本编号在同一数据版本内唯一。服务用规范化行内容的 SHA-256 对导入去重并保留实际计算所用的输入版本。

| 列 | 用途 | 类型 | 范围或选项 |
|---|---|---|---|
| `sample_id` | 曲谱工单 | text | 见业务口径 |
| `split` | 工单分组 | text | `训练`、`留出`、`待排` |
| `score` | 曲目名 | text | 见业务口径 |
| `duration_s` | 走纸时长 秒 | number | 30 至 1200 |
| `speed_mm_s` | 纸速 毫米/秒 | number | 10 至 120 |
| `splice_count` | 接带数量 | number | 0 至 50 |
| `track_count` | 孔道数 | number | 10 至 80 |
| `score_width` | 目标宽幅 毫米 | number | 60 至 340 |
| `roll_id` | 卷芯编号 | text | 可空 |
| `roll_width` | 实测纸卷宽幅 毫米 | number | 60 至 340 |
| `remaining_m` | 卷芯开工余量 米 | number | 0 至 1800 |
| `actual_m` | 工单实耗 米 | number | 0.1 至 500 |

计算参数为 **条件分位数**，取值 0.5 至 0.99，默认 0.9。在 `POST /api/runs` 的 JSON 中使用 `parameter` 字段传入。

## 一次当班交接

1. 08:10 出谱台交出槐音_风琴曲谱备料_2026-11-25.csv。
2. 08:20 检查 96 个训练工单、24 个独立留出工单和 8 个待排曲目。
3. 08:30 仓管复核同一卷芯沿用同一实测余量。
4. 08:45 以 0.9 条件分位数估算用纸，核对独立留出覆盖率。
5. 09:00 HY-P01 占用 R-01 的部分余长，HY-P02 使用同一卷芯剩余长度重新判定。
6. 09:10 处理 HY-P03 的宽幅不符及 HY-P04 的超历史规格。
7. 09:35 复核员签发领料建议，打孔员再点验纸卷。

## 快速启动

在本项目根目录执行。复制示例环境前先检查是否已有 `.env`。示例中的连接口令供本机演示，部署时为每个项目设置独立的 JWT 密钥和数据库口令。

```sh
test -e .env || cp .env.example .env
docker compose config --quiet
docker compose up -d --build --wait
docker compose exec -T backend python -m scripts.seed_demo
curl -fsS http://127.0.0.1:19454/healthz
```

API 使用 `http://127.0.0.1:19454`，接口定义为 `/openapi.json`。数据库端口为 `127.0.0.1:17954`。Nginx 网关、FastAPI、Python worker、PostgreSQL 16 和 Redis 组成完整服务。数据库、队列缓存和 CSV 文件使用各自的命名卷。

| 演示账号 | 权限 |
|---|---|
| `analyst@demo.local` | 读取，导入 CSV，提交计算 |
| `reviewer@demo.local` | 读取，签发或暂缓交接 |
| `viewer@demo.local` | 只读，下载结果和已签发的交接单 |

演示账号共用密码 `Yangfan-demo-2026`。关闭自动初始化可设 `SEED_DEMO=false`，也可以执行上述 seed 命令手动初始化。已有数据和账号保留原有内容。

## API 流程

| 操作 | 接口 | 要点 |
|---|---|---|
| 获取 JWT | `POST /api/auth/login` | JSON 包含 `email` 和 `password`。后续请求传 `Authorization: Bearer <token>` |
| 查看数据 | `GET /api/datasets` | 返回数据版本与校验和。附加 `/{dataset_id}/csv` 下载有效 CSV 样板 |
| 导入数据 | `POST /api/datasets` | JSON 包含 `name` 与完整 CSV 字符串 `csv` |
| 创建计算 | `POST /api/runs` | JSON 包含 `dataset_id`、`label`、`parameter`，返回计算 ID |
| 取结果 | `GET /api/runs/{run_id}` | 等待 `succeeded` 或 `failed`，完成后附加 `/csv` 下载结果 |
| 查业务交接建议 | `GET /api/domain/roll-allocation/{run_id}` | 返回项目专用的工位、样本或处置摘要 |
| 签审 | `POST /api/runs/{run_id}/review` | JSON 包含 `decision`、`samples`、`note` |
| 下载交接单 | `GET /api/runs/{run_id}/handoff.csv` | 签发后可下载，包含选中样本与交接记录 |
| 查审计 | `GET /api/audit` | 最近 100 条业务变更 |

可用 Python 标准库解析登录返回的 JWT：

```sh
API=http://127.0.0.1:19454
TOKEN=$(curl -fsS "$API/api/auth/login" -H 'Content-Type: application/json' \
  -d '{"email":"analyst@demo.local","password":"Yangfan-demo-2026"}' \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)["token"])')
curl -fsS "$API/api/datasets" -H "Authorization: Bearer $TOKEN"
```

## 开发与运行

- `backend/src/business` 实现本项目的输入、算法和业务交接，主要模块为 `algorithm.py`, `allocation.py`, `demo.py`, `estimate.py`, `jobs.py`, `profile.py`, `routes.py`。
- `backend/src/routes`、`controllers`、`services` 处理 HTTP、数据版本、异步执行、签审、导出和审计。
- `backend/src/models`、`schemas` 定义持久化和接口数据。角色 `analyst/reviewer/viewer`、任务状态 `queued/running/succeeded/failed`、决定 `approve/hold` 定义在 `backend/src/constants/workflow.py`，被路由、worker、请求模型和数据模型使用。
- `backend/migrations/bootstrap.py` 初始化数据库表。修改代码后可执行 `docker compose up -d --build --wait` 重新装载。
- 本地开发可以先用 Compose 单独启动 `db` 和 `redis`，再在 `backend` 中按 `requirements.txt` 安装 Python 3.11 依赖。通过 `DATABASE_URL`、`REDIS_URL`、`JWT_SECRET`、`JWT_ISSUER` 和可写的 `ARTIFACTS_DIR` 配置进程，运行 `uvicorn src.main:app --port 8000` 与 `python -m src.worker`。开发机的 Redis 可使用本地实例或为容器配置临时回环端口。
- `docker compose down` 停止本项目服务并保留数据卷。需要清空模拟数据时手动执行 `docker compose down -v --remove-orphans`。
- 业务示例均为模拟数据。模型输出供交接与现场复核。项目授权沿用工作区及交付方约定。

[验收记录](../../test-artifacts/yangfan-15-organ-roll/TESTING.md)
