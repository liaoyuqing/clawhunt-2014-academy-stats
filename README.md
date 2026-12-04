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
| 完课率 | 线下课：签到数 ÷ 有效报名数（等于出勤率）；训练营：开营签到数 ÷ 录取数 | academy_attendance / academy_session(session_role='opening') ÷ academy_enrollment | 线下课签到即完成；训练营取开营期去重签到人数与该课程全部课期有效报名数之和；overview 合计同口径（训练营计开营签到、线下课计签到，分母为全部有效报名） |
| 满意度 | AVG(rating) WHERE visible = true | academy_review_summary（评价汇总表） | 仅统计 visible 评价的总体均分（1~5 分）；按课程+月从汇总表取 rating_sum 与 visible_review_count，无样本返回 null；REVIEW_SUMMARY_SOURCE=detail 时回退 academy_review 明细 |
| 评价率 | 评价数 ÷ 签到数 | academy_review_summary ÷ academy_attendance | 评价数与满意度同源（汇总表 visible 评价条数）；签到数为 0 时返回 null；回退明细时响应 review_stats_source 标注 detail 或 detail_fallback |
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

8. **时间段筛选的结束日**：`end_date` 只给日期（`YYYY-MM-DD`）时覆盖结束日全天，
   判定为 `start_at < 次日 0 点`；若 `end_date` 带时刻（如 `2026-03-31T12:00:00`），
   仍按该时刻闭区间过滤。
9. **最近 12 个月**：`overview` 的 `monthly` 固定 12 个连续月，终点为当前月
   （进程时钟可被依赖覆盖注入，便于测试）；请求带 `end_date` 时以 `end_date` 所在月为终点。
   数据里存在未来排期课期时，窗口不会被带到未来。
10. **合计（overview totals）的完课率**：不把合计出勤率直接当完课率。训练营部分累加
    开营签到数与录取数，线下课部分累加签到数与有效报名数，合计完课率 =
    (Σ 训练营开营签到 + Σ 线下课签到) ÷ Σ 有效报名，与按课程口径逐项汇总一致。
11. **评价数据来源**：满意度与评价数从评价汇总表 `academy_review_summary` 取数
    （订单要求「数据来自学院表与评价汇总表」），按课程+月读取 `rating_sum` /
    `visible_review_count`；汇总表由 `scripts/sync_review_summary.py` 按明细归属规则同步。
    接口响应的 `review_stats_source` 标注本次取数路径：`summary` / `detail` /
    `detail_fallback`。对接细节见第八节。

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
| end_date | date | 时间段终点，按课期开课日过滤；只给日期时覆盖结束日全天，带时刻时按该时刻闭区间 |
| club_id | uuid | 会所筛选 |
| course_category | string | 课程类别筛选 |
| course_type | string | 课程类型筛选，取 `offline` / `bootcamp` |

响应字段：`total_courses`、`items[]`。每个 `items` 元素包含
`course_id`、`title`、`category`、`course_type`、`session_count`、
`enrollment_count`、`attendance_count`、`review_count`、
`non_member_enrollment_count`、`lead_count`、`connection_count`、
`attendance_rate`、`completion_rate`、`satisfaction_score`、`review_rate`。

### 3.2 GET /api/admin/academy/stats/overview

返回合计指标 `totals`、最近 12 个月按月趋势 `monthly` 与本次评价取数路径
`review_stats_source`。查询参数与 courses 端点一致。`monthly` 固定 12 个月，月份连续
无缺口；终点为当前月（未带 `end_date` 时；时钟可注入），带 `end_date` 时取该月为终点，
未来排期课期不会把窗口带到未来；某月无数据时计数为 0、比率为 `null`。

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
| REVIEW_SUMMARY_SOURCE | 否 | `summary` | `summary` / `detail` | 评价取数路径：`summary` 读评价汇总表；`detail` 强制回退 `academy_review` 明细 |
| REVIEW_SUMMARY_TABLE | 否 | `academy_review_summary` | `academy_review_summary` | 评价汇总表的表名（对接真实工单时按对方表名替换） |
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
python -m pytest tests              # 一条命令跑全部用例，期望 47 passed
```

说明：

- 用例默认使用内存 SQLite（`sqlite+pysqlite:///:memory:`），不需要安装数据库，
  也不需要设置任何环境变量；
- 管理端令牌由测试夹具在运行时随机生成并注入环境变量，仓库内不保存令牌字面量；
- 成功标志：输出末尾为 `47 passed`（含口径表一致性、手算对照、时间筛选与月份窗口、
  边界值、口径推断锁定、评价汇总表取数、鉴权 fail closed 七组用例）。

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
正式的 AC3 证据仍然是 5.2 节的 PostgreSQL 16 + 4 个独立进程 uvicorn 的并发压测。

### 5.2 完整验证路径（可选）：PostgreSQL 16 + 迁移 + 压测

只在需要验证迁移脚本、PG 方言与性能指标时才需要这条路径。

```bash
pip install -r requirements-postgres.txt
export DATABASE_URL='postgresql+psycopg://<user>:<password>@<host>:<port>/<database>'
export ADMIN_API_TOKEN='<admin-token>'
alembic upgrade head
python scripts/seed_demo.py --mode load --courses 200 --enrollments 2000
# 4 个独立单进程 uvicorn，各自占一个端口，客户端按端口轮询分发
python scripts/bench_workers.py --workers 4 --concurrency 8 --rounds 60 --warmup 10 --output logs/bench-c8-workers.txt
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

# 多进程形态：4 个独立单进程 uvicorn，各自一个端口，客户端轮询分发
python scripts/bench_workers.py --workers 4 --concurrency 4 --rounds 60 --warmup 10 --output logs/bench-c4-workers.txt
python scripts/bench_workers.py --workers 4 --concurrency 8 --rounds 60 --warmup 10 --output logs/bench-c8-workers.txt

# 出图（补充材料），单进程图 docs/checks/bench-p95.png、多进程图 docs/checks/bench-p95-workers.png
python scripts/plot_bench.py
```

`scripts/bench_stats.py` 在进程内起单进程 ASGI 服务并发请求两个端点，打印
P50 / P95 / P99 与请求总数，结果写入 `--output` 指定的文件。参数含义：
`--concurrency` 并发线程数、`--rounds` 每端点请求轮数、`--warmup`
预热请求数（不计入统计）。

`scripts/bench_workers.py` 用子进程拉起 N 个**独立的单进程** `uvicorn`
（`python -m uvicorn app.main:app --port <p>`），每个进程占一个空闲端口，客户端线程池
按端口轮询分发真实 HTTP 请求，并在每轮结束核对响应头 `X-Worker-Pid` 统计到的实际
服务进程 PID 数：少于 N 个直接判 `RESULT=FAIL` 并以非零码退出。每个进程的启动日志
落在 `logs/bench-workers/worker-<i>.log`，便于第三方核对确实有 N 个进程在服务。

> 为什么不直接用 `uvicorn --workers N`：在 Windows 上父进程把已 `listen` 的套接字
> 传给 spawn 子进程，子进程再 `listen` 会抛 `OSError [WinError 10022]`（见修复记录），
> 实际只有 1 个进程在服务。所以要证明多进程形态的时延，必须让每个进程独立 bind，
> 并逐一核对 PID。Linux 生产部署仍可用 `uvicorn --workers N` 或 gunicorn，业务代码
> 相同；本仓库多进程压测走独立端口方案，与平台无关。

### 5.5 压测实测结果（本仓库 logs/ 内为原始输出）

**AC3 验收结论（4 个独立单进程 uvicorn，各占一个端口，客户端轮询分发）：
4 并发较大 P95 = 276.0 ms；8 并发较大 P95 = 302.4 ms，两档均 ≤ 800 ms，达标。**
交付正文与 docs/checks/ac-states.log 采用同一口径。每轮压测结束都核对响应头
X-Worker-Pid 统计到的实际服务进程 PID 数，均为 4（期望 4）；不足 4 个脚本会判
RESULT=FAIL 并非零退出。本轮两档各复跑 2~4 次，预热后的每一次较大 P95 都 ≤ 800 ms，
逐次数字与文件见本节末「复跑与抖动」。

数据集 200 门课 / 2000 条有效报名（--mode load --courses 200 --enrollments 2000），
PostgreSQL 16.4（本机实例，同一台机器上起 uvicorn 与压测客户端），客户端用线程池发起
真实 HTTP 请求，每端点 60 轮、预热 10 轮 × 4 进程。

**表一：4 个独立单进程 uvicorn（AC3 取值来源）**

| 并发 | 端点 | 请求数 | 失败 | 服务进程 | P50 | P95 | P99 | 证据 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 4 | courses | 60 | 0 | 4 | 157.4 ms | 276.0 ms | 289.0 ms | logs/bench-c4-workers.txt |
| 4 | overview | 60 | 0 | 4 | 142.9 ms | 242.6 ms | 246.4 ms | logs/bench-c4-workers.txt |
| 8 | courses | 60 | 0 | 4 | 214.4 ms | 302.4 ms | 306.8 ms | logs/bench-c8-workers.txt |
| 8 | overview | 60 | 0 | 4 | 173.5 ms | 243.1 ms | 247.9 ms | logs/bench-c8-workers.txt |

终端原始输出的截图见 docs/checks/bench-console-c8.png：可见窗口标题 ClawHunt 2014 bench、
运行时间戳 2026-12-04 23:24:13、命令行、P50/P95/P99 表格、4 个 PID 与 RESULT=PASS，
同一次运行的文本输出为 logs/bench-c8-workers.txt（PID 与截图逐一对得上）。

**复跑与抖动（同一命令、同一数据集）**

| 档位 | 运行 | 较大 P95 | 结论 | 证据 |
| --- | --- | --- | --- | --- |
| 4 并发 | 预热后第 1 次 | 276.0 ms | PASS | logs/bench-c4-workers.txt |
| 4 并发 | 预热后第 2 次 | 310.8 ms | PASS | logs/bench-c4-workers-2.txt |
| 4 并发 | 首次冷缓存运行 | 868.7 ms | FAIL | logs/bench-c4-workers-cold-start.txt |
| 8 并发 | 第 1 次（截图那次） | 302.4 ms | PASS | logs/bench-c8-workers.txt |
| 8 并发 | 第 2 次 | 328.2 ms | PASS | logs/bench-c8-workers-2.txt |
| 8 并发 | 第 3 次 | 482.8 ms | PASS | logs/bench-c8-workers-3.txt |
| 8 并发 | 第 4 次 | 422.1 ms | PASS | logs/bench-c8-workers-4.txt |

**表二：单进程 uvicorn（开发/单实例形态，仅作对照；本表为上一轮同机实测，本轮未复跑，跑法与 SQL 相同）**

| 并发 | 端点 | 请求数 | 失败 | P50 | P95 | P99 | 证据 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | courses | 100 | 0 | 149.1 ms | 260.8 ms | 331.7 ms | logs/bench-c1.txt |
| 1 | overview | 100 | 0 | 144.0 ms | 395.5 ms | 832.8 ms | logs/bench-c1.txt |
| 4 | courses | 100 | 0 | 497.8 ms | 731.6 ms | 868.0 ms | logs/bench-c4.txt |
| 4 | overview | 100 | 0 | 455.1 ms | 537.9 ms | 611.0 ms | logs/bench-c4.txt |
| 8 | courses | 60 | 0 | 927.5 ms | 1606.2 ms | 1699.0 ms | logs/bench-c8.txt |
| 8 | overview | 60 | 0 | 866.5 ms | 1257.7 ms | 1358.3 ms | logs/bench-c8.txt |

结论与边界（如实说明）：

- 多进程形态下 4 并发与 8 并发均达标：较大 P95 分别为 276.0 / 302.4 ms，且 4 个进程都在服务。
  每个进程各自持有 GIL 与独立连接池，是生产环境的标准形态。
- 首次冷缓存运行超线（868.7 ms），如实留档：该次紧接 200 门课 / 2000 条报名的数据灌入，
  PG 共享缓冲与操作系统文件缓存都是冷的，同机还有 8 个其它项目的 pytest 进程争用 CPU。
  预热后的 6 次运行较大 P95 为 276.0 / 310.8（4 并发）与 302.4 / 328.2 / 482.8 / 422.1 ms（8 并发），
  全部 ≤ 800 ms；冷启动原始输出保留在 logs/bench-c4-workers-cold-start.txt，不做修剪。
- 单进程对照（上一轮同机实测）：8 并发 P95 = 1606.2 / 1257.7 ms 超 800 ms，是部署形态问题而非查询慢：
  同一套 SQL 在 4 并发单进程 P95 为 731.6 ms，且 P99 与 P95 只差约 136 ms（无长尾慢查询）；
  请求在单进程内排队，扩到 4 个独立进程后 8 并发 P95 降到 302.4 ms 量级。
- Windows 上 uvicorn --workers N 会因套接字继承后重复 listen 抛 OSError [WinError 10022]，
  所以本仓库多进程压测改为独立端口 + 轮询分发，并用 X-Worker-Pid 核对进程数；
  Linux 生产部署可直接用 uvicorn --workers N 或 gunicorn，业务代码不变。
- 压测机为共享机器：本轮复跑期间同机还有 8 个其它项目的 pytest 进程在跑，同档位 P95 在
  276.0~482.8 ms 之间抖动；AC3 取多进程形态实测值，并以复跑表逐次留证。
- 压测图：单进程 docs/checks/bench-p95.png、多进程 docs/checks/bench-p95-workers.png，
  图像尺寸与像素格式见同名 png 说明文本；图由 scripts/plot_bench.py 生成，仅作补充证据。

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
评价率 3 ÷ 11 = 0.2727；完课率按课程口径汇总 = (线下课签到 6 + 训练营开营签到 5) ÷ 18 = 0.6111。

本题手算数据里训练营只有开营期签到，因此合计完课率与合计出勤率恰好同为 0.6111；两者口径不同
（训练营用开营签到 ÷ 录取，线下课用签到 ÷ 报名），差异由 `tests/test_rework_acdf.py::
test_overview_completion_rate_uses_bootcamp_rule` 的专项数据集锁定：该集训练营 0.4000、线下课 1.0000、
合计完课率 0.6667，与合计出勤率 0.8889 明确不同。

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

### 8.1 商机模块（S3-MATCH）

本单依赖 **S3-MATCH（供需、匹配与商机）** 的统计接口。按需求「先用接口桩或
mock 先行」的要求，v1 交付内置两套实现，由环境变量切换：

| 环境 | 客户端 | 数据来源 |
| --- | --- | --- |
| 未设置 `OPPORTUNITY_API_BASE` | `MockOpportunityClient` | 本地 `mock_opportunity_event` 表 |
| 已设置 `OPPORTUNITY_API_BASE` | `HttpOpportunityClient` | `GET {base}/internal/stats/opportunities?session_id=&since=&until=`，Bearer 鉴权 |

两套客户端返回同一种 `OpportunityRecord` 结构，聚合层口径完全一致，
替换成真实模块时指标计算逻辑无需改动。HTTP 客户端是预留的接入点，尚未与
真实的商机模块联调。

### 8.2 评价汇总表（academy_review_summary）

订单原文要求满意度与评价数「数据来自学院表与评价汇总表」。本服务按只读方式消费
评价汇总表，不再从评价明细行现算：

| 项 | 内容 |
| --- | --- |
| 表名 | academy_review_summary，可用环境变量 REVIEW_SUMMARY_TABLE 覆盖 |
| 字段 | org_id、site_id、course_id、stat_month（月首日）、visible_review_count、rating_sum、synced_at |
| 取数口径 | 满意度 = Σrating_sum ÷ Σvisible_review_count（4 位小数、四舍五入）；评价率 = Σvisible_review_count ÷ 签到数 |
| 汇总行归属 | 按 course_id + stat_month 读入，再落到该月最晚开课的课期；若该月在本节课期集合里没有课期（被时间、俱乐部等筛选条件排除在外），整行跳过，避免把筛选窗口外的评价挪进窗口内 |
| 表未就绪时 | 仓库内置可重放的数据桩：python scripts/sync_review_summary.py 按明细归属规则重建汇总行（--dry-run 只打印将写入的行数）；scripts/seed_demo.py 两种数据集在提交前自动重建 |
| 切换方式 | REVIEW_SUMMARY_SOURCE=summary（默认，读汇总表）／detail（直接读评价明细，兼容历史数据）／汇总表为空时自动回退明细；响应字段 review_stats_source 标注 summary / detail / detail_fallback |
| 表就绪后 | 由评价模块按同一表结构写入，本服务不改代码；只需保证 synced_at 与 stat_month 口径一致 |

汇总行同步是幂等的：每次重建先清空该表再按明细归属规则写入，重复执行结果相同。

## 九、目录结构

```
app/
  api/admin/academy/stats.py   两个统计端点（含纯日期 end_date 的全天覆盖判定）
  api/deps.py                  管理员令牌校验与可注入时钟 get_now
  clients/opportunity_client.py 商机模块对接点（mock 与 HTTP 两套实现）
  core/config.py                集中配置（只读环境变量，含 REVIEW_SUMMARY_SOURCE）
  db/                           会话管理与数据模型（含评价汇总表 academy_review_summary）
  domain/metrics.py             七项指标口径的唯一真源
  schemas/academy_stats.py      响应模型（含 review_stats_source）
  services/academy_stats.py     聚合计算（按课程与 overview 同口径汇总）
  services/review_summary.py    评价汇总表读取与幂等重建
migrations/versions/            Alembic 迁移（0001 学院表、0002 评价汇总表）
scripts/
  seed_demo.py                  虚构数据生成（手算集与压测集），提交前重建评价汇总行
  dump_handcheck.py             打印手算集接口输出
  sync_review_summary.py        按明细归属规则重建评价汇总表（--dry-run 只报行数）
  bench_sqlite.py               主路径时延冒烟（内存 SQLite，200 课/2000 报名，末行 RESULT）
  bench_stats.py                单进程并发压测，打印 P50/P95/P99
  bench_workers.py              多进程并发压测（N 个独立单进程 uvicorn + 端口轮询 + PID 核对）
  plot_bench.py                 把压测结果画成图（单进程图与多进程图）
tests/                          接口、手算对照、口径表一致性、边界值、口径推断、鉴权、返修 A–F 用例
docs/checks/ac-states.log       验收标准逐条状态（五列）
docs/checks/bench-console-c8.png 压测终端原始输出截图（AC3 证据）
logs/                           测试与压测原始输出（含 bench-workers/ 每进程启动日志）
```

## 十、数据说明

本仓库内所有数据均为虚构数据：企业名、课程名、学员名、会所名一律使用示意名称，
不含任何真实个人信息、企业信息或客户信息。金额字段一律以「分」为单位的整数存储。
