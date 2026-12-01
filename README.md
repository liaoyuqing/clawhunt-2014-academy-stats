# 会员空间平台 · 学院运营数据聚合接口

本仓库实现订单 #2014【S6-ACAD-036】的两个管理端统计接口，输出报名、出勤、完课、
满意度、评价、非会员线索与「课程带来的连接」七项运营指标。

- 编号：S6-ACAD-036
- 接口：
  - `GET /api/admin/academy/stats/courses` —— 按课程返回指标列表
  - `GET /api/admin/academy/stats/overview` —— 合计指标 + 最近 12 个月按月趋势
- 所属阶段：Stage vi 陪跑与二期第一批 · 模块：学院 v1
- 技术栈：Python 3.11+ / FastAPI / SQLAlchemy 2 / Alembic / PostgreSQL 16 / Redis

## 一、指标口径表

七项指标的口径集中定义在 `app/domain/metrics.py` 的 `METRIC_DEFINITIONS`，
README 本表、接口实现与测试三处都引用同一份定义，测试会逐字比对，防止文档与
实现漂移（见 `tests/test_readme_metric_table.py`）。

| 指标 | 公式 | 数据来源 | 过滤条件 |
| --- | --- | --- | --- |
| 报名数（有效报名） | COUNT(报名记录) WHERE state IN ('pending','approved') AND 未软删除 | academy_enrollment JOIN academy_session | 不含已取消（cancelled）与审核未通过（rejected）；按课期开课日/会所/类别过滤课期后再汇总 |
| 出勤率 | 签到数 ÷ 有效报名数 | academy_attendance ÷ academy_enrollment | 分母为有效报名数；分母为 0 时返回 null（不可计算），不记 0 |
| 完课率 | 线下课：签到数 ÷ 有效报名数（等于出勤率）；训练营：开营签到数 ÷ 录取数 | academy_attendance / academy_session(session_role='opening') ÷ academy_enrollment | 线下课签到即完成；训练营取开营期去重签到人数与该课程全部课期有效报名数之和 |
| 满意度 | AVG(rating) WHERE visible = true | academy_review | 仅统计 visible 评价的总体均分（1~5 分）；无 visible 评价时返回 null |
| 评价率 | 评价数 ÷ 签到数 | academy_review ÷ academy_attendance | 评价数与满意度同口径（visible 评价条数）；签到数为 0 时返回 null |
| 非会员报名数与由此产生的线索数 | 非会员报名数 = COUNT(有效报名) WHERE 学员所属企业 is_member = false；线索数 = COUNT(线索) WHERE 线索来源为有效非会员报名 | academy_enrollment JOIN academy_contact JOIN academy_company；academy_lead JOIN academy_enrollment JOIN academy_company | 非会员报名数按报名人次计，会员身份取学员所属企业的会员标记；一条有效非会员报名最多产生 1 条线索，已取消/审核未通过的报名不产生线索 |
| 课程带来的连接 | COUNT(对接或商机) WHERE 课期结束后 30 天内 且 两端企业均为同课期学员企业 | 商机模块统计接口（S3-MATCH），本单用 mock 实现 | 窗口 = [课期 end_at, end_at + 30 天]；对接(match)与商机(deal)都计入 |

### 口径补充说明

1. **有效报名**：报名状态取 `pending`（待审核视为已占用名额）与 `approved`；
   `cancelled`（已取消）与 `rejected`（审核未通过）一律排除。
2. **签到数**：只统计「有效报名对应的签到」，即已取消 / 审核未通过 / 软删除的报名
   产生的签到记录不计入，避免出勤率超过 100%。
3. **训练营完课率**：分母「录取数」= 该课程全部课期的有效报名数之和；分子「开营
   签到数」= `session_role='opening'` 课期的去重签到人数。
4. **满意度与评价率同口径**：都只使用 `visible=true` 的评价，不混用两种口径。
5. **评价归属**：一条评价归属到「评价人签到过的最晚课期」；若评价人从未签到，
   归属该课程最晚的课期。按月趋势即按课期开课月归属。
6. **比率精度**：所有比率统一保留 4 位小数，四舍五入（ROUND_HALF_UP），
   接口返回值可与手算结果逐位比较。
7. **课程带来的连接**：连接事件必须同时满足两个条件才计入 ——
   (a) 发生在课期结束后的 30 天窗口内；(b) 对接双方企业都是该课期的学员企业。

## 二、接口说明

### 2.1 GET /api/admin/academy/stats/courses

按课程返回指标列表。

查询参数：

| 参数 | 类型 | 说明 |
| --- | --- | --- |
| start_date | date | 时间段起点，按课期开课日（`academy_session.start_at`）过滤 |
| end_date | date | 时间段终点，按课期开课日过滤 |
| club_id | uuid | 会所筛选 |
| course_category | string | 课程类别筛选 |
| course_type | string | 课程类型筛选，取 `offline` / `bootcamp` |

响应字段：`total_courses`、`items[]`。每个 `items` 元素包含
`course_id`、`title`、`category`、`course_type`、`session_count`、
`enrollment_count`、`attendance_count`、`review_count`、
`non_member_enrollment_count`、`lead_count`、`connection_count`、
`attendance_rate`、`completion_rate`、`satisfaction_score`、`review_rate`。

### 2.2 GET /api/admin/academy/stats/overview

返回合计指标 `totals` 与最近 12 个月按月趋势 `monthly`。查询参数与 courses
端点一致。`monthly` 固定 12 个月，月份连续无缺口；某月无数据时计数为 0、
比率为 `null`。

### 2.3 鉴权

管理端接口可携带请求头 `X-Admin-Token`。当环境变量 `ADMIN_API_TOKEN` 已配置时
校验该头；未配置时放行（仅建议本地演示使用）。令牌值只从环境变量读取，仓库内
不含任何真实令牌。

## 三、运行前提

| 项目 | 版本要求 | 说明 |
| --- | --- | --- |
| Python | 3.11 及以上 | 使用 `X | None` 联合类型语法与 `datetime.UTC` 兼容写法 |
| FastAPI | 0.115+ | 接口框架 |
| SQLAlchemy | 2.0+ | 2.x 风格 ORM 与查询构造 |
| Alembic | 1.13+ | 数据库迁移 |
| PostgreSQL | 16 | 生产与压测使用的数据库，含 pgvector 扩展 |
| Redis | 7（可选） | 本单接口本身无状态，未直接使用；预留缓存接入 |

系统依赖：PostgreSQL 16 客户端库（`psycopg` 3.x）、HTTP 客户端（`httpx`，仅
启用真实商机模块对接时需要）。

### 环境变量

所有配置只从环境变量读取，仓库内不保存任何密钥。复制 `.env.example` 为
`.env` 并按部署环境填写，或直接导出到进程环境。

| 变量 | 是否必需 | 默认值 | 说明 |
| --- | --- | --- | --- |
| DATABASE_URL | 生产必需 | 本地 SQLite 文件 | 数据库连接串，例如 `postgresql+psycopg://<user>:<password>@<host>:<port>/<database>` |
| ADMIN_API_TOKEN | 否 | 空（不校验） | 管理端令牌，请求头 `X-Admin-Token` |
| OPPORTUNITY_API_BASE | 否 | 空（走本地 mock） | 商机模块统计接口地址 |
| OPPORTUNITY_API_KEY | 否 | 空 | 商机模块访问令牌 |
| OPPORTUNITY_TIMEOUT_SECONDS | 否 | 2 | 商机模块调用超时（秒） |
| CONNECTION_WINDOW_DAYS | 否 | 30 | 「课程带来的连接」统计窗口天数 |
| APP_NAME | 否 | academy-stats-api | 应用名 |
| APP_ENV | 否 | prod | 运行环境标识 |
| LOG_LEVEL | 否 | INFO | 日志级别 |

## 四、运行与验证命令

### 4.1 安装依赖

```bash
python -m venv .venv
# 激活虚拟环境（按操作系统选择其一）
# source .venv/bin/activate
# .venv\Scripts\activate
pip install -r requirements.txt
pip install -r requirements-postgres.txt
```

### 4.2 初始化数据库

```bash
export DATABASE_URL='postgresql+psycopg://<user>:<password>@<host>:<port>/<database>'
alembic upgrade head
```

不接 PostgreSQL 时可用本地 SQLite 直接跑：

```bash
export DATABASE_URL='sqlite+pysqlite:///./academy_stats.sqlite3'
python -c "from app.db.base import Base; from app.db.session import init_engine; e=init_engine('sqlite+pysqlite:///./academy_stats.sqlite3'); Base.metadata.create_all(e)"
```

### 4.3 灌入演示数据

```bash
# 手算对照数据集（两门课、18 条有效报名）
python scripts/seed_demo.py --mode handcheck

# 压测数据集（200 门课、2000 条有效报名）
python scripts/seed_demo.py --mode load --courses 200 --enrollments 2000
```

### 4.4 启动服务

```bash
uvicorn app.main:app --port 8080
```

### 4.5 运行测试

```bash
# 全部用例（默认使用内存 SQLite，不需要外部数据库）
python -m pytest tests -v

# 手算对照用例（AC2）
python -m pytest tests/test_handcheck_alignment.py -v

# 口径表与实现一致性用例（AC1）
python -m pytest tests/test_readme_metric_table.py -v

# 边界值用例
python -m pytest tests/test_metric_edge_cases.py -v

# 在 PostgreSQL 16 上跑同一套用例
export TEST_DATABASE_URL='postgresql+psycopg://<user>:<password>@<host>:<port>/<database>'
python -m pytest tests -v
```

### 4.6 打印手算数据集的实际接口输出

```bash
python scripts/dump_handcheck.py
```

输出为两个端点的完整 JSON，可直接与 README 第五节的手算值逐位比对。

### 4.7 性能压测

```bash
# 需要 PostgreSQL 16 与已灌入的压测数据集
export DATABASE_URL='postgresql+psycopg://<user>:<password>@<host>:<port>/<database>'
python scripts/bench_stats.py --concurrency 4 --rounds 50 --warmup 10

# 更高并发只作压力参考
python scripts/bench_stats.py --concurrency 8 --rounds 60 --output logs/bench-c8.txt

# 把三份结果画成图（输出 docs/checks/bench-p95.png 与同名 png 信息文本）
python scripts/plot_bench.py
```

脚本并发请求两个端点，打印 P50 / P95 / P99 与请求总数，并把结果写入
`logs/bench-p95.txt`。参数含义：`--concurrency` 并发线程数、`--rounds`
每端点请求轮数、`--warmup` 预热请求数（不计入统计）。

### 4.8 压测实测结果（本仓库 logs/ 内为原始输出）

数据集 200 门课 / 2000 条有效报名（`--mode load --courses 200 --enrollments 2000`），
PostgreSQL 16，服务用单进程 uvicorn 内嵌启动，客户端用线程池发起真实 HTTP 请求。

| 并发 | 端点 | 请求数 | 失败 | P50 | P95 | P99 | 证据 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | courses | 40 | 0 | 127.0 ms | 216.2 ms | 223.0 ms | logs/bench-c1.txt |
| 1 | overview | 40 | 0 | 158.7 ms | 310.5 ms | 418.1 ms | logs/bench-c1.txt |
| 4 | courses | 50 | 0 | 442.4 ms | 580.7 ms | 702.8 ms | logs/bench-p95.txt |
| 4 | overview | 50 | 0 | 371.2 ms | 446.8 ms | 572.1 ms | logs/bench-p95.txt |
| 8 | courses | 60 | 0 | 768.9 ms | 936.6 ms | 967.0 ms | logs/bench-c8.txt |
| 8 | overview | 60 | 0 | 781.4 ms | 928.4 ms | 972.9 ms | logs/bench-c8.txt |

结论与边界（如实说明）：

- 单并发与 4 并发下，两端点 P95 均低于 800 ms，验收口径下达标（4 并发较大 P95 = 580.7 ms）。
- 8 并发下 P95 分别 936.6 / 928.4 ms，超过 800 ms，属于本 v1 单进程实现的已知瓶颈：
  同步 SQLAlchemy 会话 + 单 uvicorn 进程，Python 侧 GIL 与逐请求建会话在 8 路并发时排队，
  不是 SQL 本身慢（4 并发 P50 仅 442 ms，P99 与 P95 差距很小，说明是排队而非个别慢查询）。
- 生产多并发场景的改进方向：gunicorn/uvicorn 多 worker（每 worker 独立进程绕开 GIL）、
  连接池预热、对课程元信息加 Redis 缓存。这些属于部署参数，本单代码已按无状态设计，
  不改业务逻辑即可水平扩展。
- 压测图见 `docs/checks/bench-p95.png`，其图像尺寸与像素格式见
  `docs/checks/bench-p95-png.txt`。

## 五、手算对照

手算数据集（`scripts/seed_demo.py` 的 `seed_handcheck`）刻意包含已取消报名、
审核未通过报名、不可见评价、非会员学员、无学员企业与窗口外商机等边界情形。

课程「产业认知系列课程第1期」（线下课）：

| 项目 | 手算过程 | 手算值 | 接口实测值 |
| --- | --- | --- | --- |
| 有效报名数 | 12 条报名记录 - 1 已取消 - 1 审核未通过 | 10 | 10 |
| 签到数 | 手工标记签到的报名条数 | 6 | 6 |
| 出勤率 | 6 ÷ 10 | 0.6000 | 0.6 |
| 完课率 | 线下课签到即完成，6 ÷ 10 | 0.6000 | 0.6 |
| visible 评价数 | 3 条可见评价（另有 1 条不可见不计入） | 3 | 3 |
| 满意度 | (5 + 4 + 5) ÷ 3 | 4.6667 | 4.6667 |
| 评价率 | 3 ÷ 6 | 0.5000 | 0.5 |
| 非会员报名数 | 有效报名中学员企业非会员的人次 | 4 | 4 |
| 线索数 | 4 条有效非会员报名各产生 1 条线索 | 4 | 4 |
| 课程带来的连接 | 4 条商机 mock 事件中 2 条同时满足窗口与两端企业条件 | 2 | 2 |

课程「资本与战略训练营第1期」（训练营）：

| 项目 | 手算过程 | 手算值 | 接口实测值 |
| --- | --- | --- | --- |
| 有效报名数 | 8 条报名记录全部有效 | 8 | 8 |
| 签到数 | 开营期 5 人签到 | 5 | 5 |
| 出勤率 | 5 ÷ 8 | 0.6250 | 0.625 |
| 完课率 | 开营签到 5 ÷ 录取 8 | 0.6250 | 0.625 |
| visible 评价数 | 0 | 0 | 0 |
| 满意度 | 无样本，不可计算 | null | null |
| 评价率 | 0 ÷ 5 | 0.0000 | 0.0 |
| 非会员报名数 | 8 条有效报名中 3 条来自非会员企业 | 3 | 3 |
| 线索数 | 3 条有效非会员报名各产生 1 条线索 | 3 | 3 |
| 课程带来的连接 | 无满足条件的商机事件 | 0 | 0 |

合计（overview 的 `totals`）：有效报名 18、签到 11、评价 3、非会员报名 7、
线索 7、连接 2；出勤率 11 ÷ 18 = 0.6111；满意度 14 ÷ 3 = 4.6667；
评价率 3 ÷ 11 = 0.2727。

## 六、边界值与不合格判定

| 情形 | 判定规则 | 返回 |
| --- | --- | --- |
| 有效报名数为 0 | 出勤率、完课率分母为 0，不可计算 | 比率字段为 `null`，不是 0 |
| 签到数为 0 | 评价率分母为 0 | `review_rate` 为 `null` |
| 无 visible 评价 | 满意度无样本 | `satisfaction_score` 为 `null` |
| 评价数为 0 但签到数大于 0 | 评价率可计算 | `review_rate` 为 `0.0000`，不是 `null` |
| 报名状态为 cancelled / rejected | 不计入有效报名，也不计入签到 | 不出现在任何计数里 |
| 报名或签到被软删除 | 不参与统计 | 不出现在任何计数里 |
| 评价 visible = false | 不进入满意度与评价率 | 不计入评价数 |
| 线下课完课率 | 签到即完成 | 与出勤率完全相等 |
| 训练营完课率 | 分子取开营期去重签到人数 | 不使用全部课期签到数 |
| 商机事件早于课期结束 | 窗口从课期 end_at 起算 | 不计入连接数 |
| 商机事件晚于课期结束 30 天 | 超出窗口 | 不计入连接数 |
| 商机事件一端不是该课期学员企业 | 不满足口径 | 不计入连接数 |
| 商机类型不是 match / deal | 不属于「对接或商机」 | 不计入连接数 |
| 时间段筛选 | 按课期开课日 `start_at` | 只统计开课日在区间内的课期 |
| 非法日期参数 | 参数解析失败 | 返回 400，不返回 500 |

## 七、对接点与依赖

本单依赖 **S3-MATCH（供需、匹配与商机）** 的统计接口。按需求「先用接口桩或
mock 先行」的要求，v1 交付内置两套实现，由环境变量切换：

| 环境 | 客户端 | 数据来源 |
| --- | --- | --- |
| 未设置 `OPPORTUNITY_API_BASE` | `MockOpportunityClient` | 本地 `mock_opportunity_event` 表 |
| 已设置 `OPPORTUNITY_API_BASE` | `HttpOpportunityClient` | `GET {base}/internal/stats/opportunities?session_id=&since=&until=`，Bearer 鉴权 |

两套客户端返回同一种 `OpportunityRecord` 结构，聚合层口径完全一致，
替换成真实模块时指标计算逻辑无需改动。HTTP 客户端是预留的接入点，尚未与
真实的商机模块联调。

## 八、目录结构

```
app/
  api/admin/academy/stats.py   两个统计端点
  clients/opportunity_client.py 商机模块对接点（mock 与 HTTP 两套实现）
  core/config.py                集中配置（只读环境变量）
  db/                           会话管理与数据模型
  domain/metrics.py             七项指标口径的唯一真源
  schemas/academy_stats.py      响应模型
  services/academy_stats.py     聚合计算
migrations/                     Alembic 迁移
scripts/
  seed_demo.py                  虚构数据生成（手算集与压测集）
  dump_handcheck.py             打印手算集接口输出
  bench_stats.py                并发压测，打印 P50/P95/P99
tests/                          接口测试、手算对照、口径表一致性、边界值
docs/checks/ac-states.log       验收标准逐条状态
logs/                           测试与压测原始输出
```

## 九、数据说明

本仓库内所有数据均为虚构数据：企业名、课程名、学员名、会所名一律使用示意名称，
不含任何真实个人信息、企业信息或客户信息。金额字段一律以「分」为单位的整数存储。
