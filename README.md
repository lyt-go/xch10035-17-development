# 古树名木保护管理系统

古树保护工程师、巡护技师和养护专员共同管理古树名木保护信息，记录生长监测数据，制定养护方案后按规程编制保护档案。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/routers/archive_workflow.py  档案交割批单/复查/回执/时段接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/archive_workflow.py  归档交割批单领域规则
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 古树登记 | `tree_register` | 古树档案 | 古树编号、树种名称、树龄估算 |
| 生长监测 | `growth_monitor` | 监测记录 | 监测编号、古树编号、新梢长度 |
| 土壤检测 | `soil_test` | 检测记录 | 检测编号、古树编号、有机质含量 |
| 养护方案 | `conserve_plan` | 养护方案 | 方案编号、古树编号、养护类型 |
| 病虫害防治 | `pest_control` | 防治记录 | 防治编号、古树编号、害虫种类 |
| 空洞探测 | `cavity_detect` | 探测记录 | 探测编号、古树编号、探测方法 |
| 修剪记录 | `pruning_record` | 修剪记录 | 修剪编号、古树编号、修剪部位 |
| 支撑加固 | `support_install` | 加固记录 | 加固编号、古树编号、支撑类型 |
| 根系保护 | `root_protect` | 保护记录 | 记录编号、古树编号、根系裸露 |
| 树干测量 | `trunk_measure` | 测量记录 | 测量编号、古树编号、胸径CM |
| 叶片分析 | `leaf_analysis` | 分析记录 | 分析编号、古树编号、叶片含氮 |
| 灌溉记录 | `irrigation_log` | 灌溉记录 | 灌溉编号、古树编号、灌溉方式 |
| 铭牌管理 | `heritage_sign` | 铭牌档案 | 铭牌编号、古树编号、铭牌材质 |
| 光照条件 | `light_condition` | 光照记录 | 记录编号、古树编号、光照强度 |
| 风险评估 | `risk_assess` | 评估记录 | 评估编号、古树编号、倒伏风险 |
| 施肥方案 | `fertilizer_plan` | 施肥记录 | 施肥编号、古树编号、肥料类型 |
| 周边环境 | `surround_env` | 环境记录 | 记录编号、古树编号、硬化面积 |
| 繁殖培育 | `propagation` | 繁殖记录 | 繁殖编号、母树编号、繁殖方式 |
| 应急救护 | `emergency_rescue` | 救护记录 | 救护编号、古树编号、受灾类型 |
| 保护档案 | `archive_report` | 档案记录 | 档案编号、古树编号、档案类型 |

## 档案归档交割批单（多选办理）

保护档案页支持勾选多卷档案，一次性生成**档案归档交割批单**，批单逐行记录「档案编号 + 本卷经办事项所用的养护验收证据」，
按卷独立办理、允许部分失败。领域逻辑在 `backend/app/services/archive_workflow.py`，路由在
`backend/app/routers/archive_workflow.py`（在通用资源路由之前注册，另有 `/api/archive_batches` 等下划线别名）。

核心规则与对应接口：

- **多选批单**：`POST /api/archive-batches`，body `{batch_no?, archivist?, slot_id?, items:[{archive_code, evidence_code}]}`；
  `GET /api/archive-batches`、`GET /api/archive-batches/{ref}`。
- **按卷引用约束**：每卷只能引用与档案同 `古树编号`（自己经办事项）的 `conserve_plan` 验收证据（`验收编号` 如 `YS-A1`）；
  越卷引用、证据不存在、验收未完成、复查退回都会使该卷失败，但不影响同批其他卷。
- **部分失败**：A1/A3 成功即生成唯一归档号（原卷号 `DA-A1` 等）与归档回执 `ARC-RCPT-…`；A2 因 `YS-A2`「复查退回」失败，
  批单状态为「部分失败」。
- **验收复查（养护方案侧按卷办理）**：`POST /api/archive-batches/{batch}/lines/{line}/review`
  或 `POST /api/acceptance-evidences/{id或编号}/review`，结论 `通过`/`退回`，写入 `review_history`；
  失败卷可用 `POST /api/archive-batches/{batch}/lines/{line}/retry` 单独重试。
- **引用互斥**：同一养护验收在任意时刻最多有一份 `引用中`（当前可办理）的批单行；冲突行记为 `引用冲突`，
  所有写操作在 `Store.atomic()` 的单事务内完成。
- **回执快照与幂等重发**：交割回执 `GET /api/archive-receipts[?archive_code=A1]` 冻结当时验收结论/复查状态；
  `POST /api/archive-batches/{ref}/resend` 重发原批次时，已归档卷只回查原回执与原归档号，绝不二次生成；
  同 `batch_no` 重复创建幂等返回原批单。
- **外部档案室接收时段/凭据**：`GET /api/archive-slots`、`GET /api/archive-slots/{id}/audit`、
  `POST /api/archive-slots/{id}/book`（竞争申请登记为 `申请中`）、
  `POST /api/archive-slots/{id}/reconcile`（`return_original` 交回原预约 / `assign_application` 分给申请方）、
  `GET /api/archive-credentials?archive_code=A2` 核对接收凭据。
- **一站式视图**：`GET /api/archive-workspace` 返回 A1–A4 演练卷、证据、批单、回执与时段。

种子数据内置完整演练场景（`app/seed.py`）：A1/A2/A3/A4 四卷分别对应 TREE-0001..TREE-0004 的验收证据
YS-A1..YS-A4（其中 YS-A2 为「复查退回」），周三 14:00 时段 `SLOT-20261209-WED1400`（本周最后一个）
已为 A2 签发原凭据 `JSDJ-20261209-1400-A2`，另有下周一 10:00 备选时段。

命令行可直接跑场景演练（独立临时库，打印两个裁决分支的答案）：

```bash
cd backend
.venv/bin/python scripts/archive_scenario_walkthrough.py return   # 交回 A2：A2 持原凭据、无需重约、A1 原卷号 DA-A1
.venv/bin/python scripts/archive_scenario_walkthrough.py assign   # 分给 A4：A4 获凭据、A2 需改约
```

端到端测试见 `backend/tests/test_archive_batch.py`（24 个用例，覆盖上述全部规则与完整叙述链路）。
前端入口在「保护档案」页：表格首列勾选框 + 页头「多选归档交割」按钮，页面下方为批单列表、
批单详情（按卷复查/重试/重发）、接收时段核对裁决与回执查询面板；「养护方案」页对已验收证据提供「验收复查」按钮。

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。
