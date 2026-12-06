# 舞监发令与对讲漏听复盘服务（Stage Manager Cue & Intercom Review Service）

剧场合排用的舞监服务，含两条主线：

1. **发令主线**：每条提示（cue）列出各岗位的口令和**须先就绪的前置岗位**；
   岗位凭稿号报就绪，前置齐备才受理；未发令可改稿，改版后受影响岗位须重报；
   有循环等待直接退回；现行稿全员就绪才发令，每条提示只发一次并留档。
2. **对讲漏听复盘主线**：对一条**已发提示**登记留档各岗位的频道、舞监在各频道的
   发话时段、各岗按键（PTT）时段与日志是否齐全（全部为同一时间轴的整数毫秒）；
   舞监发话与同频道岗位按键重叠的部分算**确定漏听（串话）**，列出受影响岗位、
   时段和抢话者；其余发话时段只有该频道日志齐全才判**可听**，缺档列**待查**；
   可凭一份已保存档案开**交办单**把串话交班组排查（本实现采用
   「确定项先交办、待查项标明」方式）；补录后可另开新单，旧单及其依据永久可查。

数据用 SQLite 持久化（Docker 命名卷），FastAPI 自带 `/docs` 可直接演示完整流程。

## 发令业务规则

1. **稿件结构**：一条提示含多个岗位，每岗位有口令 `command` 和直接前置 `requires`。
2. **循环等待退回**：建稿/改稿时做有向图环检测；有环（含自等待、悬空前置）整体退回，
   不留新版，原稿照用。
3. **凭稿号报就绪**：回报必须带稿号（版本号）。稿号不是现行稿一律拒收——
   **旧稿回报不能算进新版**（409）。
4. **前置门槛**：直接前置岗位未全部按现行稿就绪时，回报暂不受理（409），
   并返回尚在等待的岗位。
5. **未发令可改稿**：每次改稿生成新稿号（v1 → v2 …），历史稿件全部保留。
6. **改版重报范围**：
   - 口令或等待关系被改的岗位必须重报；
   - 新版中**直接或间接等待**这些岗位的岗位，一并重报（反向依赖 BFS 求传递闭包）；
   - 新增岗位无旧就绪，同样列入须重报；
   - 其余岗位保留现行稿就绪状态，也允许主动一并重报（幂等）。
7. **舞监视图**：可查各岗位在等谁，区分直接等待与传递依赖上的未就绪岗位。
8. **发令**：凭稿号发令，稿号须为现行稿且**全员就绪**，否则拒绝（409）；
   每条提示只发一次，发令时把当次口令与等待关系快照留档；发令后封档，不可再改稿/回报。

## 对讲漏听复盘规则

1. **只复盘已发提示**：必须存在发令留档（`firing_records`），否则登记被拒（409）；
   登记中的岗位名必须在当次发令快照的岗位清单内（防错别字、保证与提示对应）。
2. **统一整数毫秒时间轴**：所有时段为 `{"start_ms": int, "end_ms": int}` 半开区间
   `[start, end)`，要求 `0 <= start < end`；乱序、重叠输入由服务端合并后计算。
3. **登记即留档、结论即保存**：每次 `POST .../intercom/archives` 生成一份不可变档案
   （同一提示下 `seq` 递增：1=首次，2 起=补录），原始登记 `payload` 与分析结论
   `analysis` 同库存入；之后任何查询/开单都以这份已保存日志为准，不重新计算。
4. **确定漏听（missed）**：舞监某频道发话窗与**同频道**任一岗位按键窗的交集，
   合并成漏听段；每段给出 `finding_id`、频道、`[start_ms,end_ms)`、
   `affected_positions`（该频道登记在册、本应接收发话的全部岗位）和
   `interrupters`（重叠段内实际按键的**抢话者**及其重叠子段、原按键窗）。
5. **可听（audible）/ 待查（pending）**：从舞监发话窗扣除全部重叠后的余段——
   - 该频道所有岗位 `logs_complete=true`（频道日志齐全）→ 判可听，列出时段与岗位；
   - 任一岗位 `logs_complete=false`（缺档）→ 余段全部列待查，给出缺档岗位与中文原因。
   注意：重叠漏听仅凭已登记的按键时段即可确定，不受日志齐全标记影响；
   日志齐全标记只决定**非重叠余段**能否判定可听。
6. **交办方式（本实现只实现一种：先交办确定项 + 标明待查项）**：
   - 档案至少有 1 段确定漏听才允许开单，否则 409（只有待查时提示先补录另建档案；
     完全无漏听则提示无需开单）；
   - 档案同时含确定漏听与缺档待查时**照常开单**：`handover_groups` 按抢话岗位
     自动分组为「XX班组」交办项（含 finding 编号、频道、累计重叠毫秒），
     `pending` 待查项原样列在单中并置 `pending_marked=true`；
   - 一份档案至多开一张单（重复开单 409）；开单时把档案 `analysis` 深拷贝为
     交办单 `conclusion` 快照，`basis` 指向同一份档案原文——**结论与依据取自同一份
     已保存日志**。
7. **补录另开、旧单可查**：补录 = 再提交一份完整登记生成 `seq+1` 的新档案
   （旧档案不更新、不删除）；凭新档案另开新单。`GET /api/intercom/orders/{id}`
   永远返回该单开单时的结论快照与当时依据档案，补录前后两单可对比核对。

## 技术栈与目录

- FastAPI + Pydantic v2 + SQLAlchemy 2.x + SQLite（单文件，挂载卷持久化）
- pytest + TestClient 关键流程自测（20 个用例）
- 纯区间代数引擎 `app/intercom.py`（无 DB 依赖，可直接单测）

```
app/
  main.py            # 应用入口、统一业务异常处理、OpenAPI 分组
  database.py       # SQLite 引擎/会话，CUE_DB_PATH 可覆盖库路径
  models.py          # cues / drafts / ready_reports / firing_records
                     # + intercom_archives / intercom_orders 六张表
  schemas.py         # 请求响应模型（/docs 中文说明与示例）
  services.py        # 发令领域逻辑：校验、环检测、改版失效集、受理、发令、等待视图
  intercom.py        # 复盘纯分析引擎：区间合并/交集/差集、漏听/可听/待查/交办分组
  review_service.py  # 复盘持久化：档案登记落结论、开单快照、列表详情
  routes.py          # 发令主线 HTTP 路由
  review_routes.py   # 对讲复盘 HTTP 路由（/api/cues/.../intercom、/api/intercom/...）
tests/
  test_flows.py      # 发令主线 13 个关键流程用例
  test_intercom.py   # 复盘 7 个用例：校验/判定/交办/补录新旧单
scripts/
  smoke.sh           # 发令主线真实进程端到端冒烟（端口 8011）
  intercom_demo.sh   # 复盘补录前后交办端到端演示+断言（默认端口 8012，可 START_SERVER=1 自启）
Dockerfile, docker-compose.yml
```

## 启动方式

### Docker Compose（推荐交付方式）

```bash
docker compose up --build
# 服务: http://localhost:8000
# 接口文档（可直接演示）: http://localhost:8000/docs
# 健康检查: http://localhost:8000/health
```

SQLite 文件位于容器内 `/data/stage.db`，由 compose 命名卷 `stage-data` 持久化，
重启/重建容器数据不丢。

### 本地直接运行

```bash
pip install -r requirements.txt
export CUE_DB_PATH=./data/stage.db   # 可选，默认 /data/stage.db
uvicorn app.main:app --reload --port 8000
```

## 接口一览（前缀 /api）

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/api/cues` | 建提示并出初稿（循环等待 400 退回） |
| GET | `/api/cues` | 提示列表与全员就绪概况 |
| GET | `/api/cues/{id}` | 现行稿各岗位口令、等待关系、就绪状态 |
| POST | `/api/cues/{id}/revise` | 改稿出新版本，返回须重报/保留/删除岗位 |
| POST | `/api/cues/{id}/ready` | 岗位凭稿号报就绪（前置齐备才受理） |
| GET | `/api/cues/{id}/waiting` | 舞监查各岗位在等谁（直接+传递） |
| POST | `/api/cues/{id}/fire` | 凭稿号发令（全员就绪、只发一次、快照留档） |
| GET | `/api/cues/{id}/firing` | 查当次口令留档，未发令返回 null |
| POST | `/api/cues/{id}/intercom/archives` | 登记一份复盘档案（频道/发话/按键/日志齐全），即时算结论并保存 |
| GET | `/api/cues/{id}/intercom/archives` | 该提示全部登记档案（首次+历次补录，按序号） |
| GET | `/api/cues/{id}/intercom/archives/latest` | 最新一份档案（补录后即最新） |
| GET | `/api/intercom/archives/{archive_id}` | 查单份档案原文与保存的分析结论（开单依据） |
| POST | `/api/intercom/orders` | 凭档案开交办单（确定项交办 + 待查标明；一档案一单） |
| GET | `/api/intercom/orders?cue_id=` | 交办单列表（可按提示过滤） |
| GET | `/api/intercom/orders/{order_id}` | 交办单详情：结论快照 + 待查项 + 依据档案 |

业务违例统一返回 `4xx` + `{"detail": "中文原因"}`。

## /docs 演示流程（音响口令变更场景）

1. `POST /api/cues` 建「开场提示」：音响（无前置）、灯光（等音响）、幕工（等灯光+音响）。
2. 直接让幕工报就绪 → 409，提示尚在等待灯光、音响。
3. 依次 `POST /ready`：音响 v1 → 灯光 v1 → 幕工 v1，`all_ready=true`。
4. `POST /revise` 把音响口令改为「新音效起」→ 返回三岗位全部 `invalidated`
   （灯光、幕工直接/间接等音响）。
5. 用旧稿号 v1 报就绪 → 409「旧稿回报不能算进新版」。
6. 按 v2 重新报就绪；再 `POST /fire`（带 `"version": 2`）→ 返回口令快照；
   再次发令 → 409；`GET /firing` 可查留档。

请求体示例：

```json
// POST /api/cues
{
  "title": "开场提示",
  "positions": [
    {"position": "音响", "command": "音效起", "requires": []},
    {"position": "灯光", "command": "面光起", "requires": ["音响"]},
    {"position": "幕工", "command": "开幕", "requires": ["灯光", "音响"]}
  ]
}
// POST /api/cues/1/ready
{"position": "音响", "version": 1}
// POST /api/cues/1/fire
{"version": 2}
```

## /docs 演示：对讲漏听复盘（补录前后的交办）

在 http://localhost:8000/docs 找到分组 **「对讲漏听复盘」**，可按下面顺序点选
（也可用 `scripts/intercom_demo.sh` 一键跑同样流程并自动断言）。
时间轴约定：所有毫秒数都是相对同一零点的整数毫秒，区间为半开 `[start_ms, end_ms)`。

**场景**：已发的「开场提示」（岗位：音响、灯光、幕工）复盘。
- `CH1-主控` 为音响、灯光共享频道：舞监 `[10000,20000)` 发话，音响 `[12000,15000)` 按键 →
  重叠 `[12000,15000)` 漏听，受影响岗位 `["音响","灯光"]`，抢话者 `音响`；两岗日志齐全。
- `CH2-灯光专频`：舞监 `[30000,40000)` 发话，灯光 `[32000,34000)` 按键 →
  重叠 `[32000,34000)` 确定漏听；但该岗 `logs_complete=false`，其余两段
  `[30000,32000)`、`[34000,40000)` 列**待查**。
- `CH3-幕工专频`：舞监 `[50000,56000)` 发话、无按键、日志齐全 → 整段**可听**。

### 第 0 步：先有一条已发提示

按上一节流程建「开场提示（复盘演示）」→ 音响/灯光/幕工按依赖顺序 `POST /ready`（version 1）
→ `POST /api/cues/{id}/fire`（`{"version":1}`）。未发令的提示登记复盘会得到 409。

### 第 1 步（补录前）：登记档案 #1

`POST /api/cues/{cid}/intercom/archives`（该接口在 /docs 中自带完整示例，可直接 Try it out）：

```json
{
  "note": "首次登记：CH2 灯光专频日志缺档",
  "channels": [
    {
      "channel": "CH1-主控",
      "sm_windows": [{"start_ms": 10000, "end_ms": 20000}],
      "positions": [
        {"position": "音响", "ptt_windows": [{"start_ms": 12000, "end_ms": 15000}], "logs_complete": true},
        {"position": "灯光", "ptt_windows": [], "logs_complete": true}
      ]
    },
    {
      "channel": "CH2-灯光专频",
      "sm_windows": [{"start_ms": 30000, "end_ms": 40000}],
      "positions": [
        {"position": "灯光", "ptt_windows": [{"start_ms": 32000, "end_ms": 34000}], "logs_complete": false}
      ]
    },
    {
      "channel": "CH3-幕工专频",
      "sm_windows": [{"start_ms": 50000, "end_ms": 56000}],
      "positions": [
        {"position": "幕工", "ptt_windows": [], "logs_complete": true}
      ]
    }
  ]
}
```

响应 `201` 中 `analysis` 即登记时算定并保存的结论：
`counts` 为 `missed_segments=2 / missed_overlap_ms=5000 / audible_segments=3 /
audible_ms=13000 / pending_segments=2 / pending_ms=8000`；
`missed[0]` 为 `M001 CH1-主控 [12000,15000)`、`affected_positions=["音响","灯光"]`、
`interrupters=[{position:"音响", ...}]`；`pending` 两条均带
`missing_positions=["灯光"]`；`handover_groups` 自动分出 `音响班组(G001/M001)`、
`灯光班组(G002/M002)`。记下响应里的 `archive_id`（全新库为 `1`）。

### 第 2 步（补录前交办）：凭档案 #1 开单 #1 —— 确定项先交办、待查标明

`POST /api/intercom/orders`：

```json
{
  "archive_id": 1,
  "assignee": "音响班组、灯光班组",
  "handover_note": "请核对当班按键记录与频道日志，排查串话来源；灯光专频缺档待补。"
}
```

响应 `201`（`order_id=1`，单号如 `JD20261206-A0001`）：
- `pending_marked=true`、`pending_count=2`，`pending` 即两条待查项；
- `conclusion` 是开单时从档案 #1 复制的结论快照，`handover_groups` 是确定交办项；
- `basis` 是同一份档案 #1 的原文 `payload` 与其保存的 `analysis`——**结论和依据同源**；
- 再用同一 `archive_id` 开单 → `409`「已开过交办单……补录后请新建登记档案再另开」。

### 第 3 步（补录）：提交档案 #2，把灯光专频日志补为齐全

再次 `POST /api/cues/{cid}/intercom/archives`，请求体与第 1 步相同，仅两处变化：
`note` 改为 `"补录：CH2 灯光专频缺失日志已补齐并复核（时间轴数据不变）"`，
以及 `CH2-灯光专频` 下灯光的 `"logs_complete": true`。
响应 `archive_id=2, seq=2`：漏听仍是 2 段（重叠是已登记按键事实，不因补录消失），
`pending_segments=0`，CH2 的两段余段进入 `audible`（可听段共 5 段）。

### 第 4 步（补录后交办）：凭档案 #2 另开单 #2

`POST /api/intercom/orders`，body `{"archive_id": 2, ...}` → `201`，
`order_id=2`、`pending_marked=false`、`pending=[]`、`missed_count=2`。

### 第 5 步：核对旧单与旧依据仍可查

- `GET /api/intercom/orders?cue_id={cid}` → 两单摘要，`archive_seq` 分别为 1、2，
  `pending_marked` 分别为 `true`、`false`；
- `GET /api/intercom/orders/1` → 旧单结论快照仍含 `P001/P002` 两条待查，
  `basis.seq=1`、`basis.analysis.pending_segments=2`（补录没有改写旧档案）；
- `GET /api/intercom/orders/2` → `basis.seq=2`、待查为 0；
- `GET /api/intercom/archives/1` 与 `.../archives/2`、
  `GET /api/cues/{cid}/intercom/archives/latest`（指向 #2）均可查。

一键脚本（自启临时服务或对接已运行服务均可）：

```bash
# 方式 A：脚本自启临时 uvicorn（用仓库 .venv），跑完自动关服并断言上述事实
START_SERVER=1 PYTHON=/workspace/.venv/bin/python bash scripts/intercom_demo.sh
# 方式 B：先按「启动方式」起好 8012 服务，再
BASE=http://127.0.0.1:8012 bash scripts/intercom_demo.sh
```

脚本会把每步响应落到 `/tmp/intercom-demo/`，末尾用 SQLite 直查
`intercom_archives / intercom_orders` 两表并做关键断言，输出 `INTERCOM DEMO OK`。

## 自测

```bash
pip install -r requirements-dev.txt
pytest -q                      # 20 个用例：发令主线 13 + 复盘 7

# 发令主线真实进程冒烟（先启动服务到 127.0.0.1:8011，再跑）
CUE_DB_PATH=/tmp/smoke/stage.db uvicorn app.main:app --port 8011 &
bash scripts/smoke.sh

# 对讲复盘补录前后交办端到端演示（可自启临时服务）
START_SERVER=1 PYTHON=.venv/bin/python bash scripts/intercom_demo.sh
```

复盘测试覆盖：未发令拒登记、毫秒时段/频道/岗位校验、重叠漏听与抢话者/受影响岗位、
可听与缺档待查分段、区间合并与多抢话者桥接、部分交办开单与重复开单 409、
无确定漏听拒开、补录新档案另开新单、旧单结论快照与旧依据不变、404 等。

## 已实现 / 已验证 / 待补项

### 已实现

- 稿件建改与环检测：重名、自等待、悬空前置、循环等待全部 400 退回且不落库
- 稿号化就绪回报：旧稿号拒收、前置门槛受理、幂等重报
- 改版失效集：变更岗位 + 反向传递依赖全部须重报，无关岗位保留就绪，删除岗位清理旧回报
- 舞监等待视图：直接等待与传递未就绪分开列出
- 发令封档：现行稿 + 全员就绪校验、每提示一次、口令快照留档、封档后写操作全拒
- **对讲漏听复盘（本次新增）**：
  - 仅已发提示可登记；岗位名校验对齐发令快照；频道重名/同频道岗位重复/时段非法全部 4xx
  - 同一整数毫秒时间轴的半开区间代数：乱序/重叠窗合并、交集、差集
  - 重叠即确定漏听：输出编号、频道、重叠时段、受影响岗位（频道在册全部岗位）、
    抢话者及重叠子段/原按键窗；跨抢话者桥接合并为连续漏听段
  - 余段按频道日志齐全判定可听，缺档全部列待查并附缺档岗位与中文原因
  - 交办方式（实现「确定项先交办 + 待查项标明」）：按抢话岗位自动分组班组；
    无确定漏听拒开；一档案一单；开单结论深拷贝快照、依据指向同一已保存档案
  - 补录只新增 `seq+1` 档案、可另开新单；旧档案/旧单/结论快照/依据永久可查；
    档案与交办单列表、按提示过滤、最新档案、详情接口齐备
- SQLite 六张表持久化（新表由 `create_all` 对旧卷自动增补，沿用 `stage-data` 命名卷）；
  Docker Compose 一键启动；`/docs` 中文接口文档、分组说明与请求示例

### 已验证

- `pytest`：**20 个用例全部通过**（原发令主线 13 个 + 复盘新增 7 个）
- 真实 uvicorn 进程 + 文件 SQLite 端到端：
  - `scripts/intercom_demo.sh` 对补录前后完整流程跑通并断言
    （2 段漏听 / 2 条待查 → 开单 #1 `pending_marked=true`；补录后待查清零 → 开单 #2；
    重复开单 409；旧单快照与旧档案不变；SQLite 六表与两行档案/两单落盘）
  - 按容器等价命令 `uvicorn app.main:app --host 0.0.0.0 --port 8000`
    + `CUE_DB_PATH` 指向 `/data` 式目录复跑同一演示，`demo exit=0`；
    compose healthcheck 所用 urllib 命令对 `/health` 校验通过
  - 原 `scripts/smoke.sh` 在新代码下回归通过（`SMOKE OK`，发令/改版/留档正常）
- 重启 uvicorn 进程打开同一 SQLite 文件后，两单与最新档案仍在（持久化验证）
- `/docs`、`/redoc` 与 `/openapi.json` 均 200，全部 13 个路径、31 个 schema 正常生成，
  新接口请求示例出现在 OpenAPI 组件中

### 待补项 / 已知边界

- 本环境无 Docker CLI / 守护进程（无 docker.sock、无 podman），**镜像未实际构建运行**，
  仅交付 Dockerfile/compose 配置并做了同命令等价验证；在有 Docker 的机器上执行
  `docker compose up --build` 应可直接启动（新表启动时自动建）
- 交办单目前只有 `issued` 状态与查询，未做班组签收/排查结论回填/关闭流转
  （需求只要求实现一种交办方式与留档可查）；后续可加 `POST /orders/{id}/resolve`
- 复盘登记为整份提交（补录即完整新档案），未做单频道/单岗位的局部补录补丁接口
- 单 uvicorn worker 部署（SQLite 单文件写入）；高并发多 worker 需换 WAL/外部数据库
- 未接入认证鉴权，默认信任内网舞监终端；对外暴露需加 API Key/SSO
- 接口时间戳（created_at）用 UTC；复盘业务时间轴是业务方自填的整数毫秒偏移，
  两者不在同一时钟，前端展示需自行处理时区/零点
- 未做分页（排练场景提示与复盘单量有限），列表接口数据量很大时需补分页参数
