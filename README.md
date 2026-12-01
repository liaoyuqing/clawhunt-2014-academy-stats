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
   签到数」= `session_role='opening'` 课期的去重签到人数。（「录取数」为本单口径推断，
   详见第二节 2.2。）
4. **满意度与评价率同口径**：都只使用 `visible=true` 的评价，不混用两种口径。
5. **评价归属**：一条评价归属到「评价人签到过的最晚课期」；若评价人从未签到，
   归属该课程最晚的课期。按月趋势即按课期开课月归属。（此为评价归属口径推断，
   详见第二节 2.1。）
6. **比率精度**：所有比率统一保留 4 位小数，四舍五入（ROUND_HALF_UP），
   接口返回值可与手算结果逐位比较。
7. **课程带来的连接**：连接事件必须同时满足两个条件才计入 ——
   (a) 发生在课期结束后的 30 天窗口内；(b) 对接双方企业都是该课期的学员企业。

## 二、口径推断说明

需求原文（S6-ACAD-036）对以下两处口径没有写死到字段级，本单做了推断并固化实现。
两处推断都已写成锁定用例（`tests/test_metric_inference.py`），一旦实现偏离用例即失败，
强制同步文档。**若核心团队另有明确规定，请以核心团队口径为准**，届时同步修改
`app/services/academy_stats.py` 与本节的记录。

### 2.1 评价归属到哪个课期

- **原文表述**：需求只写「满意度 = visible 评价总体均分」「评价率 = 评价数 ÷ 签到数」，
  未规定一条课程级评价应归属到哪一个课期，而按月趋势、按课期筛选都需要这个归属。
- **本单采用的口径**：一条 visible 评价归属到「评价人签到过的最晚课期」；若评价人从未
  签到，则归属该课程最晚的课期。课程级（`courses` 端点）统计不区分课期，取该课程全部
  visible 评价之和，本推断只影响 `overview` 的按月趋势归属。
- **推断依据**：评价表 `academy_review` 只带 `course_id` 不带 `session_id`（课程级评价），
  而趋势最小粒度是「月」，需要把评价落到某个月。用「评价人实际的签到课期」比按课程
  开课月平摊更贴合真实发生时间；同一人多期参加时以最晚一期为评价对象最符合直觉。
  无签到记录时退化为该课程最晚课期，保证评价不丢失。
- **备选口径与未选原因**：（a）按课程所有课期平均分摊 —— 会产生小数评价数，与「评价数
  为整数计数」矛盾；（b）统一归属课程最早课期 —— 忽略了学员实际参训时间，趋势失真；
  （c）要求评价必须带课期 ID —— 需求表结构未提供该字段，属于改表，超出本单范围。

### 2.2 训练营完课率的分母「录取数」

- **原文表述**：需求写「训练营 = 开营签到数 ÷ 录取数」，但没有定义「录取数」对应哪张表
  的哪个口径。
- **本单采用的口径**：录取数 = 该课程**全部课期**的有效报名数之和（有效报名即
  `state in ('pending','approved')` 且未软删除，排除已取消与审核未通过）；分子开营签到数 =
  `session_role='opening'` 课期的去重签到人数。
- **推断依据**：训练营是多课期课程，一名学员报名一次即被「录取」，其后可参加多个课期；
  用「全部课期有效报名之和」既覆盖只在后续期报名的人，又与「有效报名 = 不含已取消与
  审核未通过」的全局口径自洽，分母不会因只取开营期而漏掉后续期录取者。用例
  `test_bootcamp_completion_denominator_is_sum_of_all_sessions` 构造开营期 3 人 + 后续期 2 人，
  断言完课率为 2 ÷ 5 = 0.4000（而非 2 ÷ 3 = 0.6667）。
- **备选口径与未选原因**：（a）只取开营期有效报名为分母 —— 会漏掉后续期录取者，且当开营
  期报名少于后续期时完课率可能虚高（如上述用例得 0.6667）；（b）单独新增「录取」实体表 ——
  需求未给出该表，属改表范围外；（c）用去重人头而非报名人次 —— 一人多期会重复计录取，
  与「报名人次」口径不一致。

### 2.3 「课期结束后 30 天内」是否包含端点

- **原文表述**：需求写「课程带来的连接 = 课期结束后 30 天内同课期学员企业之间新建的对接或商机数」，
  但没有说明窗口的两个端点——课期结束那一刻、结束后第 30 天——是否计入。
- **本单采用的口径**：闭区间 `[end_at, end_at + 30 天]`，两个端点都计入。
- **推断依据**：`end_at` 是课期结束的那一刻，属于「课期结束时」而非「结束后」，按「内」的自然
  含义应当计入；右端点取满 30 天整，与 `app/clients/opportunity_client.py` 的 `connection_window()`
  返回 `(end_at, end_at + 30 天)` 且 SQL 用 `>=` / `<=` 的实现一致；闭区间没有「差一秒算不算」的空洞，
  边界判定可解释、可复现。
- **备选口径与未选原因**：（a）半开区间 `[end_at, end_at + 30 天)`——会把恰好落在第 30 天整点的事件
  判为窗外，与「30 天内」的字面理解冲突；（b）开区间 `(end_at, end_at + 30 天]`——会把课期结束那一刻
  发生的事件判为窗外，与「课期结束后起算」的本意不符；（c）按自然月折算——需求写的是 30 天，不是一个月，
  且月末天数不一致会导致口径漂移。
- 锁定用例：`tests/test_metric_edge_cases.py::test_connection_window_boundaries_are_closed` 用 4 个
  事件（恰好 `end_at`、恰好 `+30 天`、`-1 秒`、`+30 天+1 秒`）断言连接数为 2，端点时刻的取舍一旦被改
  动用例即失败。

## 三、接口说明

### 3.1 GET /api/admin/academy/stats/courses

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

### 3.2 GET /api/admin/academy/stats/overview

返回合计指标 `totals` 与最近 12 个月按月趋势 `monthly`。查询参数与 courses
端点一致。`monthly` 固定 12 个月，月份连续无缺口；某月无数据时计数为 0、
比率为 `null`。

### 3.3 鉴权（fail closed）

两个管理端接口都要求请求头 `X-Admin-Token`，且环境变量 `ADMIN_API_TOKEN` 必须配置，
采用 fail closed 策略，**不存在「留空放行」的行为**：

| 情形 | 行为 |
| --- | --- |
| `ADMIN_API_TOKEN` 未设置或为空 | 进程启动即抛 `ConfigurationError` 直接退出；若运行期被清空，端点返回 **503**，响应体 `detail.code = ADMIN_TOKEN_NOT_CONFIGURED` |
| `ADMIN_API_TOKEN` 已设置，请求头 `X-Admin-Token` 缺失 | **401**，`detail.code = ADMIN_TOKEN_INVALID` |
| `ADMIN_API_TOKEN` 已设置，请求头 `X-Admin-Token` 不正确 | **401**，`detail.code = ADMIN_TOKEN_INVALID` |
| `ADMIN_API_TOKEN` 已设置，请求头 `X-Admin-Token` 正确 | 正常返回 200 |

令牌值只从环境变量读取，仓库内不含任何真实令牌。上述四种情形都有用例覆盖
（`tests/test_auth.py`）。

## 四、运行前提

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

| 变量名 | 是否必填 | 默认值 | 示例值 | 说明 |
| --- | --- | --- | --- | --- |
| DATABASE_URL | 生产必填；主路径（内存 SQLite）不必填 | `sqlite+pysqlite:///./academy_stats.sqlite3` | `postgresql+psycopg://<user>:<password>@<host>:<port>/<database>` | 数据库连接串 |
| ADMIN_API_TOKEN | **必填**（缺则启动失败） | 无 | `<admin-token>` | 管理端令牌，请求头 `X-Admin-Token`；fail closed |
| OPPORTUNITY_API_BASE | 否 | 空（走本地 mock） | `https://<商机模块域名>/api` | 商机模块统计接口地址 |
| OPPORTUNITY_API_KEY | 否 | 空 | `<opportunity-api-key>` | 商机模块访问令牌（Bearer） |
| OPPORTUNITY_TIMEOUT_SECONDS | 否 | `2` | `3` | 商机模块调用超时（秒） |
| CONNECTION_WINDOW_DAYS | 否 | `30` | `30` | 「课程带来的连接」统计窗口天数 |
| APP_NAME | 否 | `academy-stats-api` | `academy-stats-api` | 应用名（仅用于健康检查输出） |
| APP_ENV | 否 | `prod` | `staging` | 运行环境标识 |
| LOG_LEVEL | 否 | `INFO` | `DEBUG` | 日志级别 |
| TEST_DATABASE_URL | 否（仅测试用） | 内存 SQLite | `postgresql+psycopg://<user>:<password>@<host>:<port>/<database>` | 让测试用例改跑指定数据库 |

主路径（`python -m pytest tests`）不需要上表任何变量：用例自带内存库与运行期随机令牌。

## 五、运行与验证命令

本仓库的验证分两条路径：**主路径**只需要 Python 与依赖，用内存 SQLite 跑全部用例，
不装数据库、不设任何环境变量；**完整验证路径（可选）**接 PostgreSQL 16，用于验证
Alembic 迁移、真实数据库方言与并发性能指标。

### 5.1 主路径：装依赖 + 跑全部用例（零外部依赖）

```bash
pip install -r requirements.txt     # 一条命令装齐全部依赖
python -m pytest tests              # 一条命令跑全部用例，期望 38 passed
```

说明：

- 用例默认使用内存 SQLite（`sqlite+pysqlite:///:memory:`），不需要安装数据库，
  也不需要设置任何环境变量；
- 管理端令牌由测试夹具在运行时随机生成并注入环境变量，仓库内不保存令牌字面量；
- 成功标志：输出末尾为 `38 passed`（含口径表一致性、手算对照、边界值、口径推断
  锁定、鉴权 fail closed 五组用例）。

主路径下还可以零依赖查看手算对照的接口原始输出：

```bash
python scripts/dump_handcheck.py   # 打印两个端点的完整 JSON，可直接与第六节手算值比对
```

主路径还可以零依赖做一次时延冒烟：内存 SQLite 灌 200 门课 / 2000 条有效报名，
两个端点各打 50 次（含 5 次预热），末行输出 `RESULT=PASS` 或 `RESULT=FAIL`，失败时非零退出。

```bash
python scripts/bench_sqlite.py | tee logs/bench-sqlite.txt   # 期望末行 RESULT=PASS
```

这一条是**主路径可复现的时延冒烟**，用于确认 200 课 / 2000 报名的量级下接口不是秒级响应；
正式的 AC3 证据仍然是 5.2 节的 PostgreSQL 16 + `uvicorn --workers 4` 并发压测。

### 5.2 完整验证路径（可选）：PostgreSQL 16 + 迁移 + 压测

只在需要验证迁移脚本、PG 方言与性能指标时才需要这条路径。

```bash
pip install -r requirements-postgres.txt
export DATABASE_URL='postgresql+psycopg://<user>:<password>@<host>:<port>/<database>'
export ADMIN_API_TOKEN='<admin-token>'
alembic upgrade head
python scripts/seed_demo.py --mode load --courses 200 --enrollments 2000
python scripts/bench_workers.py --workers 4 --concurrency 8 --rounds 100 --warmup 5 --output logs/bench-c8-workers.txt
```

在 PostgreSQL 16 上跑同一套用例（验证方言差异）：

```bash
export TEST_DATABASE_URL='postgresql+psycopg://<user>:<password>@<host>:<port>/<database>'
python -m pytest tests -v
```

### 5.3 手工起服务（可选）

```bash
export ADMIN_API_TOKEN='<admin-token>'
uvicorn app.main:app --port 8080
curl -H "X-Admin-Token: <admin-token>" 'http://<host>:8080/api/admin/academy/stats/courses'
```

`ADMIN_API_TOKEN` 未设置时进程会直接报错退出（fail closed，见 3.3 鉴权）。

### 5.4 性能压测

```bash
# 需要 PostgreSQL 16 与已灌入的压测数据集
export DATABASE_URL='postgresql+psycopg://<user>:<password>@<host>:<port>/<database>'

# 单进程形态（开发参考）
python scripts/bench_stats.py --concurrency 1 --rounds 100 --warmup 10 --output logs/bench-c1.txt
python scripts/bench_stats.py --concurrency 4 --rounds 100 --warmup 10 --output logs/bench-c4.txt
python scripts/bench_stats.py --concurrency 8 --rounds 60 --output logs/bench-c8.txt

# 多 worker 生产形态（uvicorn --workers 4，每个 worker 独立进程）
python scripts/bench_workers.py --workers 4 --concurrency 4 --rounds 100 --warmup 5 --output logs/bench-c4-workers.txt
python scripts/bench_workers.py --workers 4 --concurrency 8 --rounds 200 --warmup 5 --output logs/bench-c8-workers.txt

# 出图（单进程图 docs/checks/bench-p95.png、多 worker 图 docs/checks/bench-p95-workers.png）
python scripts/plot_bench.py
```

`scripts/bench_stats.py` 在进程内起单进程 ASGI 服务并发请求两个端点，打印
P50 / P95 / P99 与请求总数，结果写入 `--output` 指定的文件。参数含义：
`--concurrency` 并发线程数、`--rounds` 每端点请求轮数、`--warmup`
预热请求数（不计入统计）。

`scripts/bench_workers.py` 用子进程拉起真实的
`python -m uvicorn app.main:app --workers N`（生产部署形态），再用线程池并发
发真实 HTTP 请求。多 worker 下不做长连接复用（每次新建连接，由内核把请求均摊到
各 worker），否则请求会一直落在少数 worker 上导致负载不均。脚本结束按进程树整体
结束 worker，避免残留进程。

### 5.5 压测实测结果（本仓库 logs/ 内为原始输出）

**AC3 验收结论（生产部署形态 uvicorn --workers 4）：4 并发 P95 = 255.7 ms；
8 并发 P95 = 396.6 ms，两档均 ≤ 800 ms，达标。** 交付正文与 docs/checks/ac-states.log
采用同一口径。8 并发另复跑 4 次，P95 分别为 363.5 / 480.3 / 740.3 / 776.3 ms，
全部 ≤ 800 ms，复跑全记录见 `logs/bench-variance.txt`。

数据集 200 门课 / 2000 条有效报名（`--mode load --courses 200 --enrollments 2000`），
PostgreSQL 16，客户端用线程池发起真实 HTTP 请求。

**表一：uvicorn --workers 4（多进程，生产形态，AC3 取值来源）**

| 并发 | 端点 | 请求数 | 失败 | P50 | P95 | P99 | 证据 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 4 | courses | 100 | 0 | 146.0 ms | 230.8 ms | 251.9 ms | logs/bench-c4-workers.txt |
| 4 | overview | 100 | 0 | 149.7 ms | 255.7 ms | 271.1 ms | logs/bench-c4-workers.txt |
| 8 | courses | 200 | 0 | 262.1 ms | 389.6 ms | 415.2 ms | logs/bench-c8-workers.txt |
| 8 | overview | 200 | 0 | 247.5 ms | 396.6 ms | 450.5 ms | logs/bench-c8-workers.txt |

**表二：单进程 uvicorn（开发/单实例形态，仅作对照，不是生产部署形态）**

| 并发 | 端点 | 请求数 | 失败 | P50 | P95 | P99 | 证据 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | courses | 100 | 0 | 149.1 ms | 260.8 ms | 331.7 ms | logs/bench-c1.txt |
| 1 | overview | 100 | 0 | 144.0 ms | 395.5 ms | 832.8 ms | logs/bench-c1.txt |
| 4 | courses | 100 | 0 | 497.8 ms | 731.6 ms | 868.0 ms | logs/bench-c4.txt |
| 4 | overview | 100 | 0 | 455.1 ms | 537.9 ms | 611.0 ms | logs/bench-c4.txt |
| 8 | courses | 60 | 0 | 927.5 ms | 1606.2 ms | 1699.0 ms | logs/bench-c8.txt |
| 8 | overview | 60 | 0 | 866.5 ms | 1257.7 ms | 1358.3 ms | logs/bench-c8.txt |

结论与边界（如实说明）：

- 生产形态（4 worker）下 4 并发与 8 并发均达标：4 并发较大 P95 = 255.7 ms，
  8 并发较大 P95 = 396.6 ms。多进程每个 worker 各自持有 GIL 与独立连接池，
  是生产环境的标准部署形态。
- 单进程下 8 并发 P95 = 1606.2 / 1257.7 ms 超 800 ms，是部署形态问题而非查询慢：
  同一套 SQL 在 4 并发单进程 P95 为 731.6 ms，且 P99 与 P95 只差约 136 ms（无长尾慢查询）；
  请求在单进程内排队，扩到 4 个 worker 后 8 并发 P95 降到 396.6 ms。逐条 SQL 均 ≤ 12 ms
  （见 app/services/academy_stats.py 的聚合查询设计说明），瓶颈在单进程排队。
- 压测机为共享机器，同一档位复跑间 P95 存在抖动（详见 `logs/bench-variance.txt`），
  因此 AC3 取生产形态的实测值，并以 5 次复跑全部 ≤ 800 ms 作为稳定性佐证。
- 多并发场景应以多 worker（gunicorn/uvicorn 多进程）部署；代码已按无状态设计，
  仅调部署参数即可水平扩展，不改业务逻辑。
- 压测图：单进程 `docs/checks/bench-p95.png`、多 worker `docs/checks/bench-p95-workers.png`，
  图像尺寸与像素格式见同名 `*-png.txt`。

## 六、手算对照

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

## 七、边界值与不合格判定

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

## 八、对接点与依赖

本单依赖 **S3-MATCH（供需、匹配与商机）** 的统计接口。按需求「先用接口桩或
mock 先行」的要求，v1 交付内置两套实现，由环境变量切换：

| 环境 | 客户端 | 数据来源 |
| --- | --- | --- |
| 未设置 `OPPORTUNITY_API_BASE` | `MockOpportunityClient` | 本地 `mock_opportunity_event` 表 |
| 已设置 `OPPORTUNITY_API_BASE` | `HttpOpportunityClient` | `GET {base}/internal/stats/opportunities?session_id=&since=&until=`，Bearer 鉴权 |

两套客户端返回同一种 `OpportunityRecord` 结构，聚合层口径完全一致，
替换成真实模块时指标计算逻辑无需改动。HTTP 客户端是预留的接入点，尚未与
真实的商机模块联调。

## 九、目录结构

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
  bench_sqlite.py               主路径时延冒烟（内存 SQLite，200 课/2000 报名，末行 RESULT）
  bench_stats.py                单进程并发压测，打印 P50/P95/P99
  bench_workers.py              多 worker（uvicorn --workers N）生产形态并发压测
  plot_bench.py                 把压测结果画成图（单进程图与多 worker 图）
tests/                          接口测试、手算对照、口径表一致性、边界值、口径推断锁定、鉴权 fail closed
docs/checks/ac-states.log       验收标准逐条状态
logs/                           测试与压测原始输出（含压测复跑全记录 bench-variance.txt）
```

## 十、数据说明

本仓库内所有数据均为虚构数据：企业名、课程名、学员名、会所名一律使用示意名称，
不含任何真实个人信息、企业信息或客户信息。金额字段一律以「分」为单位的整数存储。
