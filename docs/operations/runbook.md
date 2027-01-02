# SellerFlow AI 运行手册

本手册对应 2026-12-31 的本地试运行版本，适用于 Windows PowerShell。当前系统只在本机提供内部审核工作台；普通入口只使用内存模拟平台，另可通过显式入口启用不连接真实网络的本地 Shopify 协议模拟器，或连接合法授权的 Shopify 开发测试店；真实连接器尚未完成店铺联调。

## 1. 环境要求

- Python 3.12 至 3.13，已安装 `uv`；
- Node.js 与 npm，用于前端开发和构建；
- 可访问 DeepSeek API 的有效密钥；
- 默认端口：后端 `8000`，前端 `5173`。

项目根目录：`C:\Users\mezhate\Documents\ChatGPT\sellerflow-ai-platform`。

## 2. 首次准备

### 2.1 后端依赖与配置

```powershell
cd C:\Users\mezhate\Documents\ChatGPT\sellerflow-ai-platform
uv sync --frozen
```

在项目根目录创建本地 `.env`（已被 Git 忽略），或在当前终端设置环境变量：

```dotenv
DEEPSEEK_API_KEY=替换为有效密钥
DEEPSEEK_BASE_URL=https://api.deepseek.com
DEEPSEEK_MODEL=deepseek-flash
DEEPSEEK_TIMEOUT_SECONDS=90
SELLERFLOW_DATABASE_PATH=data/sellerflow.db
```

不要把真实密钥写入 README、代码、提交记录、聊天截图或工单。`SELLERFLOW_DATABASE_PATH` 可省略，默认即 `data/sellerflow.db`。

### 2.2 前端依赖

```powershell
cd C:\Users\mezhate\Documents\ChatGPT\sellerflow-ai-platform\frontend
npm install
```

依赖锁定在 `frontend/package-lock.json`。

## 3. 启动与停止

### 3.1 启动后端

```powershell
cd C:\Users\mezhate\Documents\ChatGPT\sellerflow-ai-platform
uv run --frozen uvicorn sellerflow.main:app --reload
```

看到 `Application startup complete` 和 `Uvicorn running on http://127.0.0.1:8000` 表示启动成功。终端窗口需保持打开，按 `Ctrl+C` 停止。

### 3.2 启动前端

另开一个 PowerShell：

```powershell
cd C:\Users\mezhate\Documents\ChatGPT\sellerflow-ai-platform\frontend
$env:VITE_API_PROXY_TARGET = "http://127.0.0.1:8000"
npm run dev
```

默认代理目标已经是 `http://127.0.0.1:8000`，因此正常情况下不需要设置环境变量。若后端改在 `8765` 等其他端口，再设置 `VITE_API_PROXY_TARGET` 后重启前端。

浏览器打开 `http://127.0.0.1:5173`。前端开发服务器保持运行，按 `Ctrl+C` 停止。

## 4. 健康检查与基本验证

### 4.1 后端健康检查

| 地址 | 正常结果 | 含义 |
| --- | --- | --- |
| `http://127.0.0.1:8000/health/live` | `{"status":"ok"}` | 进程可响应 |
| `http://127.0.0.1:8000/health/ready` | `{"status":"ok"}` | 当前版本无外部就绪依赖，可接收请求 |
| `http://127.0.0.1:8000/docs` | Swagger 页面 | 查看和手工调用 API |

PowerShell 检查：

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health/live
Invoke-RestMethod http://127.0.0.1:8000/health/ready
```

### 4.2 查询审核队列

```powershell
Invoke-RestMethod 'http://127.0.0.1:8000/api/v1/listing-drafts?status=needs_review' | ConvertTo-Json -Depth 10
```

状态值：`needs_review`（待审核）、`approved`（已通过）、`returned`（已退回）。不传 `status` 返回全部任务。

队列可以组合搜索和排序，例如查找测试来源、有风险、无缺失且 SKU/商品名含 `alpha` 的待审核任务，按风险数量降序：

```powershell
Invoke-RestMethod 'http://127.0.0.1:8000/api/v1/listing-drafts?status=needs_review&q=alpha&data_source=test&has_risk=true&has_missing_fields=false&sort=risk_desc&limit=20&offset=0'
```

`q` 同时匹配 SKU 和商品名称，不区分大小写；布尔值只接受 `true`/`false`；`priority` 支持 `low`、`normal`、`high`、`urgent`；`overdue=true|false` 只返回逾期或未逾期任务；`sort` 支持 `updated_desc`、`updated_asc`、`risk_desc`、`missing_desc`、`due_asc`、`priority_desc`。`total` 是全部条件过滤后的总数，分页在过滤和排序之后执行。工作台侧栏提供同一组条件、清空按钮和上一页/下一页。

个人紧急任务查询示例：

```powershell
Invoke-RestMethod 'http://127.0.0.1:8000/api/v1/listing-drafts?status=needs_review&priority=urgent&overdue=true&sort=due_asc'
```

`is_overdue` 只由服务端按当前 UTC 时间计算。待审核或已退回任务截止时间早于当前时间为逾期；已批准定稿不再计算逾期。浏览器时间只用于 `datetime-local` 输入和本地显示。

### 4.3 新建任务

在 `http://127.0.0.1:8000/docs` 找到 `POST /api/v1/listing-drafts`，使用 `examples/thermos_bottle.json`，或运行：

```powershell
$body = Get-Content -Raw -Encoding UTF8 -LiteralPath 'examples/thermos_bottle.json'
$response = Invoke-RestMethod -Method Post `
  -Uri 'http://127.0.0.1:8000/api/v1/listing-drafts' `
  -ContentType 'application/json; charset=utf-8' `
  -Body ([System.Text.Encoding]::UTF8.GetBytes($body)) `
  -TimeoutSec 180
$response | Select-Object id, sku, status, current_version
```

正常返回 `status=needs_review`、`current_version=1`、任务 `id` 和完整 `history`。

新建任务还必须明确资料真实来源。工作台默认选择“构造样例”，只用于内部规则验证；选择“真实试用”时必须填写非空试用批次，例如 `2026-12-保温杯试点`。只有取得合法授权、确为真实商品的资料才能选择真实试用。`examples/thermos_bottle.json` 没有来源字段，兼容规则会按构造样例保存，不能用于真实试用指标。API 提交构造样例或测试时 `trial_cohort` 必须省略或为 `null`；客户端不能提交迁移前专用的 `legacy_unclassified`。

指标范围核对：

```powershell
Invoke-RestMethod 'http://127.0.0.1:8000/api/v1/review-metrics/summary'
Invoke-RestMethod 'http://127.0.0.1:8000/api/v1/review-metrics/summary?scope=internal'
Invoke-RestMethod 'http://127.0.0.1:8000/api/v1/review-metrics/summary?scope=all'
```

默认调用只统计 `real_trial`，没有真实任务时返回零样本；响应中的 `recorded_tasks_by_source` 仍显示数据库全部来源数量。`internal` 只见构造样例和测试，`all` 包含历史未分类。不要把内部范围误报率写成真实运营效果。

审核质量趋势与 CSV 导出：

```powershell
$trend = Invoke-RestMethod 'http://127.0.0.1:8000/api/v1/review-metrics/trends?scope=real_trial&bucket=week&from=2027-01-01T00:00:00Z&to=2027-02-01T00:00:00Z&limit=100&offset=0'
$trend | Select-Object scope, bucket, range_start, range_end, total_buckets, has_samples, sample_status
Invoke-WebRequest 'http://127.0.0.1:8000/api/v1/review-metrics/trends/export?scope=real_trial&bucket=day&from=2027-01-01T00:00:00Z&to=2027-02-01T00:00:00Z' -OutFile 'sellerflow-review-quality-trends.csv'
```

`from` 含边界、`to` 不含边界，无时区时间按 UTC 解释；`scope` 默认为 `real_trial`，`bucket` 默认为 `day`。日桶从 UTC 00:00 开始，周桶从周一 00:00 UTC 开始。查询跨度最多 730 天，分页 `limit` 为 1 至 100、`offset` 为 0 至 10,000；分页不改变顶层范围样本状态。导出始终返回完整范围，最多 366 桶，超出时返回 422 并要求缩小范围。无样本桶显示 `sample_status=no_samples`，平均周期、平均改动字段数和误报率为 `null`，CSV 中对应为空单元格。导出文件带 UTF-8 BOM 和中文表头，公式前缀已防护；响应、CSV 和错误信息不包含商品原文、提示词、完整反馈理由或凭据。当前统一审计没有通用追加入口，查询与导出不会产生新的审计记录。

浏览器验证审核洞察：打开 `http://127.0.0.1:5173`，在顶部进入“审核洞察”。首次加载应默认选择“真实试用”、UTC 日桶和最近 30 个完整 UTC 日；没有样本时页面显示“当前查询范围没有可用样本”，平均值与误报率显示 `—`，不能把空数据当成 `0%` 误报率、零耗时或趋势改善。依次切换“内部样例与测试”“全部来源”以及日桶/周桶并应用，确认请求使用所选来源、半开 UTC 范围和周一 00:00 UTC 周界；空日期、结束不晚于开始或超过 730 天时应显示中文校验错误且不重新查询。准备超过一页的趋势桶后验证“上一页/下一页”，再点击“导出 CSV”：下载应使用当前已应用的完整范围而不是单页偏移，文件名只保留安全 ASCII `.csv` 名称，打开后应有 UTF-8 BOM、中文表头且公式起始单元格已转义。管理员还可在页面校验 1 至 10080 分钟的即将到期窗口和 1 至 43200 分钟的升级阈值，触发幂等扫描并刷新自己的提醒；管理员和审核员可把自己的未读提醒标为已读，`operator` 与 `auditor` 只能查看且不出现扫描或已读按钮。验证时不要填入真实商品资料、模型密钥、店铺凭据、Cookie 或 Authorization。

### 4.4 人工审核操作

- 查看任务：`GET /api/v1/listing-drafts/{task_id}`；
- 查看多轮版本：`GET /api/v1/listing-drafts/{task_id}/versions` 返回全部不可变版本和每版关联事件；`GET /api/v1/listing-drafts/{task_id}/versions/{version}` 读取指定版本用于字段对照。历史 GET 接口只读；需恢复时使用下面的独立动作追加新版本。
- 恢复历史版本为新稿：`POST /api/v1/listing-drafts/{task_id}/versions/{version}/restore`，提交至少两个字符的 `reason`。仅待审核任务可恢复，来源不能是当前版本；服务追加下一版、重新运行当前规则并记录来源版本/原因/操作人，不覆盖旧稿。已批准或已退回任务需先走各自允许流程，且已批准定稿不能直接恢复。
- 负责人分配：`PUT /api/v1/listing-drafts/{task_id}/assignment`，提交 `assignee_user_id`（`null` 表示取消）和可选说明。管理员可分配/改派/取消，审核员只能认领自己或释放自己；队列 `assignment=mine|unassigned` 可筛“我的待办/未分配”。操作写入审核事件和统一审计。
- 任务计划：`PATCH /api/v1/listing-drafts/{task_id}/plan`，可提交 `priority`（`low/normal/high/urgent`）和/或 `due_at`（必须带时区且晚于当前时间）。提交 `due_at: null` 取消截止。仅待审核或已退回任务可调整，已批准定稿返回 409；值未变化返回 409。成功响应保持原审核状态和草稿版本，追加 `plan_updated` 事件，并在统一审计保存可信操作人、时间、旧值和新值。
- 保存修改：`PATCH /api/v1/listing-drafts/{task_id}`，提交 `editor_name` 和完整 `draft`；
- 通过或退回：`POST /api/v1/listing-drafts/{task_id}/review`，提交 `action`（`approve`/`return`）、`reviewer_name`、`comment`。退回时 `comment` 必填。
- 重新打开退回任务：`POST /api/v1/listing-drafts/{task_id}/reopen`，提交至少两个字符的 `reason`。只有 `returned` 状态可重开；任务回到待审核队列，当前版本不变，原退回意见仍保留，操作人来自认证会话。
- 下载已批准定稿：`GET /api/v1/listing-drafts/{task_id}/export?format=json`，将 `format` 改为 `csv` 可下载表格版。只有 `approved` 且当前版本等于定稿版本时成功；文件只含页面内容和必要审核元数据，不含供应商原文或内部历史。CSV 以 UTF-8 BOM 打开并已转义公式起始字符。
- 批量下载定稿：`POST /api/v1/listing-drafts/batch-export`，提交 `task_ids`（1 至 100 个且不重复）和 `export_format`（`csv` 或 `json`）。工作台在“已通过”队列提供跨页勾选和批量按钮；任一任务不存在或未批准时整批拒绝，不生成缺少商品的半份文件。
- 商品资料更新派生：在任意状态任务详情点击“用更新商品资料派生任务”，至少修改商品名称或商品原文中的一项，填写至少两个字符的原因，可选填写新 SKU；也可调用 `POST /api/v1/listing-drafts/{task_id}/source-revisions`。服务端继承目标站点、数据来源和试用批次，重新生成并保存新的待审核任务，原任务完全不变；新任务详情顶部显示来源任务与版本并可跳回。名称和原文都未变化、超长或非法输入返回 422；模型失败返回 502/503 且不创建任务。生成期间按钮会禁用，若页面提示失败需先修正再提交；接口没有幂等键，不要并发重复提交同一份资料。
- 规则准确性反馈：`POST /api/v1/listing-drafts/{task_id}/feedback/issues`，填写当前问题的 `issue_id`、`classification`（`confirmed` 或 `false_positive`）和具体说明。它不解除阻断门禁。
- 疑似漏报：`POST /api/v1/listing-drafts/{task_id}/feedback/missed`，填写问题类别、所在位置、必要的原文片段和理由。已关闭任务也可提交，便于复盘真实决定。

推荐优先通过 `http://127.0.0.1:5173` 的“审核工作台 → 试用反馈与规则质量”操作。反馈只会追加到当前任务版本；误报、有效问题和漏报进入指标时分别计数，漏报在复核前仅视为线索。

### 4.5 本地账号密码修改与管理员重置

- 本人改密：登录后点击右上角“修改密码”，填写当前密码、新密码和确认值。新密码至少 12 位、不能全为空白且不能与当前密码相同；`POST /api/v1/auth/change-password` 成功后本人全部会话和当前 Cookie 均失效，页面回到登录页并提示使用新密码重新登录。
- 管理员重置：打开“账号管理”的“管理员重置密码”，选择其他本地账号并填写新密码和至少两个字符的原因，或点击账号行的“重置密码”。`POST /api/v1/auth/users/{user_id}/reset-password` 会撤销目标全部会话并清除目标失败锁定；目标角色和启停状态不变，停用账号重置后仍不能登录。
- 管理员不能通过重置入口修改自己，也不能借改密绕过当前密码校验；管理员本人使用右上角“修改密码”。最后一名启用管理员仍受停用/降级保护。
- `password_changed` 与 `password_reset` 进入统一认证审计且只记录可信操作人、目标账号、原因及会话/锁定处理说明；不要在任何原因或截图中填写密码、哈希或会话令牌。

### 4.6 审核 SLA 站内提醒

管理员登录并取得当前会话的 CSRF 令牌后，可手工触发一次幂等扫描：

```powershell
$body = @{ upcoming_minutes = 1440; escalation_minutes = 1440 } | ConvertTo-Json
Invoke-RestMethod -Method Post `
  -Uri 'http://127.0.0.1:8000/api/v1/review-sla/scan' `
  -Headers @{ 'X-CSRF-Token' = $csrf } `
  -ContentType 'application/json; charset=utf-8' `
  -Body $body
```

`upcoming_minutes` 默认 1440，允许 1 至 10080；`escalation_minutes` 默认 1440，允许 1 至 43200。扫描只处理 `needs_review` 和 `returned` 且存在截止时间的任务：服务端当前 UTC 时间落在 `[due_at, due_at + upcoming_minutes]` 时生成 `upcoming`；`due_at` 已过但逾期不足升级阈值时生成 `overdue`；逾期时间大于等于升级阈值时生成 `escalated`。恰好到期仍归即将到期，恰好达到升级阈值即升级，每个任务一次扫描最多命中一个阶段。

普通提醒优先发给任务负责人，前提是负责人账号仍启用且角色为管理员或审核员；负责人缺失、停用或角色不符时发给全部启用管理员。升级提醒合并合规负责人与全部启用管理员并去重；没有任何可用管理员时回退扫描操作人。未启用认证的本地模式直接发给扫描操作人。

重复调用扫描保持幂等，幂等键来自任务编号、提醒类型、截止时间和接收人编号的 SHA-256；修改任务截止时间后，新截止时间会形成新提醒周期，旧提醒仍保留。扫描只追加站内提醒，不改变审核状态、负责人、优先级、截止时间或草稿版本；它也不会发送邮件、短信或调用外部平台。

当前用户查询自己的提醒，只支持分页和未读过滤：

```powershell
Invoke-RestMethod 'http://127.0.0.1:8000/api/v1/review-sla/notifications?unread_only=true&limit=20&offset=0'
```

响应中的 `items` 只包含当前登录用户的提醒，`total` 是当前过滤结果总数，`unread_count` 是当前用户全部未读数，`limit` 允许 1 至 100，`offset` 不得为负。接收人通过以下接口幂等标记已读：

```powershell
Invoke-RestMethod -Method Post `
  -Uri 'http://127.0.0.1:8000/api/v1/review-sla/notifications/1/read' `
  -Headers @{ 'X-CSRF-Token' = $csrf }
```

重复标记同一提醒不会覆盖首次 `read_at`；提醒不存在或不属于当前用户时统一返回 404，不泄露其他接收人的归属。提醒和统一审计只保存固定模板中的 SKU、UTC 截止时间和提醒阶段，不得写入商品名称、商品原文、提示词正文、完整请求体、密钥或完整请求头。

### 4.7 库存健康与补货待办只读查询

库存中心页面通过 `GET /api/v1/inventory-health` 读取当前 sandbox 规则基线、全量摘要和补货待办。手工验证：

```powershell
$health = Invoke-RestMethod 'http://127.0.0.1:8000/api/v1/inventory-health?limit=20&offset=0'
$health | Select-Object rule_enabled, threshold, total, limit, offset
$health.summary
Invoke-RestMethod 'http://127.0.0.1:8000/api/v1/inventory-health?issue_filter=zero_stock&limit=20&offset=0'
```

`issue_filter` 只接受 `zero_stock`、`low_stock`、`unreported_inventory`、`inventory_rule_paused`、`manual_paused`；不传时返回全部记录。`limit` 为 1 至 100，默认 20；`offset` 不得为负。清单按 `updated_at DESC, id DESC` 排序，`total` 是当前问题筛选结果总数。

`summary` 始终统计全部执行任务，不随问题筛选或分页改变：`total_executions` 是执行任务总数；`reported_inventory` 和 `unreported_inventory` 分别统计库存已上报和未上报；`zero_stock` 统计库存等于 0；`active_stock_total` 只累加可售且已上报的库存；`at_or_below_threshold` 统计库存不高于当前阈值的全部已上报记录；`inventory_rule_paused` 和 `manual_paused` 分别统计处于暂停状态且暂停来源为库存规则或非库存规则的任务。

问题标签可以叠加：库存为空标 `unreported_inventory`；库存为 0 标 `zero_stock`；库存不高于当前阈值标 `low_stock`，规则停用后仍保留该标签；已暂停且 `paused_by_inventory=true` 标 `inventory_rule_paused`，其余已暂停任务标 `manual_paused`。规则表不存在或尚无版本时，接口只在响应中使用 `rule_enabled=true`、`threshold=0` 作为只读默认值。旧 SQLite 执行表缺少 `inventory_quantity` 时按未上报处理，缺少 `paused_by_inventory` 时按 `false` 处理。

该接口只用只读连接读取数据，不调用真实 ERP/仓库或平台写入，不修改执行任务和规则版本。读取空数据库不会创建 `platform_executions`、`inventory_rule_versions` 或其他表，也不会补写默认规则版本。响应只含健康计算和页面展示所需的公开字段，不返回操作人、幂等键、错误正文、动作、审计事件或数据库配置。

## 5. 自动化检查与构建

### 5.1 后端

```powershell
cd C:\Users\mezhate\Documents\ChatGPT\sellerflow-ai-platform
uv run --no-sync ruff format --check .
uv run --no-sync ruff check .
uv run --no-sync pyright
uv run --no-sync pytest -q
```

截至本手册更新时，后端应得到 Ruff 通过、Pyright `0 errors`、pytest `309 passed, 2 skipped`；其中 2 项 PostgreSQL 集成测试在未提供独立测试库时按设计跳过。使用独立隔离 PostgreSQL 测试库时，两项集成测试应全部通过，包括 Alembic 空库升级到 `20261231_0013`、库存同步幂等闭环、密码重置与会话/锁定处理、完整业务以及降级/再升级。

### 5.2 前端

```powershell
cd C:\Users\mezhate\Documents\ChatGPT\sellerflow-ai-platform\frontend
npm run typecheck
npm test -- --run
npm run build
```

截至本手册更新时，前端应得到 TypeScript 通过、Vitest `151 passed`、Vite 生产构建成功。`frontend/dist/` 为可重新生成的构建产物，当前已被 Git 忽略。

## 6. 数据位置、备份与恢复

- 未配置 `SELLERFLOW_DATABASE_URL` 时使用兜底数据库 `data/sellerflow.db`，整个 `data/` 目录已被 Git 忽略；配置 PostgreSQL 后审核反馈与其他领域数据写入同一数据库，并须先执行新的 Alembic migration。
- Alembic `20261231_0008` 为 `listing_tasks` 增加 `priority`（默认 `normal`）与可空 `due_at`，并扩展 `plan_updated` 事件类型。按当前开发期约定，旧任务直接使用普通优先级和无截止时间，不进行复杂历史回填；部署新代码前执行 `uv run alembic upgrade head`。
- Alembic `20261231_0010` 为 `auth_login_attempts` 增加可空规范化用户名字段与索引。旧限流摘要由用户名和来源不可逆生成, 无法归属到目标账号, 因此升级时会清空这类 15 分钟短期锁定记录；账号、角色、会话和认证审计不被删除。
- Alembic `20261231_0011` 新增独立追加表 `review_sla_notifications` 及接收人/任务索引。迁移不回填、不改写任务、版本、事件或认证数据；降级只删除该提醒表，既有审核数据不受影响。部署新代码前执行 `uv run alembic upgrade head`，服务就绪检查要求数据库位于该 head。
- Alembic `20261231_0012` 增加 `inventory_sync_runs`、`inventory_sync_items` 和 `inventory_sync_events` 三张同步运行表及索引，不修改既有库存观察、规则版本或平台执行记录。
- Alembic `20261231_0013` 为 `inventory_sync_runs` 增加可空 `retry_of_run_id` 自引用外键及索引，用于保留失败同步运行的重试谱系；升级不改写既有运行、逐项结果或不可变事件，降级只移除该索引、外键和列。升级后 `/health/ready` 才接受当前 `20261231_0013` schema 版本；部署前先停止写入并备份，再执行 `uv run alembic upgrade head`。
- 备份前先停止后端，确保没有写入。建议用带日期的文件名：

```powershell
New-Item -ItemType Directory -Force -Path backups | Out-Null
Copy-Item -LiteralPath 'data\sellerflow.db' -Destination 'backups\sellerflow-20261230.db'
```

- 恢复时先停止后端，再复制备份回 `data\sellerflow.db`，确认目标路径后启动后端并查询任务验证。
- 本地备份目录不是生产备份方案；不要提交包含真实商品、审核人姓名或业务数据的数据库文件。
- 不要手工修改正在被服务使用的 SQLite 表来绕过审核流程。需要修正内容时创建新任务并保留原历史。

## 6.1 平台执行沙箱与 Shopify 协议入口验证

普通入口 `sellerflow.main:app` 只装配 `sandbox` 模拟平台，不读取 `SHOPIFY_*` 配置。先按下面的 sandbox 路径验证本地执行链路，再在工作台把一条审核任务“通过”，然后打开 `http://127.0.0.1:8000/docs`：

浏览器验证路径：打开 `http://127.0.0.1:5173`，在顶部进入“平台执行中心”。普通入口的“提交目标平台”默认选择“模拟平台”，Shopify 选项显示“未启用”且不可选；选择已批准草稿并点击“提交到模拟平台”。页面会显示 `SANDBOX · 模拟平台`、外部编号和当前状态；处于可售时可暂停，暂停后可恢复，处于待对账时必须点击“读回平台结果并核账”。下方可查看每次幂等动作和审计时间线。单份提交的幂等键按平台与草稿隔离，切换平台不会复用另一平台的键；同一平台网络失败后继续重试会复用原键。

能力核对接口为 `GET /api/v1/executions/platforms`，只返回 `sandbox` 与 `shopify` 的 `available` 布尔值，不返回店铺域名、令牌、Secret、URL 或适配器配置。普通入口应看到 `sandbox: true`、`shopify: false`。

执行任务查询支持服务端平台与状态筛选，例如：

```text
GET /api/v1/executions?platform=shopify&status=reconciling&limit=20&offset=0
```

`platform` 可选 `sandbox` 或 `shopify`，`status` 可选 `submitting`、`active`、`pausing`、`paused`、`resuming`、`reconciling` 或 `failed`；`total` 是过滤后的总数，`limit` 为 1 至 100，`offset` 为 0 至 10,000。非法平台、状态、空筛选值或越界分页返回 422。普通入口即使没有启用 Shopify 连接器，也可用 `platform=shopify` 查询重启前留下的历史 Shopify 执行；未启用连接器只会阻止新的 Shopify 动作，不影响只读历史查询。页面上的“全部平台”“模拟平台执行记录”“Shopify 执行记录”与状态筛选使用同一接口，“失败”“待对账”“已暂停”“可售”用于快捷定位；每页 20 条并显示过滤后的页码。

页面会在提交前核对全部平台、全部状态的执行记录，核对尚未完成或失败时提交按钮保持锁定；这一步可能发出多次每页 100 条的只读查询，用于在分页和筛选之外仍能阻止重复创建平台任务。单份或批量操作成功后，页面会按当前筛选重新查询；若筛选不再匹配，刚操作的记录会从当前页移出。

批量提交路径：在“批量提交已批准定稿到 sandbox”区域勾选多份草稿。候选列表只显示已批准且没有提交中、可售、暂停、处理或待对账执行任务的草稿；明确失败的旧执行允许重新发起。点击“批量提交到模拟平台”后每五份并发处理，逐项显示等待、提交中、成功或失败。需要中止时点击“停止后续批次”，已发出的当前小批次会全部完成，随后只对失败或未处理项显示“重试/继续未完成”；成功项不会再次调用接口。网络未确认项继续时复用原幂等键，后端明确拒绝后的新尝试会使用新键，待对账项必须先在执行任务列表中人工对账。

明确失败重试路径：在单条执行任务详情中出现“重试失败的提交/暂停/恢复动作”时，先确认平台已明确拒绝且没有产生副作用，再填写至少 2 个字符的原因并点击对应重试按钮。新尝试留在原执行编号，原失败动作与新的 `retry_requested` 审计同时保留；网络异常后再次点击会复用同一幂等键。如果平台再次明确拒绝，页面保留原因且仍可修复后重试；成功后重试入口消失并显示最新外部状态。处于待对账的未知结果没有直接重试按钮，必须先点击“读回平台结果并核账”。如果同一定稿已经创建了另一条有效执行，旧失败任务的重试会被拒绝，不能创建重复商品。

1. `POST /api/v1/executions/listings`，提交 `listing_task_id`、`platform: sandbox`、唯一的 `idempotency_key`、`actor`；应进入 `active` 并返回 `sandbox-` 外部编号。
2. 相同幂等键重复提交返回同一执行编号，不产生第二次模拟平台效果。
3. `POST /api/v1/executions/{id}/pause` 应经过 `pausing` 后确认 `paused`；`resume` 恢复 `active`。
4. 平台响应未知时任务进入 `reconciling`，必须调用 `POST /api/v1/executions/{id}/reconcile` 读回状态，不能盲目重发写命令。
5. `GET /api/v1/executions/{id}` 可查看每个动作的幂等键、结果和完整审计事件。
6. 明确失败的动作通过 `POST /api/v1/executions/{id}/retry` 提交 `idempotency_key`、`actor` 和 `reason`；应返回原执行编号、追加的新动作和 `retryable_action: null` 或下一次可重试结论。未知状态调用该接口应返回 409，不能绕过对账。

库存规则演练：在平台执行中心选中可售商品，将模拟库存填为 `0` 并点击“上报库存并执行规则”，任务应由“库存规则引擎”自动暂停并显示“由库存规则暂停”；再填正数补货，任务应自动恢复 active。若先人工点击暂停，再上报正数库存，任务必须保持 paused。相同库存幂等键重复请求不会重复产生平台效果。

批量演练：展开“批量导入 ERP / 仓库库存清单”，每行输入 `SKU,数量`（例如 `BTL-EXEC-001,0`）并导入。页面会逐项显示自动暂停、自动恢复、无需动作或已跳过及原因；未知 SKU 和有多个有效执行任务的 SKU 不会被操作。

模拟平台商品保存在进程内存，重启后端后外部模拟商品消失；数据库中的执行记录和审计仍保留，此时对账会确认“平台不存在”并把任务标记失败。这是 sandbox 的已知限制。

### 本地 Shopify 协议模拟（无需真实 Shopify 凭据）

只验证 Shopify 协议映射、幂等、对账和审计闭环时，使用独立的本地模拟入口：

```powershell
uv run --frozen uvicorn sellerflow.main:create_shopify_simulator_app --factory --reload
```

该入口不读取进程环境或 `.env` 中的 `SHOPIFY_*`，也不需要真实店铺、访问令牌、Client ID 或 Client Secret；它仍使用真实 `ShopifyPlatformAdapter` 生成 Admin GraphQL 请求，但传输层只访问当前进程内存，不打开真实网络连接。启动后 `GET /api/v1/executions/platforms` 应返回 `shopify: true`；刷新平台执行中心后，可选择“Shopify 开发测试店”提交已批准草稿，并继续执行暂停、恢复、幂等重放和读回对账。该页签只是复用既有平台标识，在本入口下操作的是本地协议模拟器。入口默认开启认证，新数据库首次启动前需按 README 创建本地账号，例如执行 `uv run python -m sellerflow.auth.cli create-user --username simulator-admin --display-name "模拟管理员" --role admin`，密码由隐藏输入读取。

模拟器只保留商品编号、确定性 handle 和状态，不保存草稿正文、商品原文、审核意见、反馈理由、Cookie 或 Authorization；默认不记录请求。内存商品会在后端重启后清空，此时数据库中的执行记录仍在，对账会按平台不存在处理。响应丢失和顶层 GraphQL 错误只能通过测试中的 Python 模拟器实例注入，不提供 HTTP 故障控制入口。本地入口同时装配 `LocalListingGenerator`，只从受支持的结构化商品字段组装英文审核骨架和可核对依据，不调用 DeepSeek、不读取模型或 Shopify 凭据，也不代表真实模型质量；新建草稿仍须人工审核批准后才能提交模拟器。普通入口和真实开发测试店入口仍按原方式读取 DeepSeek 配置。

该入口不是真实 Shopify 测试店联调，也不证明第三方授权、实际限流或生产能力；不要为了本地演练创建真实店铺或填写真实 Shopify 凭据。

### 真实 Shopify 开发测试店入口

需要连接已取得合法授权的真实开发测试店时，才能使用环境配置入口：

```powershell
uv run --frozen uvicorn sellerflow.main:create_shopify_dev_app --factory --reload
```

启用前在本地 `.env` 或当前进程环境中配置 `SHOPIFY_SHOP`，并从以下两种授权方式中只选一种：

- 直连：`SHOPIFY_ADMIN_ACCESS_TOKEN`；
- Client Credentials：`SHOPIFY_CLIENT_ID` 与 `SHOPIFY_CLIENT_SECRET`。

`SHOPIFY_SHOP` 只接受裸子域或单层 `*.myshopify.com`；`SHOPIFY_TIMEOUT_SECONDS` 可选，默认 30 秒且只接受 0 到 300 的正数。配置不完整、域名非法或两种授权同时出现时，开发入口会在创建应用时失败。普通入口没有装配 Shopify 适配器时，以 `platform: shopify` 提交会返回固定 503，并且不会创建本地执行任务；进程重启后历史 Shopify 执行仍可只读查询，但新动作同样需要重新启用显式入口。

真实开发测试店入口启动后，`GET /api/v1/executions/platforms` 也应返回 `shopify: true`。刷新平台执行中心后，“Shopify 开发测试店”可作为单份提交目标选择，提交请求会显式携带 `platform: shopify`；页面和接口都不提供凭据查看或配置入口。该选择只用于显式装配的真实开发测试店，不代表已完成真实店铺联调或生产能力。批量提交区域继续固定使用 sandbox。

只能使用已取得合法授权、专门用于联调的 Shopify 开发测试店。访问令牌、Client Secret、Cookie、Authorization、数据库 URL 和完整请求体不得写入命令、终端截图、日志、审计、问题单或提交；验证配置时只检查变量是否已设置，不打印变量值。

该连接器固定请求 HTTPS Admin GraphQL `2026-10`，只发送已批准草稿的 SKU、标题、卖点、描述、搜索词和结构化属性，不发送商品原文、事实依据、审核意见、反馈理由或内部字段。创建使用确定性 handle `sellerflow-{execution_id}`；暂停和恢复通过商品 `DRAFT`/`ACTIVE` 状态更新。商品为 `ACTIVE` 只表示 Shopify 商品状态，不表示已发布到全部销售渠道。

响应未知时执行任务进入 `reconciling`，必须使用原执行编号调用 `/reconcile` 读回，不得重新提交。Client Credentials 短期令牌只在进程内缓存；写请求遇到 401 时只清除缓存，不会自动重放，需由运营确认后发起下一次人工动作。第三方错误正文会被替换为固定中文提示。

连接器会在当前进程内记录 Shopify 返回的 GraphQL 配额成本，并在下一次出站前按恢复速率保守检查余额；429/503 响应中的 `Retry-After` 会转为最长 300 秒的本地冷却。冷却或预算不足时接口返回固定“限流/配额不足”明确失败，不自动重试，也不会把等待时间或第三方原文写入响应、CSV、审计和日志。重启进程会清空这些内存状态，多实例之间不共享预算，因此仍以 Shopify 实际限流响应为准。

## 6.2 库存规则只读批量预演验证

在调整可能暂停或恢复任务前，可先通过 `POST /api/v1/inventory-rules/sandbox-low-stock-pause/preview` 模拟候选参数，或在后端 `/docs` 调用“只读预演候选库存规则对批量 SKU 的影响”。启用认证时使用管理员会话并携带当前 CSRF 令牌；匿名请求返回 401，其他角色或无 CSRF 返回 403。

请求最多包含 500 条库存输入，阈值取 0 至 1,000,000，数量取 0 至 10,000,000，SKU 长度为 1 至 100 且不得含控制字符。示例：

```json
{
  "enabled": true,
  "threshold": 5,
  "items": [
    {"sku": "BTL-EXEC-001", "quantity": 0},
    {"sku": "BTL-EXEC-002", "quantity": 10}
  ]
}
```

1. 可售任务在数量不高于阈值时返回 `would_pause` 和 `projected_status: paused`；高于阈值时返回 `unchanged`。
2. 此前由库存规则暂停的任务在补货高于阈值时返回 `would_resume`；人工暂停保持 `unchanged`，不得据此自动恢复。
3. 未知 SKU、同一请求内重复 SKU、有多个 `active` 或 `paused` 执行任务的 SKU，以及其他状态的任务返回 `skipped`；重复 SKU 的整组输入都会跳过。
4. 响应必须固定包含 `read_only: true`。调用前后规则当前配置、库存观察、执行任务、动作和事件均不得新增或变化，平台 `effect_count` 与外部状态也不得变化。
5. 空清单、超过 500 条、阈值或数量越界、空白或超长 SKU、含换行/制表符/空字节/DEL 的 SKU，以及未知字段均返回 422。错误响应只含固定中文说明和安全定位，不得回显未知字段名或误填的数据库 URL、Authorization、DeepSeek 密钥等输入值。

预演不会写入审计事件，因此验证无副作用时应比较调用前后的业务状态，而不是寻找新的审计记录。它只模拟当前 sandbox 执行快照，不能证明真实 ERP 或仓库同步已经接入，也不能作为 M3-05 已完成证据。

## 6.3 库存同步运行基础设施验证

当前 `create_app()` 默认不注入库存源适配器，也没有可用环境变量启用真实 ERP/仓库连接。POST 发起同步前应确认这一点：默认实例调用 `POST /api/v1/inventory-sync/runs` 应返回中文 503，且 `GET /api/v1/inventory-sync/runs` 不新增运行记录，原幂等键可在未来注入适配器后继续使用。

自动化测试通过显式注入可控适配器验证完整闭环：

1. 合法 `source` 配合含点、下划线或冒号的合法幂等键发起同步；响应返回运行编号、状态、逐项统计和规则结果。相同幂等键、来源和操作人重放应返回同一运行编号，适配器只调用一次；修改来源或操作人应返回 409。
2. 零库存使 sandbox 执行任务自动暂停并标记“由库存规则暂停”；补货只恢复该来源的暂停。人工暂停的任务补货后仍保持暂停。
3. 缺失或带非法字符的 `source`、`idempotency_key`，以及带控制字符的操作人返回 422；不创建运行，也不调用适配器。认证开启时，请求中的操作人会被可信账号身份覆盖。
4. 库存快照超过 500 条或适配器异常时，整次运行记为失败且不应用规则；响应、SQLite 原始文件和统一审计不得包含注入测试中的数据库 URL、Authorization、DeepSeek 密钥或原始异常文本。
5. 单项非法、重复 SKU、未知 SKU 和归属不唯一 SKU 逐项记录失败或跳过，其他合法 SKU 继续处理；最终状态为 `completed`、`partial_failed` 或 `failed`，结果可在列表和详情接口读取。
6. 统一审计按 `domain=inventory` 查询时应显示“库存同步运行”及固定摘要；搜索来源标识或幂等键不应命中，原始快照不进入审计详情。
7. 对 `failed` 或 `partial_failed` 运行调用 `POST /api/v1/inventory-sync/runs/{run_id}/retry`，提交新的 `idempotency_key`、`actor` 和至少两个非空白字符的 `reason`；应返回一条新运行，且 `retry_of_run_id` 指向原运行。原运行状态、逐项结果和事件不得变化；新运行继承原 `source`，并重新拉取完整库存快照。相同编号、原运行和可信操作人重放返回同一新运行，不再次调用适配器。
8. 对 `completed`、`pending` 或 `running` 运行发起重试应返回 409；原运行不存在返回 404；缺少适配器返回 503 且不消耗重试幂等键。重试编号跨原运行、操作人或普通同步请求复用返回 409，非法编号、操作人、原因或额外 `source` 字段返回 422。
9. 重试审计按 `domain=inventory&event_type=inventory_sync_retry_requested` 查询，应只显示固定摘要“库存同步受控重试”；原因、来源标识、幂等键、底层异常和完整快照不得出现在响应、数据库或审计中。

这些验证只证明协议、持久化、幂等和脱敏边界，不代表真实 ERP/仓库已经接入。M3-05、真实账号授权、接口字段映射和生产库存同步仍需在取得真实系统资料后单独实现和验证。

## 6.4 季节性暂停/恢复规则验证

季节窗口接口只提供手动触发，不会在开始或结束时间自动运行；当前没有后台调度器、定时队列或自动补偿任务。联调时先通过现有流程准备至少一条 `active` 和一条 `paused` sandbox 执行任务，再用带时区的 UTC 窗口手动调用 `POST /api/v1/executions/seasonal/apply`。示例中的执行编号必须替换为本机真实返回值：

```powershell
$seasonal = @{
  schedule_key = 'summer-sale-2027'
  starts_at = '2027-05-01T00:00:00Z'
  ends_at = '2027-09-01T00:00:00Z'
  execution_ids = @($execution_id)
  actor = '季节运营'
} | ConvertTo-Json

Invoke-RestMethod -Method Post `
  -Uri 'http://127.0.0.1:8000/api/v1/executions/seasonal/apply' `
  -ContentType 'application/json' `
  -Body $seasonal
```

启用认证时还必须使用已登录运营角色的会话并携带 `X-CSRF-Token`；客户端提交的 `actor` 会被可信账号身份覆盖。验证点如下：

1. `starts_at` 之前调用返回 `before_start` 和 `unchanged`，不增加平台效果。
2. 窗口内调用只暂停 `active` 商品；相同计划编号、UTC 窗口和任务再次调用返回 `unchanged`，不会重复暂停。
3. 窗口结束后只恢复由当前计划成功暂停的商品；人工暂停、库存规则暂停和其他季节计划暂停保持不变。
4. 季节暂停后若库存规则启用且库存仍低于或等于阈值，窗口结束调用保持 `unchanged` 且不恢复；补货并满足阈值后再次调用才可恢复。
5. 不存在的执行编号返回 `skipped`，单项明确失败或动作键冲突只影响该项，其余任务继续处理。
6. 平台明确拒绝或未配置连接器时返回固定中文说明；响应、动作记录和统一审计不得出现原始异常、Authorization、Cookie、数据库 URL、DeepSeek 密钥或商品原文。
7. 平台结果未知时返回 `reconciling`，必须对原执行编号调用 `POST /api/v1/executions/{id}/reconcile`，不得用新动作或重复调用季节接口盲目重试。若未知暂停经对账后仍是 `UNKNOWN` 动作，季末会保守跳过自动恢复，需人工确认来源后再处理。
8. 该端到端验证只使用 sandbox 或测试显式注入的适配器，不新增数据库迁移，也不连接真实店铺或 ERP；不得把手工调用的成功结果描述成生产定时调度已经上线。
## 6.5 库存健康只读视图验证

专项自动化检查：

```powershell
cd C:\Users\mezhate\Documents\ChatGPT\sellerflow-ai-platform
uv run --no-sync pytest tests/test_inventory_health.py -q
```

测试覆盖正常摘要与排序分页、严格字段白名单、规则缺失默认值、规则停用后的低库存标签、五类问题筛选、非法参数、未认证和角色权限、空库不建表、空规则表不补写，以及旧 SQLite 缺列只读降级。浏览器验证时打开“库存中心”，确认规则启停与阈值、六项摘要、问题标签、暂停来源和服务端分页均正常；切换筛选应回到第一页，接口失败后刷新应恢复，空数据库与“筛选无结果”应显示不同提示。

需要确认无副作用时，使用全新的临时 SQLite 文件启动独立后端，先调用库存健康接口，再检查该文件只保留应用初始化已有的表；健康接口本身不得新增 `platform_executions`、`inventory_rule_versions` 或默认规则记录。不要手工修改业务表来制造测试状态。

## 6.6 平台执行发布前确定性预检验证

预检接口为 `POST /api/v1/executions/preflight`，请求正文只能包含目标平台和审核任务编号数组，编号保持 1 至 50 个、非空、不重复，且每个编号只含 1 至 100 位字母、数字及 `._:-`。最小请求示例：

```json
{
  "platform": "sandbox",
  "listing_task_ids": ["TASK_ID_1", "TASK_ID_2"]
}
```

`platform` 默认 `sandbox`，生产普通入口未显式装配 Shopify 连接器时应检查其预检结果为 `platform_unavailable`，不要通过预检请求传入店铺域名、令牌或适配器配置。启用认证时，匿名请求返回 401；运营和管理员会话必须携带登录接口发放的 CSRF 令牌，缺少令牌返回 403；评审和只读审计角色即使携带有效 CSRF 也因缺少 `execution:write` 返回 403。预检虽然不写业务数据，仍按写接口防止跨站触发。

响应按请求顺序返回每个任务编号、`submittable` 和 `issues`。不存在的任务仍返回 HTTP 200，并以 `listing_task_not_found` 标明“审核任务不存在”，其余任务继续检查；未批准为 `listing_task_not_approved`，批准版本不是当前版本为 `approved_version_not_current`，已有非 `failed` 有效执行为 `effective_execution_exists`，目标平台未装配适配器为 `platform_unavailable`，无法构造现有 `ApprovedListingPayload` 白名单为 `approved_payload_invalid`。逐项原因只使用这些固定中文，顶层 `submittable` 仅在全部条目都通过时为 `true`。编码、重复编号、空数组、超过 50 项、越界平台或未知字段返回 422，错误结构不包含原始值、未知字段名、完整请求体或异常正文。

专项自动化检查：

```powershell
uv run --no-sync pytest tests/test_execution_preflight.py tests/test_platform_execution.py tests/test_shopify_execution.py -q
npm --prefix frontend test -- --run src/test/executionPreflight.test.ts src/test/ExecutionPreflightCenter.test.tsx src/test/BatchSandboxSubmitPanel.test.tsx
```

只读验证应在隔离数据库中准备已批准、未批准和已有有效执行的任务，分别记录调用前后所有业务表行数与 schema 版本，再使用记录调用次数的测试适配器调用预检；业务表行数、schema、适配器调用数都必须不变。使用不存在的数据库文件直接调用服务时，文件不得因预检而创建；旧 SQLite 缺表或缺列时只读降级，不自动建表、补列或迁移。响应和页面不得出现商品原文、事实依据、草稿文案、提示词、Authorization、Cookie、数据库 URL、密钥或完整请求体。

执行中心会在单份正式提交前调用预检并展示“发布前预检通过”或固定中文阻断原因；平台与任务选择变化后旧结论立即清除。批量区域先按所选顺序稳定拆为最多 50 项一片的预检请求，全部完成后才进入既有每五份并发的正式提交，预检阻断项不会提交也不会进入继续列表。预检网络或协议异常时保持零正式提交。只有正式提交网络失败后仍保留旧幂等键，且下一次预检的唯一问题是 `effective_execution_exists` 时，页面才允许复用原键调用正式提交接口读回原结果；若同时存在版本失效等其他问题，应继续阻断并清除旧键。正常通过时的提交、幂等重放和五份并发行为保持不变。

不要通过手工改表模拟已批准版本或有效执行；使用正常创建、审核、提交流程或隔离测试夹具。预检不新增数据库迁移，也不代表库存同步、库存规则或季节窗口能力发生变化。

## 7. 常见故障处理

| 现象 | 可能原因 | 处理 |
| --- | --- | --- |
| 新建任务返回 503，提示未配置 `DEEPSEEK_API_KEY` | 环境变量和 `.env` 都没有有效密钥 | 设置 `.env` 或环境变量，重启后端；不要把密钥发到聊天或提交 |
| 新建任务返回 502，`HTTP 401` | DeepSeek 密钥无效、过期或被撤销 | 到模型平台检查密钥，更新本地配置并重启；保留旧错误信息即可，不要打印完整密钥 |
| 新建任务返回 502，超时或无法连接 | 网络、代理或模型服务异常 | 稍后重试，检查网络和 `DEEPSEEK_BASE_URL`，确认请求不会无限等待 |
| 新建任务返回 502，依据无法核对或字段引用不存在 | 模型输出不符合约定或原文依据不实 | 不保存失败任务；查看 `detail`，用更准确完整的商品资料重试或调整模型输出 |
| 修改返回 409 | 任务已经通过或退回 | 已关闭任务不可修改；用新资料创建新任务，不重复提交 |
| 退回返回 422 | 没填写退回原因或请求格式错误 | 在工作台填写中文退回原因后重试 |
| 修改返回 422，提示引用了不存在的事实 | 人工稿引用了未提取字段 | 使用已有事实引用；不要只手填一个不存在的 `source_fields` |
| 计划更新返回 422 | 优先级不在枚举内、请求为空、截止时间无时区或不晚于服务端当前时间 | 使用 `low/normal/high/urgent`；截止时间从带时区的 API 时间输入提交，或在工作台用本地时间控件重新选择未来时间 |
| 计划更新返回 409 | 任务已批准，或提交的优先级与截止时间没有变化 | 已批准定稿不可再改计划；先刷新任务详情，再只提交实际变化的字段 |
| 资料更新派生返回 422 | 商品名称和原文都与来源任务相同、字段超长或原因不足两个字符 | 至少修改名称或原文中的一项，并填写明确原因；只换 SKU 不足以派生 |
| 资料更新派生返回 502/503 | 模型服务异常、模型输出无法通过依据核对，或本机缺少模型凭据 | 失败不会创建半成品任务；先处理模型连接或配置，再保留表单内容重新提交 |
| SLA 扫描返回 403 | 当前账号不是管理员，或写请求缺少有效 CSRF 令牌 | 使用启用管理员会话并携带 CSRF；不要通过脚本绕过权限 |
| SLA 触发已读返回 404 | 提醒编号不存在，或该提醒属于其他接收人 | 只处理当前账号通知列表返回的编号，不要探测或猜测其他用户编号 |
| SLA 扫描或列表返回 422 | 扫描阈值越界/含未知字段，或 `unread_only/limit/offset` 非法 | 将到期窗口限制在 1 至 10080 分钟、升级阈值限制在 1 至 43200 分钟；`limit` 取 1 至 100，`offset` 不小于 0 |
| 库存同步 POST 返回 503 | 默认应用未注入库存源适配器 | 当前没有真实 ERP/仓库连接器或启用它的环境变量；不要伪造配置或凭据。等待后续真实连接器实现，自动化测试通过依赖注入验证 |
| 库存同步返回 409 | 同一幂等键被用于不同来源或可信操作人 | 为新来源或操作人生成新幂等键；同来源、同操作人重试继续复用原键，避免重复拉取和重复应用 |
| 库存同步重试返回 404 | 原运行编号不存在 | 从 `GET /api/v1/inventory-sync/runs` 核对原运行编号后再操作，不要猜测或伪造路径参数 |
| 库存同步重试返回 409 | 原运行不是 `failed`/`partial_failed`，或重试幂等键已绑定其他原运行、操作人或普通同步请求 | 先刷新原运行状态；只有终态失败可重试，且每次新的重试意图使用新的幂等键；同一重试请求因网络未确认重放时复用原键 |
| 库存同步重试返回 503 | 当前进程未注入库存源适配器 | 503 发生在写入重试前，原运行和幂等键均未被消耗；等待适配器装配后再使用同一重试请求 |
| 库存同步运行显示 `partial_failed` 或 `failed` | 快照超量、适配器失败、条目非法、重复 SKU 或规则异常 | 先查看运行详情的逐项固定说明并修复库存源数据；修复后从失败运行调用受控重试接口创建带谱系的新运行，或使用新幂等键重新发起，重放旧键不会重新拉取或重跑规则 |
| 库存同步标识返回 422 | 来源含非法字符/超长，幂等键为空/含空格/超长，或操作人含控制字符 | 来源只用字母数字及 `._-`，幂等键只用字母数字及 `._:-`，均不得携带 URL、令牌或换行 |
| 发布前预检返回 401 或 403 | 未登录、缺少/过期 CSRF、角色不是运营或管理员，或请求使用 GET | 使用启用运营或管理员会话并携带 CSRF 调用 `POST /api/v1/executions/preflight`；评审与只读审计角色无权调用，不要绕过权限 |
| 发布前预检返回 422 | 平台非法、任务编号数组为空或超过 50 项、含空/重复/非法编号，或请求携带未知字段 | 只提交 `platform` 与 `listing_task_ids`；修正数组后重试，不要为排错把未知字段值、密钥或完整请求体粘贴到问题单 |
| 预检项出现 `platform_unavailable` | 目标为未显式装配连接器的 `shopify`，或当前普通入口只装配 sandbox | 核对 `GET /api/v1/executions/platforms`；仅在合规开发测试店入口使用 Shopify，普通入口改用 sandbox，不要伪造配置 |
| 预检项出现 `listing_task_not_found`、`listing_task_not_approved` 或 `approved_version_not_current` | 任务不存在、尚未批准、批准版本缺失，或当前版本已变化 | 从审核队列重新核对任务与当前批准版本；该问题按逐项结果返回，不应期待 HTTP 404，也不要在失效版本上继续提交 |
| 预检项出现 `effective_execution_exists` | 该定稿已有非 `failed` 有效执行任务 | 先到执行中心核对现有任务状态和平台结果；只有客户端仍有旧幂等键且这是唯一问题时才可读回原结果，否则不要换新键重复提交 |
| 预检项出现 `approved_payload_invalid` | 当前批准版本的草稿无法构造 `ApprovedListingPayload` 白名单载荷，或持久化内容已损坏 | 阻止正式提交并回到审核流程修正或重新生成草稿；不要把损坏 JSON、商品原文或内部异常复制到界面或问题单 |
| 页面提示发布前预检响应格式异常或暂时不可用 | 后端返回非白名单结构、网络中断或服务异常 | 页面会在零正式提交状态阻断并展示固定中文；检查后端健康与接口响应契约后重试，不要绕过预检直接调用提交接口 |
| 库存规则预演返回 403 | 已登录但缺少或过期的 CSRF 令牌，或当前角色不具备 `RULE_WRITE` | 刷新管理员会话和 CSRF；不要绕过认证或复用其他会话的令牌 |
| 库存规则预演返回 422 | 清单为空或超过 500 条、阈值/数量越界、SKU 含控制字符，或出现未知字段 | 按接口约束修正批量输入；响应故意不回显原始字段名和值，不要为排错把密钥或库存原文粘贴到问题单 |
| 季节计划应用返回 422 | 计划编号为空、超长或含非法字符，执行编号为空/重复/超 100 项，时间无时区或结束不晚于开始 | 计划编号只用 1 至 64 位字母数字及 `._:-`；执行编号保持唯一且最多 100 项；提交带时区且严格递增的窗口 |
| 季节计划逐项返回 `failed` | 平台明确拒绝、连接器未配置、当前状态不允许或动作键冲突 | 查看详情中的固定中文说明并核对商品状态；不要期待重复调用自动重试，修复后按明确失败动作及人工确认流程处理 |
| 季节计划逐项返回 `reconciling` | 平台响应超时、断线或其他未知结果 | 使用原执行编号调用 `/api/v1/executions/{id}/reconcile` 读回状态，不重新提交或换动作键；未知暂停经对账后可能出于安全考虑不自动恢复 |
| 库存健康返回 422 | `issue_filter` 不在五类枚举内，或 `limit/offset` 越界 | 使用 `zero_stock`、`low_stock`、`unreported_inventory`、`inventory_rule_paused`、`manual_paused`；`limit` 取 1 至 100，`offset` 不小于 0 |
| 库存健康显示规则已启用且阈值为 0，但规则配置页似乎未设置 | 规则表不存在或尚无版本，只读查询使用产品默认展示值 | 查看健康接口不会创建或补写规则；需要使用规则配置入口显式保存版本后再刷新 |
| 旧 SQLite 的库存健康清单大量显示“未上报”或非规则暂停 | 旧表缺少库存或规则暂停列，只读查询进行了兼容降级 | 这是只读保护，不应手工改表规避；通过正常版本化结构升级并在执行中心重新上报库存后核对 |
| 库存健康清单为空但摘要显示已有执行任务 | 当前问题筛选没有匹配项，或分页偏移已超过筛选结果总数 | 切换“全部”并回到第一页；数据库非空时页面会明确显示“当前筛选条件下没有待办记录” |
| 本人改密返回 400 | 当前密码校验失败 | 确认本人当前密码后重新填写；失败不会撤销现有会话，也不要把密码发到聊天或日志 |
| 本人改密或管理员重置返回 422 | 新密码不足 12 位、全为空白、与当前密码相同，或管理员未填写有效原因 | 输入新的非空密码并确认两项长度/值符合提示；管理员原因至少两个字符。前端失败时会保留可修正输入 |
| 管理员重置返回 409，提示验证当前密码 | 管理员选择了自己的账号 | 关闭账号管理并使用右上角“修改密码”，重置入口不提供绕过当前密码的路径 |
| 停用账号重置成功后仍无法登录 | 重置只恢复密码材料并撤销旧会话，不改变启停状态 | 确认账号是否仍为停用；确需恢复使用由管理员按现有流程重新启用，再使用新密码登录 |
| 前端显示无法连接后端 | FastAPI 未启动、端口不一致或代理目标错误 | 确认后端健康检查，默认代理到 8000；其他端口设置 `VITE_API_PROXY_TARGET` 后重启前端 |
| 端口已被占用 | 已有后端或 Vite 实例 | 使用已有实例；或换端口并同步修改代理地址。修改后端端口后要设置前端代理变量 |
| `platform: shopify` 返回 503 | 启动的是普通 `sellerflow.main:app`，或显式进程未装配对应连接器 | 先查 `GET /api/v1/executions/platforms` 的布尔结果；仅在具备合法授权测试店配置时使用 `create_shopify_dev_app` 工厂启动，否则继续使用 sandbox，不要绕过检查 |
| 显式 Shopify 入口启动失败 | `SHOPIFY_SHOP` 缺失/非法、凭据缺失或两种授权方式混用 | 检查 `.env` 或环境变量中的店铺名与授权组合，不打印令牌或 Secret；只保留一种授权方式后重启 |
| Shopify 执行停在 `reconciling` | 超时、断线、5xx、GraphQL/响应异常或商品标识不一致 | 先调用对账接口读回平台状态，不要再次提交；确认商品不存在前不要用新幂等键重试 |
| Shopify 返回限流或 GraphQL 配额不足 | 平台 429、`Retry-After` 冷却中，或进程内预算尚未恢复 | 等待冷却和配额恢复后再发起人工动作；不要通过自动重试、重启或并发请求绕过，也不要重复提交未确认的写入 |
| 数据库暂时被锁 | 多个后端写同一 SQLite 文件或备份时未停服务 | 本地试运行只保留一个后端实例，备份前停止服务，稍后重试 |
| 前端页面能开但接口 404/502 | Vite 代理目标端口没有启动对应后端，或访问了错误端口 | 检查 5173 的代理目标及目标后端 `/health/live` |
| 测试提示缺少依赖 | 未同步锁定依赖或未安装 npm 包 | 后端执行 `uv sync --frozen`，前端在 `frontend/` 执行 `npm install` |

## 8. 日志、安全与密钥事件

- 后端通过 `structlog` 向标准输出打印单行 JSON 访问日志，当前仍在 Uvicorn 与 Vite 终端窗口查看；尚未接入集中日志采集、检索、告警和链路追踪。
- 每个 HTTP 请求都会校验或生成 `X-Request-ID` 并写入响应头。外部编号仅接受 1 至 64 位 ASCII 字母、数字及 `._:-`；缺失、重复、超长或包含其他字符时由服务端重新生成，避免日志注入或伪造编号。
- 访问日志只记录固定白名单字段：`timestamp`、`level`、`event`、`request_id`、`method`、`path`、`status_code` 和 `duration_ms`。查询串、请求头和请求体不会进入访问日志；`Authorization`、`Cookie`、CSRF、数据库 URL、DeepSeek/Shopify 密钥、商品原文、提示词正文和完整请求体必须保持排除。
- SLA 站内提醒和统一审计只展示固定模板生成的 SKU、UTC 截止时间与提醒阶段；不要把商品名称、商品原文、提示词正文、密钥或完整请求体写入通知、审计说明或故障记录。
- 404/405/500/503 以及未处理异常同样记录访问日志并携带请求编号，原有状态码和响应正文保持不变。排查问题应先用响应头 `X-Request-ID` 关联日志，不要把密钥、商品原文或完整请求体粘贴到问题单。
- 日志、截图和问题单中不得出现完整 API Key、`.env` 内容、完整个人敏感信息。
- 库存同步适配器异常和规则执行异常只写入固定中文失败说明，不记录底层异常、外部响应正文或完整库存快照；受控重试的 `reason` 只校验而不持久化，统一审计不展示来源标识、幂等键或原因。排查时关联运行编号与响应头 `X-Request-ID`，不要把真实库存清单或连接串粘贴到问题单。
- 季节窗口的明确拒绝、未配置连接器和动作冲突同样只写入固定中文说明，不记录适配器原始异常、外部响应正文、Authorization、Cookie 或数据库 URL。未知结果只记录待对账提示，排查时按执行编号和响应头 `X-Request-ID` 关联记录。
- 库存健康响应和访问日志同样遵守最小暴露边界：响应只返回执行编号、草稿版本、SKU、平台状态、库存、暂停标记、外部编号、更新时间和问题标签；访问日志不记录查询串。不要为排查而另写包含操作人、幂等键、错误正文、完整请求体、Cookie、Authorization 或数据库 URL 的调试日志。
- 如果模型或 Shopify 密钥被误发到聊天、截图或仓库，应立即到对应平台撤销并生成新密钥，更新本地 `.env`/环境变量，再重启后端；旧密钥作废。
- 如果真实 ERP/仓库连接器凭据被误发到聊天、截图或仓库，应立即在对应系统撤销并生成新凭据，更新本地 `.env`/环境变量，再重启后端；旧凭据作废。
- `.env`、`data/`、`artifacts/`、`frontend/node_modules/` 和 `frontend/dist/` 已被 Git 忽略，提交前仍应使用 `git status` 确认没有误加入数据库或密钥。

## 9. 当前部署限制与生产前检查

当前只支持本机开发运行，不应直接暴露到公网或交给多人正式使用。生产化前至少需要：

- M1-10 的登录、不可伪造的操作人身份、角色和权限；
- 受管 PostgreSQL、版本化 DDL 迁移、自动备份和恢复演练；
- 前端生产构建的静态托管、HTTPS、访问控制和与 API 的正式地址配置；
- 集中日志采集、链路追踪、指标与告警；当前已具备单行 JSON 访问日志和固定白名单脱敏，但仍不足以替代生产观测体系；
- 真实 ERP/仓库库存源连接器、授权管理、字段映射和 M3-05 生产库存同步；当前只有适配器协议、持久化运行闭环、sandbox 库存健康只读视图和规则验证，默认未配置适配器时返回 503；
- 季节窗口的后台调度器、分布式锁、可靠触发、错过窗口补偿和运行告警；当前只有手动调用的 UTC 窗口规则和逐项审计结果，不能视为无人值守的定时上下架服务；
- GitHub 私有仓库套餐升级或改为公开仓库后启用服务端分支保护；当前已通过 PR 流程和 CI 约束协作；
- 发布、回滚、密钥轮换和故障应急流程。

Shopify 连接器只允许在显式开发入口中用于合法授权的开发测试店，普通入口和生产部署不得自动读取店铺凭据。真实平台的生产授权、销售渠道发布控制、重试监控、密钥轮换和运维能力尚未完成，不能把本地 mock 验证当成真实店铺上线证据。真实 ERP/仓库库存同步尚未接入，当前版本不得配置真实 ERP 或仓库凭据，也不得绕过人工审核直接执行外部动作。

## 10. PostgreSQL 本机运维

本机容器由根目录 `compose.yaml` 定义，服务名 `postgres`，端口只绑定 `127.0.0.1`。运行状态与日志：

```powershell
docker compose ps
docker compose logs --tail 100 postgres
```

不要执行 `docker compose down -v`，该参数会删除持久化卷和全部业务数据。修改 `.env` 后需重建应用进程才能重新读取数据库配置。手工备份可在容器健康时执行：

```powershell
docker exec sellerflow-postgres pg_dump -U sellerflow -d sellerflow --format=custom --file=/tmp/sellerflow.dump
docker cp sellerflow-postgres:/tmp/sellerflow.dump .\artifacts\sellerflow.dump
```

备份优先使用 `uv run python -m sellerflow.db_backup backup --keep 7`，生成带 SHA-256、Alembic 版本和逐表行数清单的自定义格式转储。恢复演练使用 `restore-verify <manifest> --target-database sellerflow_restore_verify`，工具拒绝覆盖原业务库并在校验通过后删除隔离库。当前仍需接入 Windows 计划任务实现定时自动执行。连接失败时先确认容器健康、端口只绑定本机及 `.env` 中 URL 与 `POSTGRES_*` 一致；日志和命令输出不得打印完整数据库 URL。

数据库结构升级使用：

```powershell
uv run alembic current
uv run alembic upgrade head
```

执行升级前先停止写入并备份。不要手工修改已共享数据库的表结构；新增变更应创建新的 revision，并在隔离 PostgreSQL 测试库验证升级和必要回滚。`compose.yaml` 的 API 容器启动前会自动执行 `alembic upgrade head`。
