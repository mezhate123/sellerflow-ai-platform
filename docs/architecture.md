# SellerFlow AI 架构说明

本文描述仓库截至 2026-12-31 的真实架构。长期路线和未实现能力见 `docs/milestones.md`，实际进度见 `docs/status.md`。

## 1. 系统定位与当前边界

SellerFlow AI 的长期定位是跨境电商运营的 AI 执行层。当前实际交付范围是 M1 的本地审核闭环：把供应商商品资料交给 AI 生成 Amazon US 英文上架草稿，核对事实依据，运行基础风险检查，并让运营通过内部工作台修改、通过或退回。

当前已经实现的能力：

- FastAPI 后端、健康检查接口和自动接口文档；
- DeepSeek 结构化草稿生成；
- 商品事实原文依据核对和确定性风险检查；
- 审核任务、不可变版本、操作事件和试用反馈持久化；开发环境可使用 SQLite，本机与 PostgreSQL 部署共用领域存储接口；
- 审核任务优先级、可选截止时间、服务端 UTC 逾期 SLA、队列筛选排序与个人工作台风险汇总；
- 审核 SLA 站内到期提醒、逾期提醒、逾期升级提醒和接收人幂等已读；
- 平台执行适配器协议、内存 `sandbox`、幂等与对账底座，以及仅供显式开发入口启用的本地 Shopify Admin GraphQL 协议模拟器和真实开发测试店连接器；真实连接器尚未完成授权测试店联调；
- React + TypeScript 运营审核工作台，包含审核洞察、审核质量趋势、完整范围 CSV 导出、个人 SLA 提醒，以及库存健康与补货待办只读视图；
- 后端 309 个测试通过且 2 项 PostgreSQL 集成测试按配置跳过、前端 151 个测试和前端生产构建；真实模型与管理员审核链路另以 `docs/status.md` 的验证记录为准。

当前明确没有实现的能力：

- 没有完成任何真实电商平台的生产接入。普通入口只装配内存模拟平台；Shopify 连接器仅用于显式开发测试，尚待合法授权测试店真实联调；
- 没有接入 ERP、仓库、订单、广告或财务系统；
- 已建立本地账号、角色权限、可撤销会话和 PostgreSQL 存储基线；多租户、外部身份和正式生产运维仍未实现；
- 没有覆盖 Amazon 类目特定资质和完整合规规则；
- 没有生产部署、备份自动化和完整可观测性接入。

## 2. 系统上下文

```mermaid
flowchart LR
    Operator[运营人员] -->|浏览器访问| Frontend[React 审核工作台]
    Frontend -->|/api JSON| API[FastAPI 后端]
    API -->|商品资料与起草规则| Model[DeepSeek 模型服务]
    API -->|事实、草稿、检查报告| DB[(SQLite 本地数据库)]
    API -->|任务详情、审核结果| Frontend
    Platform[Amazon 等生产平台] -. 尚未接入 .-> API
    ShopifySim[本地 Shopify 协议模拟器] -. 仅显式模拟入口, 无真实网络 .-> API
    ShopifyDev[授权 Shopify 开发测试店] -. 仅显式开发入口 .-> API
    ERP[ERP/仓库/广告系统] -. 后续尚未接入 .-> API
```

模型密钥只存在于后端运行环境中。浏览器调用自己的后端 `/api`，开发环境由 Vite 代理到 FastAPI；浏览器不直接请求 DeepSeek。

## 3. 后端结构

后端代码位于 `src/sellerflow/`：

| 位置 | 职责 |
| --- | --- |
| `main.py` | 创建 FastAPI 应用并注入模型、存储和平台适配器；普通 `app` 只装配 sandbox，显式 `create_shopify_simulator_app()` 创建本地 Shopify 协议模拟器，`create_shopify_dev_app()` 创建真实开发测试店连接器 |
| `observability.py` | 为每个请求校验或生成 `X-Request-ID`、输出固定白名单字段的 JSON 访问日志，并在 500 响应中复用已验证编号 |
| `api/listing_drafts.py` | 提供草稿生成、任务查询、人工修改、审核结论、问题处理和试用反馈等 HTTP 入口，并把业务异常映射为 404/409/422/502/503 |
| `listing/models.py` | 定义商品输入、事实、依据引用、草稿、检查结果和生成响应模型 |
| `listing/prompts.py` | 构造发给模型的系统提示与商品数据，要求只提取原文事实、输出固定 JSON 并避免无依据宣传 |
| `listing/provider.py` | 封装 DeepSeek `/chat/completions` 调用、JSON 模式、响应解析和模型错误转换；另提供不读凭据、不访问网络的 `LocalListingGenerator` 供本地协议模拟闭环使用 |
| `listing/review.py` | 核对 evidence 是否存在于原文、文案是否只引用已提取事实，并执行缺失字段和风险表达规则 |
| `listing/service.py` | 串联模型生成、原文依据核对和确定性检查，模型结果不能绕过本地校验 |
| `listing/task_models.py` | 定义审核任务状态、优先级、计划更新请求、人工修改请求、审核请求、摘要、详情和操作事件模型 |
| `listing/task_service.py` | 编排任务生成、计划调整、人工修改、风险重算和审核结论提交 |
| `listing/task_store.py` | 通过统一数据库连接保存任务、不可变版本、操作事件、问题处理和试用反馈，并实现事务、列表筛选、读取，以及预检所需的最小任务快照只读查询 |
| `listing/review_sla_models.py` | 定义 SLA 扫描阈值、三阶段提醒类型、个人分页结果和固定模板文案边界 |
| `listing/review_sla_store.py` | 扫描活动任务、解析接收人、按任务/类型/截止时间/接收人幂等写入提醒，并处理个人查询和已读 |
| `listing/errors.py` | 定义模型生成和审核任务的业务异常，供接口层统一转换 HTTP 错误 |
| `listing/metrics.py` | 按任务来源聚合审核效率、质量指标与 UTC 日/周趋势，保留无样本空值并限制查询与导出桶数 |
| `listing/metrics_export.py` | 把趋势聚合编码为带 UTF-8 BOM、中文表头和公式注入保护的 CSV，不读取商品或反馈文本 |
| `api/review_metrics.py` | 提供审核指标汇总、趋势分页和 CSV 导出接口，复用 `listing:read` 权限与固定中文错误语义 |
| `listing/export.py` | 只读白名单导出已批准定稿的 JSON/CSV，负责版本校验、BOM、公式转义和安全文件名 |
| `api/review_sla.py` | 提供管理员扫描、当前用户提醒列表和接收人幂等已读 HTTP 入口 |
| `execution/models.py` | 定义执行状态、动作、审计事件、适配器回执、发布前预检请求响应、季节窗口请求响应和接口请求响应 |
| `execution/sandbox.py` | 定义平台适配器协议和白名单载荷入口，并实现不连接真实店铺的内存模拟平台 |
| `execution/shopify.py` | 实现显式启用的 Shopify Admin GraphQL 开发测试店适配器，负责固定域名校验、白名单映射、错误分类、商品状态读回与凭据隔离 |
| `execution/shopify_simulator.py` | 为真实 Shopify 适配器提供进程内 Admin GraphQL 传输层、合成配置、隔离的故障注入和最小商品状态存储；不读取 `SHOPIFY_*`，也不访问真实网络 |
| `execution/store.py` | 保存执行任务、唯一幂等动作和不可变审计事件，根据状态与动作历史计算明确失败的可重试类型，并通过只读连接提供有效执行编号查询、库存健康最小投影与旧表降级 |
| `execution/service.py` | 审核门禁、发布前确定性预检、按平台路由适配器、先写意图后调用、失败分类、暂停恢复、季节窗口规则、未知结果对账、明确失败动作的受控重试，以及库存问题标签和全量摘要计算 |
| `api/executions.py` | 提供提交、列表、平台能力查询、详情、暂停、恢复、季节窗口应用、对账和重试 HTTP 接口 |
| `api/execution_preflight.py` | 提供受可信会话、CSRF 与执行写权限保护的只读发布前预检接口，并把 422 校验错误清洗为不泄露输入的固定结构 |
| `api/inventory_health.py` | 提供库存健康只读查询接口，复用执行读取权限并限制问题筛选与分页参数 |
| `inventory_sync/models.py`、`inventory_sync/source.py` | 定义库存源条目、同步运行与逐项结果模型，以及可替换库存源适配器协议；当前不包含真实 ERP/仓库连接器 |
| `inventory_sync/store.py` | 使用统一数据库连接保存同步运行、逐项结果、失败重试谱系和不可变事件，执行幂等校验与原子状态收口 |
| `inventory_sync/service.py` | 编排持久化意图、失败运行受控重试、快照拉取、逐项隔离并复用现有库存规则；未注入适配器时拒绝执行 |
| `api/inventory_sync.py` | 提供库存同步运行创建、失败重试、列表和详情接口，并复用执行写/读权限与可信操作人 |
| `audit/models.py` | 定义统一审计领域、筛选条件、事件和分页响应模型 |
| `audit/store.py` | 使用只读连接统一查询审核、执行、库存上报和库存同步运行事件，并转成稳定摘要 |
| `audit/service.py`、`audit/export.py` | 初始化查询所需表、限制导出规模并生成防公式注入的 CSV |
| `api/audit_events.py` | 提供统一审计分页检索与 CSV 导出接口 |
| `rules/store.py` | 保存 sandbox 库存规则的不可变版本，执行乐观并发和幂等更新检查，并提供不补写默认版本的只读当前规则查询 |
| `api/inventory_rules.py` | 提供规则当前配置、版本历史和追加版本接口 |
| `rules/preview.py` | 定义候选库存规则的批量只读模拟模型与确定性决策，不写规则、库存或执行状态 |
| `api/inventory_rule_preview.py` | 提供候选规则只读预演入口，复用规则写权限并对 422 错误执行输入脱敏 |
| `auth/store.py`、`auth/password.py` | scrypt 密码哈希、本地用户、本人改密与管理员重置、按账号清除失败锁定、会话签发/全量撤销与过期检查 |
| `auth/access.py`、`api/auth.py` | Cookie 与 CSRF 认证依赖、四角色权限矩阵、登录/会话/注销/改密/管理员重置接口 |
| `database.py` | 统一 SQLite/PostgreSQL 连接入口、psycopg 读写/只读连接池和受控方言转换 |
| `sqlite_to_postgres.py` | 固定表清单、单事务、序列同步和逐表行数校验的一次性迁移工具 |
| `alembic.ini`、`migrations/` | PostgreSQL 版本化 DDL、基线升级/降级和后续 schema revision |

后端已通过 `structlog` 向标准输出写入单行 JSON 访问日志。观测中间件不读取或缓存请求正文：它只接受 1 至 64 位 ASCII 字母、数字及 `._:-` 组成的单个外部 `X-Request-ID`，缺失、重复、超长或含非法字符时改用服务端生成的 32 位十六进制编号，并写入响应头供问题排查关联。

访问日志只记录时间、级别、事件、请求编号、方法、路径、状态码和耗时；查询串、请求头、请求体、异常正文和业务数据不进入访问日志。正常请求、404/405/503 以及未处理异常都会完成记录，未处理异常仍返回原有的 500 正文和状态码。集中日志采集、链路追踪、指标与告警尚未接入，仍属于生产化前需要补齐的能力。

## 4. 前端结构

前端代码位于 `frontend/src/`：

| 位置 | 职责 |
| --- | --- |
| `main.tsx` | 挂载 React 应用 |
| `App.tsx` | 管理任务队列、筛选、当前详情、草稿副本、操作人、审核动作、错误和成功提示 |
| `api.ts` | 统一封装审核任务、平台执行与发布前预检接口的 HTTP 请求和中文错误提取；预检请求只发送平台和任务编号 |
| `types.ts` | 与后端 JSON 对应的 TypeScript 类型，并区分原始预检响应与经前端清洗的安全结论 |
| `format.ts` | 状态、字段、事件、时间和风险位置的中文展示转换 |
| `sampleTask.ts` | 本地试运行用保温杯样例 |
| `components/QueueSidebar.tsx` | 左侧状态筛选、任务列表、刷新与新建入口 |
| `components/NewTaskDialog.tsx` | 新建审核任务表单，支持填入样例和生成中状态 |
| `components/ReviewWorkspace.tsx` | 原文与事实依据、可编辑英文草稿、检查报告、人工审核面板和操作历史 |
| `components/StatusBadge.tsx` | 待审核、已通过、已退回状态徽标 |
| `components/ExecutionCenter.tsx` | 平台执行中心: 按后端能力为单份提交选择 sandbox 或已启用的 Shopify 开发测试店，提交前展示只读预检结论，并支持服务端筛选分页、异常快捷定位、全量防重复核对、批量 sandbox 提交、暂停/恢复/对账、受控重试和审计时间线 |
| `components/BatchSandboxSubmitPanel.tsx` | 批量 sandbox 提交: 多选无有效执行的定稿，先按稳定顺序完成 50 项分片预检，再以五份小批次并发提交；逐项展示固定阻断原因，支持批次边界停止和仅继续失败/未处理项 |
| `batchExecution.ts` | 批量提交纯规则: 候选过滤、独立幂等键、结果分类、进度统计和可继续项判定 |
| `executionPreflight.ts` | 预检协议清洗: 校验 1 至 50 项输入和响应结构、顺序与布尔关系，丢弃后端自由文案并映射固定中文，限制旧幂等键只在唯一有效执行问题上复用 |
| `components/OverviewPage.tsx` | 运营总览: 汇总审核/执行关键数量、端到端流程导航和待办异常列表 |
| `components/ReviewInsightsCenter.tsx` | 审核洞察: 默认真实试用的 UTC 日/周桶趋势查询与分页、完整范围 CSV 安全下载、无样本语义，以及当前登录用户的 SLA 提醒、管理员幂等扫描和已读操作 |
| `components/ReviewPlanPanel.tsx` | 任务计划: 设置优先级、截止时间或取消截止, 已批准定稿锁定只读 |
| `components/TaskPlanBadges.tsx` | 在队列、详情和个人工作台统一显示优先级与截止/逾期状态 |
| `components/InventoryCenter.tsx` | 库存中心: 读取服务端库存健康视图，展示当前规则基线、全量摘要、问题标签、暂停来源、服务端筛选分页与执行中心入口 |
| `components/AuditCenter.tsx` | 独立审计中心: 跨领域筛选、只读事件清单、分页和 CSV 导出 |
| `components/RuleConfiguration.tsx` | 规则配置: 当前阈值、启停、版本更新与历史 |
| `components/LoginPage.tsx`、`components/ChangePasswordDialog.tsx`、`App.tsx` | 登录门禁、会话恢复、可信用户显示、退出登录、登录后本人改密和一次性结果回显 |
| `components/AccountManagement.tsx` | 管理员创建/启停/改角色账号，并为其他本地用户填写新密码和必填原因进行重置 |

审核洞察页面只调用已有认证接口，不读取或渲染会话令牌。趋势查询默认使用 `real_trial` 与最近 30 个完整 UTC 日，结束边界为当天 00:00 UTC；前端校验有效日期、起始早于结束和最长 730 天，并把日桶或周一 00:00 UTC 周桶的半开范围传给后端。无样本范围明确提示没有可用样本，平均值和误报率显示破折号，不解释为 0% 或趋势改善。趋势分页只改变 `offset`，CSV 导出始终使用当前已应用的完整时间范围；下载文件名仅接受安全的 ASCII `.csv` 名称，否则回退到固定名称。SLA 列表只展示当前登录用户自己的提醒；管理员可触发幂等扫描，管理员和审核员可标记自己的提醒已读，运营与只读审计角色只查看提醒。

结构取舍记录在 `docs/adr/0003-internal-review-workbench.md`。

## 5. 数据与状态

### 5.1 核心领域表

开发测试未配置 PostgreSQL URL 时使用 `data/sellerflow.db`，可通过 `SELLERFLOW_DATABASE_PATH` 修改；当前本机业务库通过 `SELLERFLOW_DATABASE_URL` 使用 PostgreSQL，两种目标共用同一组领域表定义，PostgreSQL 结构由 Alembic 管理。

- `listing_tasks`：任务主表，保存 SKU、商品名称、站点、原始资料、数据来源、真实试用批次、当前负责人及分配时间/操作人、当前状态、优先级、可选 UTC 截止时间、生成模型、当前版本、通过版本、审核人、审核时间、审核意见和创建/更新时间。
- `listing_task_versions`：不可变版本表。版本 1 永远是 AI 原稿；每次人工保存追加新的 `human` 版本；每版保存事实、草稿、检查报告、作者类型、作者和创建时间。
- `listing_task_events`：操作事件表，记录 `created`、`draft_edited`、`approved`、`returned`、`reopened`、`assigned`、`unassigned` 或 `plan_updated`，以及操作人、版本、时间和附加详情。计划事件的 JSON 保留旧/新优先级和截止时间，并生成可读摘要供历史与统一审计展示。
- `listing_task_issue_resolutions`：保存审核人接受风险或判为不适用的结论，使未处理的阻断问题不能直接通过。
- `listing_issue_accuracy_feedback`：按任务、版本和问题编号追加有效问题或误报判断；新判断不会覆盖旧证据，指标只采用最后一条。
- `listing_missed_issue_reports`：记录现有规则未提示的疑似漏报、类别、位置、原文片段和理由，已关闭任务也可补充。
- `listing_task_comments`：追加任务版本跟进备注、@ 启用账号快照、解决状态、解决人和结论。
- `inventory_sync_runs`：以唯一幂等键保存库存同步来源、可信操作人、状态、逐项统计、时间和可空 `retry_of_run_id` 自关联谱系；同键同来源/操作人重放返回原运行，不同语义返回冲突。
- `inventory_sync_items`：按运行和位置保存 SKU、库存数量、处理状态、规则决策、关联执行任务和固定中文说明，单个非法条目不会阻断其他条目。
- `inventory_sync_events`：不可变同步请求、完成、部分失败和失败事件；统一审计只展示受控摘要，不复制完整库存快照。
- `review_sla_notifications`：独立追加的审核 SLA 站内提醒表，保存任务编号、接收人编号与姓名快照、提醒类型、截止时间、触发时间、扫描操作人、SHA-256 幂等键、固定标题/正文和可空已读时间。`task_id + notification_type + due_at + recipient_user_id` 决定唯一幂等键，按接收人未读状态和任务阶段建立索引；修改截止时间会自然进入新提醒周期，不覆盖旧提醒。

### 5.2 状态机

```mermaid
stateDiagram-v2
    [*] --> needs_review: 模型生成且校验通过，保存为 v1
    needs_review --> needs_review: 人工保存修改，追加新版本并重算风险
    needs_review --> needs_review: 调整优先级或截止时间，记录计划事件
    needs_review --> approved: 审核通过，记录定稿版本和审核人
    needs_review --> returned: 退回修改，必须填写原因
    returned --> needs_review: 审核人填写原因重新打开修订
    returned --> returned: 可调整优先级或截止时间
    approved --> [*]
```

`approved` 是最终关闭状态，不能再修改或重开。`returned` 是等待决定是否继续修订的暂停状态：任务不能直接编辑或重复提交结论，但审核人可以填写原因触发 `reopened` 事件回到 `needs_review`。重开不改变当前版本，原退回结论仍在历史中；后续修订追加新版本，通过后关闭。

### 5.3 完整性约束

- 模型输出必须符合固定结构；事实字段名使用小写蛇形命名。
- 每条事实的 `evidence` 必须能在商品名称或供应商原始资料中匹配；仅忽略全半角、大小写和空白排版差异。
- 标题、卖点、描述和属性通过 `source_fields` 引用已提取事实，引用未知字段会使整份结果被拒绝。
- 人工修改只能改变草稿内容，不能改写原始资料、事实或原文证据。
- 通过、退回、版本追加和对应事件在同一个 SQLite 写事务中完成；失败时回滚。
- AI 原稿和人工版本都不会被覆盖，服务重启后可从数据库恢复。
- 规则准确性反馈和漏报报告只追加、不修改草稿或审核结论；误报标记不会直接解除阻断门禁，漏报在规则复核前不视为已确认违规。
- 新任务的来源只能是真实试用、构造样例或测试；真实试用必须有非空批次，另外两类不得带批次。迁移前任务统一为历史未分类，不自动计入真实指标。
- 只有 `returned` 任务可以重开，重开原因至少两个字符；状态更新和 `reopened` 事件在同一事务完成，避免任务已回到队列却没有审计记录。
- 优先级只允许 `low/normal/high/urgent`，新任务默认 `normal`；截止时间允许为空，非空输入必须带时区并统一转换为 UTC，新设置或修改值必须晚于服务端当前时间。
- 计划和对应 `plan_updated` 事件在同一事务提交；已批准任务拒绝调整。`is_overdue` 不作为持久化字段，而由服务端用当前 UTC 时间计算，仅待审核/已退回且截止时间已过的任务为逾期，计算不会修改审核状态。
- SLA 扫描只追加 `review_sla_notifications`，不修改任务状态、负责人、优先级、截止时间或草稿版本；每个任务在一次扫描中最多命中即将到期、逾期或逾期升级一个阶段。
- SLA 提醒正文只使用 SKU 和 UTC 截止时间生成固定模板，不保存商品名称、商品原文、提示词正文、完整请求体、密钥或完整请求头。

## 6. 主要数据流

### 6.1 新建任务

1. `POST /api/v1/listing-drafts` 接收并校验 `sku`、`product_name`、`source_text`、`target_marketplace`、`data_source` 和适用时的 `trial_cohort`；缺省来源按构造样例处理。
2. 后端调用 DeepSeek，要求返回事实、事实依据和英文草稿 JSON。
3. 模型返回先经过结构校验，再由 `review.py` 核对原文依据和字段引用。
4. 确定性规则检查 5 个核心字段和 6 类风险表达，覆盖标题、卖点、描述、搜索词及结构化属性后生成检查报告；规则依据见 `docs/listing-compliance-rules.md`。
5. 全部通过后，在一个事务中写入任务、AI 版本 1 和创建事件，状态为 `needs_review`。模型失败或依据不通过时不会写入半成品任务。

### 6.2 人工修改

`PATCH /api/v1/listing-drafts/{task_id}` 只接受 `needs_review` 任务。后端确认修改稿只引用已有事实字段，随后用当前版本事实重新运行风险检查，追加新的人工版本和 `draft_edited` 事件。

### 6.3 审核结论

`POST /api/v1/listing-drafts/{task_id}/review` 只接受 `needs_review` 任务。`approve` 记录 `approved_version`；`return` 必须先填写非空原因。接口更新任务状态并追加 `approved` 或 `returned` 事件。该动作不调用任何电商平台。

退回后，具备审核权限的用户调用 `POST /api/v1/listing-drafts/{task_id}/reopen` 并填写原因，任务状态在同一事务内改为 `needs_review`，当前展示的退回元数据清空，`reopened` 事件保存可信操作人、原当前版本、时间和原因。原 `returned` 事件不会被覆盖；重开任务可继续保存新版本，再进入正常审核门禁。

### 6.4 试用反馈与规则质量

审核人通过任务详情给当前版本的检查问题追加“有效”或“误报”判断，也可以记录当前规则没有发现的疑似漏报。后端校验问题确实存在于当前版本，以认证身份、任务版本和时间写入独立反馈表；该动作不改变草稿、问题处理结论或审核状态。指标只统计明确提交的判断：误报率的分母为已判断问题数，无样本时为空；有效问题数只计明确确认项，漏报数表示待评估线索。

### 6.5 来源过滤、业务指标与质量趋势

指标存储查询同时返回任务来源，并在计算前过滤任务、编辑事件、问题反馈和漏报记录。默认 `scope=real_trial` 只统计真实试用；`scope=internal` 只统计构造样例和测试；`scope=all` 包含全部，历史未分类只进入该范围和来源计数。响应中的来源计数不随筛选变化，便于发现零真实样本但存在若干内部任务的情况。

`GET /api/v1/review-metrics/trends` 接受必填的 `from`（含）与 `to`（不含），把无时区输入按 UTC 解释并转换带偏移时间；`bucket=day|week` 分别按 UTC 00:00 日界和周一 00:00 UTC 周界生成完整桶。查询跨度最多 730 天，`limit` 为 1 至 100、`offset` 为 0 至 10,000，分页只截取桶序列，顶层 `total_buckets` 与 `has_samples` 始终描述完整查询范围。任务按 `created_at` 入桶，人工编辑按 `occurred_at`，有效问题/误报按同一问题的最新反馈时间，漏报线索按 `reported_at`，规则反馈处置按每条反馈最新处置的 `recorded_at`；来源映射先按完整任务集合建立，确保查询区间内发生的旧任务事件不会串入其他来源。

趋势桶复用现有汇总指标字段，新增规则反馈接受与拒绝计数；没有人工编辑、已完成周期或问题分类时，对应平均值与误报率返回 `null`，空桶显式返回 `has_samples=false` 与 `sample_status=no_samples`，不生成趋势改善等推断。`GET /api/v1/review-metrics/trends/export` 导出同一范围的完整桶，超过 366 桶时整单返回中文 422，不静默截断；CSV 带 UTF-8 BOM、中文表头、安全 ASCII 文件名和公式注入保护，空指标保留空单元格。趋势响应与 CSV 只含聚合计数、时间桶与固定枚举，不读取商品原文、提示词、完整反馈理由、操作人或凭据。

当前统一审计是既有审核、执行、库存和规则表的只读查询投影，没有通用追加日志表；因此趋势查询和 CSV 导出暂不写入安全审计事件，也不另建影子日志。真实生产环境若要求下载访问审计，应先补全统一审计写入模型，再接入这两个只读接口。

### 6.6 已批准定稿交接导出

`GET /api/v1/listing-drafts/{task_id}/export?format=json|csv` 只读取已批准任务。导出器先确认当前版本等于 `approved_version`，再用显式白名单生成页面内容和必要审核元数据；供应商原文、内部事实引用、反馈记录和事件历史不会被序列化。JSON 带格式版本，CSV 带 UTF-8 BOM 并对公式起始字符加单引号。导出不改变任务，也不产生外部平台副作用。

`POST /api/v1/listing-drafts/batch-export` 接收去重后的 1 至 100 个任务编号，按请求顺序复用同一单任务白名单。只要有不存在的任务或未批准任务，整批返回 404/409，不生成部分文件；CSV 是一个表头加每商品一行，JSON 是 `item_count + items` 的单项载荷集合。

### 6.7 审核队列组合查询

列表接口在状态过滤之外支持 `q` 搜索 SKU/商品名、`data_source`、`has_risk`、`has_missing_fields`、`priority`、`overdue`、负责人分配过滤和 `sort`。状态在数据库先用参数绑定缩小范围；由于风险、缺失摘要位于跨数据库的 `review_json`，逾期又取决于服务端当前 UTC 时间，其余条件在应用层按统一语义过滤，先得到真实总数，再执行稳定排序与 `limit/offset` 分页。`due_asc` 把无截止时间任务排在最后，`priority_desc` 按 urgent、high、normal、low 排列，同组保持最近更新优先。工作台只读取每页 20 条，显示过滤后总数、当前页和上一页/下一页，并在条件或状态变化时回到第一页。

### 6.8 不可变版本时间线与对照

版本时间线接口读取任务全部 `listing_task_versions`，把操作事件按事件上的版本号归到对应版本；指定版本 GET 接口只读该版本的 facts、draft 和 review。工作台将每个版本显示为 AI 原稿或人工修订卡片，默认对照 v1 与当前版本，也可选择任意两个版本。对照覆盖标题、卖点、描述、搜索词、属性和检查摘要。待审核任务可通过恢复接口把历史页面文案复制成下一版人工稿：后端以当前事实重新核对引用、运行当前规则，并在 `draft_edited` 事件详情记录 `restored_from_version` 与原因。恢复只追加新版本，不覆盖任何旧快照；已批准或已退回任务不能直接恢复。

### 6.9 优先级、截止时间与逾期 SLA

`PATCH /api/v1/listing-drafts/{task_id}/plan` 只接受具备 `listing:edit` 权限的管理员或审核员，操作人来自可信会话。请求可只包含 `priority`、只包含 `due_at`，或在同一事务同时调整两者；显式 `due_at: null` 取消截止。新设置的截止时间必须包含时区且严格晚于服务端当前时间，保存前统一转换为 UTC ISO。已批准定稿、空请求和值没有变化的更新分别返回 409/422/409。

存储层在同一事务内锁定读取任务、验证状态、更新主表并追加 `plan_updated` 事件，事件详情含 `old_priority/new_priority/old_due_at/new_due_at` 和中文摘要，不创建草稿版本。任务摘要、详情、个人工作和队列统一用服务端当前 UTC 时间计算 `is_overdue`。个人工作查询先统计全部已分配活动任务的逾期、紧急数量，再将逾期任务放在最前，其余按优先级降序、截止时间升序排列并限制返回 20 条。

### 6.10 已批准定稿批量提交到 sandbox

批量提交完全复用既有单份 `POST /api/v1/executions/listings`，不新增后端接口、表结构或执行状态。执行中心从已批准任务中排除已有 `submitting/active/pausing/paused/resuming/reconciling` 有效执行的草稿，只允许选择尚无有效任务或此前明确 `failed` 的草稿。

前端每五份组成一个并发小批次，每份草稿独立调用一次接口并持有独立幂等键。单份 HTTP 响应分别归并为成功、明确失败或待对账，单个失败不会撤销同批其他成功结果。网络错误或服务端未确认时保留原键供继续重试；后端明确失败已绑定旧键，下一提交尝试生成新键；待对账项不进入自动继续列表。停止只设置批次边界标记，当前五份全部落定后不再启动下一批，继续时仅处理明确失败或尚在等待的草稿，成功项不会再次提交。

### 6.11 明确失败动作的受控重试

`ExecutionDetail.retryable_action` 由服务端计算，前端不能自行把失败或超时标成可重试。只有三种情况返回目标动作：提交被平台明确拒绝且执行处于 `failed`；暂停被明确拒绝且任务仍为 `active`；恢复被明确拒绝且任务仍为 `paused`。未知响应进入 `reconciling` 时不返回可重试动作。对账确认平台不存在对应商品后，只有此前未知的是提交动作，才允许重试提交；暂停或恢复未知后发现商品不存在不会伪装成可重试业务动作。

`POST /api/v1/executions/{execution_id}/retry` 必须提供新幂等键、操作人和至少 2 个字符的原因。服务端先按幂等键查已有动作：跨执行使用返回 409，同一执行重复请求直接返回当前详情，不再调用适配器。真正执行重试时，在同一执行编号下追加新的提交、暂停或恢复动作和 `retry_requested` 事件；原失败动作保留。网络重试复用该动作键；平台再次明确拒绝则新动作也标为失败，修复后下一次重试必须使用新键。

提交重试还会核对原审核任务仍为已批准且版本一致，并查询同一定稿是否已有其他非失败执行；存在替代执行时拒绝旧任务重试，避免创建第二个平台商品。暂停和恢复重试仍通过原有状态机和适配器协议，所有请求、失败、未知与确认结果继续进入统一审计。

### 6.12 本地账号密码修改与管理员重置

`POST /api/v1/auth/change-password` 要求已认证会话、CSRF、当前密码和至少 12 位且不同于当前密码的新密码。存储层使用既有 scrypt 随机盐哈希更新密码, 并在同一事务内撤销该用户全部未撤销会话、删除与规范化用户名关联的登录失败记录、追加 `password_changed` 事件; 响应删除当前浏览器 Cookie, 随后任何旧会话或旧密码都不能继续使用。

`POST /api/v1/auth/users/{user_id}/reset-password` 只接受具备 `users:manage` 权限的管理员会话、新密码和至少两个字符的原因。它只允许重置其他账号, 管理员本人必须走包含当前密码校验的自助入口; 目标已停用时重置不会重新启用账号, 角色与管理数量不变。成功后同样原子更新密码、撤销目标全部会话、清除目标登录失败记录并追加 `password_reset` 事件。两类事件都不保存密码、哈希或令牌。

Alembic `20261231_0010` 为 `auth_login_attempts` 增加可空规范化 `username` 与索引, 使改密时能按目标账号精确清除跨来源锁定。升级前旧记录的摘要无法反推账号, 因此迁移清空这段短暂限流状态, 保留全部账号、角色、会话历史与认证审计。

### 6.13 审核 SLA 到期提醒与逾期升级

`POST /api/v1/review-sla/scan` 仅接受启用管理员的认证会话和 CSRF。扫描默认在截止前 1440 分钟内生成 `upcoming`，截止时间早于服务端当前 UTC 时间且尚未达到升级阈值时生成 `overdue`，逾期时间大于等于升级阈值时生成 `escalated`；扫描参数允许把到期窗口调整到 1 至 10080 分钟、把升级阈值调整到 1 至 43200 分钟。恰好到期归即将到期，恰好达到升级阈值归逾期升级，每个任务在一次扫描中只进入一个阶段。

接收人由启用账号解析：未启用认证时发给扫描操作人；普通提醒优先发给仍启用且具备管理员或审核员角色的任务负责人，缺失、停用或角色不符时回退到全部启用管理员；升级提醒合并合规的负责人与全部启用管理员并去重；没有任何可用管理员时回退扫描操作人。幂等键来自任务、阶段、截止时间和接收人的 SHA-256，重复扫描不重复创建；修改 `due_at` 会为新周期生成新键，旧提醒仍保留。

`GET /api/v1/review-sla/notifications` 只读取当前登录用户自己的提醒，支持 `unread_only`、`limit` 和 `offset`，分别返回筛选后的 `total` 与全部 `unread_count`。`POST /api/v1/review-sla/notifications/{notification_id}/read` 只允许接收人幂等标记已读；通知不存在或属于其他用户时统一返回 404，避免泄露归属。扫描、列表和已读均不改变审核业务状态。

每次新建提醒进入统一审计时映射为 `review` 域的 `review_sla_notified` 事件，`source_id` 使用 `1_000_000_000_000 + notification.id`，避开审核事件正数编号和规则反馈负数编号；展示内容只含固定模板文案与任务标签。Alembic `20261231_0011` 创建 `review_sla_notifications` 及两个索引，不回填、不改写既有任务、版本、事件或认证数据。

### 6.14 商品资料更新派生与任务谱系

`POST /api/v1/listing-drafts/{task_id}/source-revisions` 允许从任意状态的现有任务（待审核、已退回或已批准）使用修正或补充后的商品资料派生新任务。请求必须提供至少两个字符的 `reason`、完整 `product_name` 和 `source_text`，可选 `new_sku`；服务端继承来源任务的 `target_marketplace`、`data_source` 与 `trial_cohort`，客户端不能借派生入口改写来源归属。商品名称和原文都与来源任务一致时返回 422，任务不存在返回 404。

派生动作重新调用模型并执行当前依据核对与确定性规则检查，只有生成成功后才在一个事务内创建新的待审核任务、AI 版本 1 和创建事件；模型不可用仍返回 503、模型或依据失败返回 502，且不会写入半成品任务。新任务继续保持 `needs_review` 与版本 1，来源任务的状态、版本、原文、评论、反馈和审核结论均保持不变。

任务谱系复用 `listing_task_events.details_json`，不新增数据库迁移：创建事件记录 `revision_of_task_id`、派生时来源任务的 `revision_of_version`、`revision_kind`（`source_update` 或 `approved_final`）、`changed_fields` 和 `comment`。详情接口把上述字段映射进事件；前端在派生任务顶部展示来源任务摘要与跳转入口。前端在模型生成期间禁用提交按钮以减少重复点击，但接口未引入幂等键，重复提交仍会各自创建独立派生任务，操作时只应点击一次。

### 6.15 Shopify 协议入口：本地模拟与开发测试店

普通入口 `sellerflow.main:app` 不读取任何 `SHOPIFY_*` 配置，只装配 `sandbox`。需要无真实店铺凭据地演练 Shopify 执行闭环时，通过 `sellerflow.main:create_shopify_simulator_app()` 显式启动本地协议模拟器：它使用完全合成的店铺、占位令牌和固定 Admin GraphQL `2026-10` 端点，不读取进程环境中的 `SHOPIFY_*`，并把真实 `ShopifyPlatformAdapter` 的传输层替换为进程内存模拟器；同时注入不读取模型配置、不访问网络的 `LocalListingGenerator`，从受支持的结构化商品字段构造英文审核骨架和可逐字核对的依据，使用户无需 DeepSeek 凭据也能跑通任务创建、人工批准、提交、暂停、恢复和对账。该生成器不代表真实模型质量，草稿仍必须通过统一依据核验和人工审核门禁。需要受控真实联调时，才通过 `create_shopify_dev_app()` 启动开发入口；配置缺失、域名非法或同时提供直连令牌与 Client Credentials 凭据时在应用创建阶段失败。请求 `platform=shopify` 但进程未装配任一适配器时返回固定 503，且在写入本地执行意图前终止，不留下虚假执行任务。

`GET /api/v1/executions/platforms` 需要 `execution:read` 权限，只返回 `sandbox` 与 `shopify` 的平台标识和 `available` 布尔值：`sandbox` 始终可用，`shopify` 仅在当前进程显式注入适配器时为 `true`。响应不包含店铺域名、令牌、Client Secret、URL、适配器类型或配置细节。前端单份提交默认选择 `sandbox`，仅把能力接口报告为可用的平台列为可选；普通入口中的 Shopify 选项显示“未启用”并禁用，页面不提供任何凭据配置输入。单份提交的幂等键按“平台 + 草稿”隔离，切换平台不会复用另一平台的键；同一平台网络失败后继续重试则保留原键。批量提交面板仍固定为 sandbox。

`GET /api/v1/executions` 需要 `execution:read` 权限，支持可选的 `platform=sandbox|shopify`、`status=submitting|active|pausing|paused|resuming|reconciling|failed`、`limit`（1 至 100，默认 20）与 `offset`（0 至 10,000，默认 0）。平台和状态通过参数绑定过滤，列表与 `COUNT(*)` 复用同一条件，因此 `total` 始终是过滤后的总数；结果按 `updated_at` 与编号倒序排列。未知平台或状态、空筛选值和越界分页统一返回 422。分页偏移设置上限可避免超大整数进入 SQLite 后触发未预期错误，同时限制无界偏移扫描。历史 Shopify 执行只依赖数据库记录，连接器当前是否启用不影响只读查询；未启用的连接器只阻止新的 Shopify 动作。

平台执行中心每页请求 20 条服务端筛选结果，提供平台、状态、失败、待对账、已暂停和可售快捷定位，并展示过滤后的总数与页码。请求序号会丢弃较晚返回的旧筛选响应；数据库为空与当前筛选无结果使用不同文案。为避免分页或筛选掩盖已有执行，页面在允许单份或批量提交前会循环读取全部平台、全部状态的执行目录，并检查空页、观察到的总数、无新增和无进展；目录无法完整核对时保持提交锁定。单份、批量、暂停、恢复、对账、重试和库存动作成功后，页面先合并本次操作响应，再刷新当前筛选页与全量目录；服务端记录更新时间不旧于本地操作结果时才清除待合并项，防止较慢的旧响应把界面状态回滚。

适配器只接受 `ApprovedListingPayload` 白名单：SKU、标题、卖点、描述、搜索词和结构化属性。商品原文、事实与 evidence、`source_fields`、审核意见、反馈理由、内部任务信息、Cookie、Authorization 和数据库 URL 都不会发往 Shopify。创建商品时使用确定性 handle `sellerflow-{execution_id}`，将白名单中的标题、转义后的描述 HTML 和状态发送到固定 HTTPS 端点；SKU、搜索词和属性写入单个 JSON metafield。暂停和恢复映射为商品 `DRAFT` 与 `ACTIVE` 状态更新；`ACTIVE` 只代表 Shopify 商品状态，不代表已发布到全部销售渠道。

连接器固定使用 Shopify Admin API `2026-10`。400、401、403、429 及 `userErrors` 按明确拒绝处理；超时、断线、5xx、无效 JSON、顶层 GraphQL 错误、未知状态字段、商品编号或 handle 不一致均按未知结果处理并进入待对账。服务不会自动重放写入，必须先按已保存商品编号或确定性 handle 读回状态。直连管理员令牌与 Client Credentials 的 ID/Secret 互斥；短期令牌只缓存在进程内，写请求遇到 401 时清除缓存但不自动重试，后续人工动作才重新获取。

适配器只在当前进程内维护 Shopify GraphQL 配额预算，从 `extensions.cost.throttleStatus` 读取官方最大值、当前值和恢复速率，并按已观察到的最高实际或请求成本在出站前保守预扣，同时防止并发乱序响应中的旧快照覆盖新余额。429/503 响应携带的 `Retry-After` 支持秒数与 HTTP 日期，冷却时间最长 300 秒；冷却中或预算不足时返回固定明确拒绝，不自动重试，也不把外部等待值写入响应、CSV、审计或日志。该预算不是多实例共享的全局限流器。

第三方错误正文不会进入异常详情、响应或审计；审计只记录固定业务文案和确认后的外部编号。由于尚未使用合法授权的真实 Shopify 测试店完成网络联调，该连接器只通过 `httpx.MockTransport` 验证协议、失败分类、脱敏和对账，不代表生产能力。

本地协议模拟器只实现平台执行当前使用的四个 GraphQL 操作：`productCreate`、`productUpdate`、`productByIdentifier` 和 `SellerFlowProductById`。它只保存商品编号、确定性 handle 和状态，不保存标题、描述、metafield 正文或请求头；默认也不保留请求对象。响应丢失与顶层 GraphQL 错误只能由 Python 对象显式注入，不暴露 HTTP 控制接口，用于验证未知结果进入 `reconciling` 后按 handle 或外部编号读回对账、且不重复发送写命令。模拟店铺仅存在于当前进程内存，重启即清空；合成令牌和域名不会出现在接口响应、CSV、审计或日志中。模拟器证明协议、状态机、幂等、对账和脱敏，不代表真实 Shopify 授权、限流或网络联调；只有本地模拟入口注入 `LocalListingGenerator`，普通入口与真实开发测试店入口仍使用 DeepSeek 模型配置。

### 6.16 库存源同步运行闭环

`POST /api/v1/inventory-sync/runs` 只接受具备执行写权限的请求。`source` 只允许 1 至 64 位字母、数字及 `._-`，不接收 URL 或凭据格式；`idempotency_key` 只允许 1 至 128 位字母、数字及 `._:-`；启用认证时操作人由可信会话覆盖。应用默认没有注入库存源适配器，此时接口在写入运行前返回 503，不消耗幂等键。当前没有真实 ERP/仓库连接器，也没有启用真实适配器的部署配置；测试或后续连接器只能通过 `create_app(inventory_source_adapter=...)` 显式注入协议实现。

适配器存在时，服务先原子写入 `pending` 运行和 `inventory_sync_requested` 事件，再标记 `running` 并读取一次完整快照。同键、同来源且同操作人的重放直接返回原运行，不再访问适配器；来源或操作人变化返回 409。适配器抛出异常、返回值不符合快照协议或超过 500 条上限时，本次运行记为失败且不应用任何库存规则；响应、数据库和统一审计只保留固定中文说明，不保留底层异常、数据库 URL、授权信息或外部响应正文。

服务逐条校验 SKU 长度与控制字符、库存整数范围，并把同一快照内重复出现的有效 SKU 全部标为失败；合法且唯一的条目复用既有 `batch_update_inventory` 规则，未知或归属不唯一的 SKU 保持 `skipped`。逐项意图在执行规则前落盘，最终统计、逐项结果和 `inventory_sync_completed`、`inventory_sync_partial_failed` 或 `inventory_sync_failed` 事件在同一事务收口。自动暂停与补货恢复仍只作用于 sandbox 执行任务，人工暂停保护和既有平台动作幂等语义不变。

`POST /api/v1/inventory-sync/runs/{run_id}/retry` 允许把 `failed` 或 `partial_failed` 运行作为原运行，以 `idempotency_key`、`actor` 和 `reason` 请求受控重试。其他状态返回 409，原运行不存在返回 404；非法标识、控制字符、空白原因或额外字段返回 422，尤其是客户端不能指定或改写来源。启用认证时可信会话覆盖请求操作人。`reason` 只校验至少两个非空白字符和控制字符边界，不写入运行、事件、审计或响应。

重试不会改写原运行、逐项结果或不可变事件，而是创建一条 `pending` 新运行并把 `retry_of_run_id` 指向原运行；新运行继承原运行的 `source`，重新读取完整库存快照并复用既有规则执行链。相同重试幂等键、原运行和可信操作人的重放返回同一新运行，不再次调用适配器；同一键跨原运行、操作人或普通同步请求复用返回 409。未注入适配器时在写入重试前返回 503，不消耗幂等键。适配器和规则异常继续只产生固定中文说明，重试审计只展示固定摘要。

Alembic `20261231_0013` 为 `inventory_sync_runs` 增加可空 `retry_of_run_id` 自引用外键及索引，不修改既有运行、逐项结果或事件；降级移除该索引、外键和列。`20261231_0012` 创建的库存同步运行、逐项结果和不可变事件表仍保持兼容，既有库存观察、规则版本和平台执行记录不受影响。

### 6.17 库存规则只读批量预演

`POST /api/v1/inventory-rules/sandbox-low-stock-pause/preview` 使用 `POST` 承载批量输入，但语义严格只读。候选请求包含 `enabled`、`threshold` 和 1 至 500 条 `items`；阈值范围为 0 至 1,000,000，每条输入包含 1 至 100 个字符且不含控制字符的 `sku` 和 0 至 10,000,000 的整数 `quantity`，未知字段被拒绝。接口复用 `Permission.RULE_WRITE` 和现有 CSRF 校验，启用认证时当前只有管理员可调用。

服务通过只读数据库连接按 SKU 批量读取 `platform_executions` 快照，再按输入顺序模拟 `would_pause`、`would_resume`、`unchanged` 或 `skipped`。低库存且任务为 `active` 时预计暂停；库存高于阈值且任务此前由库存规则暂停时预计恢复；人工暂停始终不自动恢复；候选规则停用时，归属明确的 `active` 或 `paused` 任务保持原状态。没有执行任务、输入 SKU 重复、多个 `active` 或 `paused` 任务归属不唯一，以及任务不在这两个状态时均跳过；重复 SKU 的整组输入一起跳过，避免同一库存事实采用多个数量。响应固定返回 `read_only: true`、汇总计数和逐项 `projected_status`，该状态只是模拟结果。

预演不会创建或修改规则版本、库存观察、执行任务、执行动作或审计事件，也不会调用平台适配器。新数据库尚无执行表时按没有任务处理；旧 SQLite 执行表缺少 `paused_by_inventory` 列时按人工暂停处理。两种回退都只读，不执行建表或补列迁移。接口的 422 响应只保留白名单 `type`、`loc`、`msg` 和固定中文说明，未知字段名与原始输入值不会回显。该预演仍不连接真实 ERP 或仓库，不能替代 M3-05 的真实数据源接入与生产验证。

### 6.18 季节性暂停与恢复窗口

`POST /api/v1/executions/seasonal/apply` 是按需手动触发的规则窗口，不是后台定时任务。`schedule_key` 只允许 1 至 64 位 ASCII 字母、数字及 `._:-`；`execution_ids` 接受 1 至 100 个不重复的安全编号；`starts_at` 与 `ends_at` 必须带时区且前者早于后者，服务端统一转换为 UTC 后按当前 UTC 时间判定 `before_start`、`in_pause` 或 `after_end`。启用认证时操作人由可信会话覆盖客户端提交值。

开始前只读返回 `unchanged`，不产生平台动作；暂停窗口内只暂停 `active` 商品；窗口结束后只恢复由当前计划键暂停且仍满足库存安全条件的商品。人工暂停、库存规则暂停和其他季节计划暂停均不会被接管或恢复。库存规则启用且已记录库存不高于阈值时，季节计划不会恢复商品；批量中的单条缺失任务返回 `skipped`，明确失败只影响该项，不阻断后续条目。

每条执行任务以执行编号、计划编号和 UTC 起止时间派生确定性的 `seasonal-pause-*` 与 `seasonal-resume-*` 幂等键，复用既有动作和审计状态机，不新增数据库迁移。平台明确拒绝、未配置连接器或本地动作冲突时返回固定中文说明，底层异常不会进入响应、动作记录或统一审计；结果未知时返回 `reconciling` 并要求调用既有 `/api/v1/executions/{id}/reconcile`，不会自动重发写入。对账后若原暂停动作仍是未知，季末会保守跳过自动恢复，避免把来源不明的暂停误当成当前计划动作。

### 6.19 库存健康与补货待办只读视图

`GET /api/v1/inventory-health` 复用 `execution:read` 权限，把已有执行任务和当前 sandbox 库存规则投影为只读健康视图。接口支持 `issue_filter`、`limit`（1 至 100，默认 20）和 `offset`（不小于 0，默认 0）；清单按 `updated_at DESC, id DESC` 稳定排序。该查询使用只读数据库连接，不调用平台适配器、不访问 ERP 或仓库、不改变执行状态，也不创建表、列或默认规则版本。

查询同时返回规则基线、全量摘要与筛选后的当前页。规则表不存在或尚无版本时，只读视图以 `rule_enabled=true`、`threshold=0` 作为展示默认值，不向规则表补写版本；旧 SQLite 执行表缺少 `inventory_quantity` 或 `paused_by_inventory` 列时分别按未上报和 `false` 降级。`summary` 始终统计全部执行任务，不受 `issue_filter` 和分页影响：`reported_inventory` 统计库存已上报记录，`unreported_inventory` 统计库存为空记录，`zero_stock` 统计库存为 0 记录，`active_stock_total` 只累加可售且已上报记录，`at_or_below_threshold` 统计所有库存不高于当前阈值的已上报记录，`inventory_rule_paused` 只统计已暂停且由库存规则暂停的任务，`manual_paused` 只统计已暂停且非库存规则暂停的任务。

问题标签按确定性顺序计算：库存为空为 `unreported_inventory`；已上报且库存为 0 为 `zero_stock`；库存不高于阈值为 `low_stock`，即使规则已停用也保留；已暂停且 `paused_by_inventory=true` 为 `inventory_rule_paused`，否则为 `manual_paused`。一个任务可同时带多个标签。列表项只返回 `id`、`listing_task_id`、`listing_version`、`sku`、`platform`、`external_id`、`status`、`inventory_quantity`、`paused_by_inventory`、`updated_at` 和 `issues`，不返回操作人、幂等键、错误正文、动作、审计事件或数据库信息。前端库存中心直接调用该接口，不再逐页拉取执行列表后自行汇总。

该视图只是现有 sandbox 执行与规则数据的只读投影，不代表真实 ERP/仓库已经接入，也不把 M3-05 标记为完成。

### 6.20 发布前确定性预检

`POST /api/v1/executions/preflight` 复用 `Permission.EXECUTION_WRITE`、可信会话和既有写请求 CSRF 校验。`platform` 默认 `sandbox`，只允许 `sandbox` 或 `shopify`；`listing_task_ids` 接受 1 至 50 个非空、不重复且仅含 1 至 100 位字母、数字及 `._:-` 的任务编号，未知字段一律拒绝。接口自身不写业务数据，因此未批准的评审角色和只读审计角色仍返回 403；匿名请求返回 401，缺少或无效 CSRF 返回 403。参数校验失败返回 422，响应只保留白名单 `type`、`loc`、`msg` 和固定中文原因，不回显输入值、未知字段名、异常正文或完整请求体。

预检按请求顺序逐项检查审核任务是否存在、是否处于已批准状态、批准版本是否仍为当前版本、同一定稿是否已有 `submitting`、`active`、`pausing`、`paused`、`resuming` 或 `reconciling` 有效执行，以及目标平台是否在当前进程显式装配可用适配器；`sandbox` 始终可用，`shopify` 仅在注入连接器时可用。通过上述门禁的当前批准定稿还要复用正式提交前的转换逻辑构造 `ApprovedListingPayload`，验证 SKU、标题、卖点、描述、搜索词和结构化属性白名单是否完整。不存在的任务按约定返回 HTTP 200，并在对应项中给出 `listing_task_not_found`，不中断其他任务检查。

逐项问题代码和原因固定为：

- `listing_task_not_found`：`审核任务不存在`
- `listing_task_not_approved`：`审核任务尚未批准`
- `approved_version_not_current`：`已批准版本不是当前版本`
- `effective_execution_exists`：`该草稿已有有效执行任务`
- `platform_unavailable`：`目标平台未装配可用适配器`
- `approved_payload_invalid`：`定稿无法构造可提交的平台白名单载荷`

响应的顶层 `submittable` 等于全部条目结论的逻辑与；每个条目按请求顺序返回任务编号、布尔结论和结构化问题列表。有效执行按同一定稿跨平台判定，只有 `failed` 不阻断；平台不可用和其他问题可以同时出现在同一条目中，前端固定优先展示完整、确定性的问题摘要。该接口不返回草稿文案、商品原文、事实依据、提示词、审核意见、执行编号、适配器配置、Authorization、Cookie、数据库 URL、密钥或完整请求体。

预检严格只读：服务和存储层使用只读连接读取最小任务快照与有效执行编号，不创建或修改执行任务、动作、事件、审计或幂等键，不调用任何平台适配器方法，也不生成要提交给平台的内容。数据库文件不存在时按没有任务处理且不创建空文件；表或列缺失时只读降级，不建表、补列或执行迁移。任务查询只读取编号、状态、SKU、当前/批准版本和已批准草稿 JSON，不调用会加载原文、事实与审核历史的完整详情查询。

前端 `preflightExecutions()` 只发送 `platform` 与 `listing_task_ids`；`executionPreflight.ts` 严格校验平台、数量、顺序、字段集合和布尔关系，丢弃后端自由文案并只展示前端固定中文，未知代码折叠为统一阻断项。单份执行中心在正式提交前展示预检结论，阻断时不生成幂等键、不调用提交接口；切换平台或任务会立即清除旧结论并忽略迟到响应。批量面板将所选任务按原顺序稳定拆为最多 50 项一片，全部预检完成后才进入既有五份并发正式提交，阻断项不会进入继续列表。预检网络或协议异常时零正式提交。

正式提交接口的行为与幂等语义保持不变。只有客户端已保存旧幂等键，且再次预检的唯一问题是 `effective_execution_exists` 时，才允许继续调用原正式提交接口读回同一次尝试的结果；只要同时存在版本失效、审核状态或白名单等其他问题，就继续阻断并清除旧键。该能力不新增数据库迁移，也不改变库存、规则、库存同步或季节窗口逻辑。

## 7. 当前 API

| 方法与路径 | 成功结果 | 常见错误 |
| --- | --- | --- |
| `GET /health/live` | 200，进程存活 | - |
| `GET /health/ready` | 200，当前版本无外部就绪依赖 | - |
| `POST /api/v1/auth/change-password` | 200，验证当前密码后改密并撤销本人全部会话 | 400 当前密码错误；403 未登录/CSRF/权限不足；422 弱密码或与当前密码相同 |
| `POST /api/v1/auth/users/{user_id}/reset-password` | 200，管理员重置其他账号并撤销目标全部会话 | 403 非管理员/CSRF；404 目标不存在；409 管理员自重置；422 弱密码、原因缺失或与旧密码相同 |
| `POST /api/v1/listing-drafts` | 200，保存后的任务详情 | 422 输入无效；502 模型或依据异常；503 缺模型凭据 |
| `GET /api/v1/listing-drafts` | 200，按文本、状态、来源、风险、缺失、负责人、优先级、逾期及排序组合查询并分页 | 422 查询参数、来源、优先级、排序或状态无效 |
| `GET /api/v1/listing-drafts/{task_id}` | 200，任务详情与历史 | 404 任务不存在 |
| `GET /api/v1/listing-drafts/{task_id}/versions` | 200，全部不可变版本及按版本归类的操作事件 | 404 任务不存在 |
| `GET /api/v1/listing-drafts/{task_id}/versions/{version}` | 200，指定版本的草稿、事实和检查报告 | 404 任务或版本不存在；422 版本号无效 |
| `POST /api/v1/listing-drafts/{task_id}/versions/{version}/restore` | 200，追加新版本并返回更新后的任务详情 | 404 任务或版本不存在；409 非待审核或来源为当前版本；422 原因/引用无效 |
| `POST /api/v1/listing-drafts/{task_id}/revisions` | 200，从已批准定稿创建新的待审核修订任务 | 404 任务不存在；409 未批准或版本不一致；422 原因无效 |
| `POST /api/v1/listing-drafts/{task_id}/source-revisions` | 200，用更新后的商品资料重新生成并派生待审核任务，写入来源谱系 | 404 任务不存在；422 名称和原文未变化或输入无效；502 模型失败或输出无法核验；503 缺模型凭据 |
| `PUT /api/v1/listing-drafts/{task_id}/assignment` | 200，更新负责人并追加 assigned/unassigned 事件 | 404 任务/账号不存在；403 越权认领；409 已批准或负责人未变化 |
| `PATCH /api/v1/listing-drafts/{task_id}/plan` | 200，更新优先级/截止时间并追加 plan_updated 事件 | 404；403 无审核编辑权限；409 已批准或值未变化；422 非法/空计划、无时区或过去截止时间 |
| `PATCH /api/v1/listing-drafts/{task_id}` | 200，更新后的任务详情 | 404；409 已关闭；422 草稿或事实引用无效 |
| `POST /api/v1/listing-drafts/{task_id}/review` | 200，通过或退回后的任务详情 | 404；409 重复审核；422 退回原因缺失 |
| `POST /api/v1/listing-drafts/{task_id}/reopen` | 200，重开后的待审核任务详情 | 404；409 任务不是已退回状态；422 原因无效 |
| `GET /api/v1/listing-drafts/{task_id}/export?format=json` | 200，已批准定稿的 JSON 或 CSV 附件 | 404；409 未批准或定稿版本不一致；422 格式无效 |
| `POST /api/v1/listing-drafts/batch-export` | 200，1 至 100 个已批准定稿的批量 CSV/JSON 附件 | 404 有任务不存在；409 有任务未批准；422 空/重复/超量/格式无效 |
| `POST /api/v1/listing-drafts/{task_id}/feedback/issues` | 200，追加有效问题或误报判断后的任务详情 | 404；409 当前版本无此问题；422 请求无效 |
| `POST /api/v1/listing-drafts/{task_id}/feedback/missed` | 200，记录疑似漏报后的任务详情 | 404；422 请求无效 |
| `GET /api/v1/review-metrics/summary?scope=real_trial` | 200，默认仅统计真实试用；`internal` 和 `all` 用于内部验证及总量核对 | 422 scope 无效 |
| `GET /api/v1/review-metrics/trends` | 200，UTC 日/周桶分页趋势、样本状态与完整范围元数据 | 401；403 缺少 `listing:read`；422 范围、时间、分桶或分页无效 |
| `GET /api/v1/review-metrics/trends/export` | 200，带 UTF-8 BOM、中文表头和公式保护的完整趋势 CSV | 401；403 缺少 `listing:read`；422 范围无效或超过 366 桶 |
| `POST /api/v1/review-sla/scan` | 200，管理员按阈值扫描并幂等生成站内提醒，返回各阶段新建数与幂等跳过数 | 401 未认证；403 非管理员或 CSRF 无效；422 阈值越界或含未知字段 |
| `GET /api/v1/review-sla/notifications` | 200，按稳定顺序分页返回当前用户自己的提醒及全局未读数 | 401 未认证；422 `unread_only/limit/offset` 无效 |
| `POST /api/v1/review-sla/notifications/{notification_id}/read` | 200，接收人幂等标记已读并返回提醒记录 | 401 未认证；403 角色权限不足或 CSRF 无效；404 提醒不存在或不属于当前用户 |
| `POST /api/v1/executions/listings` | 200，提交后的执行任务；`platform` 支持 `sandbox` 和 `shopify`，默认 `sandbox` | 404 审核任务不存在；409 未批准、幂等键冲突或跨平台复用；422 请求无效；503 目标平台连接器未配置 |
| `POST /api/v1/executions/preflight` | 200，只读返回按请求顺序排列的 1 至 50 项可提交结论、稳定问题代码与固定中文原因 | 401 未认证；403 缺 CSRF 或缺少 `execution:write`；422 平台、编号列表、重复/空编号或未知字段无效，错误不回显输入 |
| `GET /api/v1/executions` | 200，按可选平台与状态筛选后的执行分页列表，`total` 为过滤后总数 | 401 未认证；403 缺少 `execution:read`；422 平台、状态、分页参数无效 |
| `GET /api/v1/executions/{id}` | 200，执行详情 | 404 执行任务不存在 |
| `GET /api/v1/executions/platforms` | 200，仅返回 sandbox 与 shopify 的平台标识和当前可用状态 | 401 未认证；403 缺少 `execution:read` |
| `POST /api/v1/executions/{id}/pause`、`/resume`、`/reconcile` | 200，更新后的执行状态、动作和审计事件 | 404；409 当前状态不允许或幂等键冲突 |
| `POST /api/v1/executions/{id}/retry` | 200，追加新动作、原因和审计后的执行详情 | 404；409 没有明确失败动作、已有替代执行或幂等键冲突；422 请求或原因无效 |
| `POST /api/v1/executions/{id}/inventory` | 200，更新库存并按规则暂停或恢复 | 404；409 中间状态或幂等键冲突；422 数量无效 |
| `POST /api/v1/executions/inventory/batch` | 200，逐 SKU 返回规则决策与原因 | 422 清单无效；未知或归属不唯一 SKU 以 skipped 返回 |
| `POST /api/v1/inventory-rules/sandbox-low-stock-pause/preview` | 200，只读返回候选参数下的汇总与逐项模拟决策，`read_only` 恒为 `true` | 401 未认证；403 缺 CSRF 或权限不足；422 数量、阈值、SKU、清单或未知字段无效，错误不回显输入值 |
| `POST /api/v1/executions/seasonal/apply` | 200，按 UTC 阶段逐项返回季节计划结果 | 401 未认证；403 缺少执行写权限或 CSRF 无效；422 计划标识、编号或时间窗口无效 |
| `GET /api/v1/inventory-health` | 200，返回当前规则基线、全量库存摘要和按问题筛选分页的补货待办 | 401 未认证；403 缺少 `execution:read`；422 问题标签、分页参数无效 |
| `POST /api/v1/inventory-sync/runs` | 200，注入适配器后持久化运行并返回逐项规则结果 | 403 未登录/CSRF/权限不足；409 幂等键语义冲突；422 标识或操作人无效；503 未配置库存源适配器 |
| `POST /api/v1/inventory-sync/runs/{run_id}/retry` | 200，为失败或部分失败运行创建带谱系的新运行并返回逐项规则结果 | 403 未登录/CSRF/权限不足；404 原运行不存在；409 原状态不可重试或幂等键冲突；422 编号/操作人/原因无效或携带额外字段；503 未配置库存源适配器 |
| `GET /api/v1/inventory-sync/runs` | 200，按最近更新时间分页返回同步运行摘要 | 422 分页参数无效 |
| `GET /api/v1/inventory-sync/runs/{run_id}` | 200，返回单次同步运行和逐项结果 | 404 同步运行不存在 |
| `GET /api/v1/audit-events` | 200，统一审计事件分页 | 422 筛选格式或时间范围无效 |
| `GET /api/v1/audit-events/export` | 200，带 UTF-8 BOM 的 CSV | 422 筛选无效或超过 10,000 条导出上限 |

交互式接口文档位于后端 `/docs`。

## 8. 安全与信任边界

- 商品原始资料和模型输出均视为不可信输入。提示词要求模型忽略资料中类似指令的文本，输出还要经过结构和依据校验。
- 数据来源由提交人声明，系统当前不能独立证明资料真实或已获授权；真实试用批次只提供分组与审计线索，不替代数据授权检查。
- `DEEPSEEK_API_KEY` 从环境变量或本地 `.env` 读取；`.env` 被 Git 忽略，代码、日志和响应中不写入密钥。
- 访问日志使用固定白名单字段并限制路径长度；`Authorization`、`Cookie`、CSRF、数据库 URL、DeepSeek 密钥、商品原文、提示词正文和完整请求体都不进入访问日志，外部请求编号在记录前先校验字符与长度。
- SLA 站内提醒与统一审计同样只保存固定模板中的 SKU、UTC 截止时间和提醒阶段，不保存商品名称、商品原文、提示词正文、密钥、完整请求体或请求头；通知列表和已读操作按认证用户编号隔离，非接收人不能探测提醒归属。
- 审核写操作使用服务端可撤销会话和角色权限，并由认证身份覆盖请求中的本地操作人字段；本地密码变化会撤销全部目标会话并清除目标锁定，管理员不能无当前密码自重置。当前身份仍限于本地账号和单机部署，外部身份、多租户和生产 HTTPS 部署继续由 M1-10 推进。
- 库存同步接口校验来源和幂等键字符边界，启用认证时覆盖客户端操作人；重试原因只校验而不持久化，适配器异常与规则执行异常只写入固定中文失败说明，不持久化原始异常、凭据或完整快照。统一审计只展示同步事件固定摘要，不暴露来源标识、幂等键或重试原因。
- 库存规则预演只读取脱敏执行快照并返回固定枚举、编号和中文说明，不保存请求体或逐项输入。未知字段在 422 中既不回显字段名也不回显字段值，避免把误填的数据库 URL、Authorization 或密钥带入响应。
- 季节窗口接口校验计划标识、执行编号、时区和数量边界，启用认证时覆盖操作人；平台明确拒绝或未配置连接器时只返回固定中文说明，不保存底层异常。结果未知必须显式对账，批量处理不会因单条失败跳过其余条目。
- 库存健康接口使用只读连接和严格响应白名单，不返回操作人、幂等键、错误正文、动作记录、审计事件或数据库配置；缺失表和旧列只在内存中降级，不因查看健康页面创建表结构或补写默认规则。
- SQLite 只适用于单机试运行，不提供生产级并发、备份和审计留存保证。
- 审核通过只形成内部定稿，不会自动提交平台。普通入口只装配内存模拟平台；本地 Shopify 协议模拟器与真实开发测试店连接器都只能由显式入口或依赖注入启用，后者尚未完成真实测试店联调，两者都不属于生产能力。
- Shopify 开发测试店配置只由显式入口从 `SHOPIFY_*` 环境变量或本地 `.env` 读取。访问令牌和 Client Secret 使用进程内秘密值保存，不写入数据库、能力接口响应、CSV、审计或日志；能力接口仅返回平台标识和布尔值，外部请求只携带已批准草稿白名单。
- 本地 Shopify 协议模拟器使用固定合成配置且不打开真实网络连接，必须显式调用独立应用工厂才会装配；它不把占位令牌、域名、请求正文或故障控制暴露给接口、CSV、审计或日志。
- 平台超时、断线或响应不一致时进入 `reconciling`，必须显式读回对账，不会自动重试外部写入；401 只在后续人工动作时重新获取 Client Credentials 令牌，429/配额不足也只在冷却或预算恢复后由新动作重新发起。

## 9. 后续演进点

- **M1 继续完善**：根据真实试用中记录的误报、有效问题和漏报逐条调整完整性及合规规则；类目规则必须有目标平台官方要求和真实样本支撑，再用新样本回归。
- **M1-10 生产硬化**：已接入本机 PostgreSQL 与数据迁移；仍需版本化 DDL 迁移、连接池、自动备份恢复、多租户、HTTPS 和部署。
- **M2 平台执行**：已建立适配器协议、模拟平台、执行状态、幂等命令、对账与审计，并提供显式本地 Shopify 协议模拟器、真实开发测试店连接器、能力查询和前端平台选择；仍需合法测试店真实联调、生产平台授权与发布范围控制、限流监控和生产部署能力。
- **M3 自动上下架**：已在 sandbox 实现库存为 0 自动暂停、补货仅恢复规则暂停商品、人工暂停保护，并具备库存健康只读汇总、问题筛选、补货待办分页、库存源适配器协议、同步运行持久化、幂等重放、失败运行受控重试与谱系、逐项隔离、统一审计和候选规则只读批量预演；同时具备手动触发的季节暂停/恢复窗口、按 UTC 判定阶段、按来源恢复保护、低库存阻断和未知结果保守对账边界。默认未配置适配器时返回 503；仍未实现后台调度器。M3-05 仍未完成，真实 ERP/仓库连接器、账号授权、生产规则配置和真实平台自动执行均待后续提供资料并实现。
