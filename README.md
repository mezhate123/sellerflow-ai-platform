# SellerFlow AI Platform

CommerceOps AI Service：一个面向电商运营的独立 Python 执行微服务。

> 当前处于 **M1 AI 上架助手开发阶段**。后端审核任务闭环和 React 审核工作台已可本地运行；另提供显式启用的 Shopify 开发测试店连接器，但尚未完成真实授权测试店联调，实际进度和已完成范围以 [docs/status.md](docs/status.md) 为准。

开工前先阅读 [协作约定](AGENTS.md)、[项目进度与当前计划](docs/status.md) 和 [产品方向与里程碑](docs/milestones.md)。实际做到哪一步、哪些检查已通过，以进度台账为准。

## 仓库治理

本仓库按企业协作规范运行：`main` 只承载治理基线和经验证的发布版本，当前阶段不放应用代码；`develop` 是默认集成分支。所有应用代码从短生命周期任务分支通过 PR 合入 `develop`，发布时再通过发布 PR 合入 `main`。

详见 [贡献与 PR 流程](CONTRIBUTING.md)、[仓库治理](docs/governance.md)、[治理 ADR](docs/adr/0001-branch-and-pr-governance.md) 和 [安全策略](SECURITY.md)。

## 为什么需要它

上游 ERP、运营后台或 Agent 提供商品事实与运营意图。SellerFlow AI 负责证据化评估、AI 内容生成、独立风险审查、人工审批，以及可审计、可恢复的外部平台动作。模型提出建议，确定性规则决定是否允许，持久化工作流保证执行可靠，工具网关控制外部副作用。

## AI 上架草稿

第一版流程接收一份商品资料，调用 DeepSeek 整理商品事实并生成 Amazon US 英文上架草稿，再由本地规则核对依据、缺失字段和风险文案，最后把草稿和检查报告保存为 SQLite 中的待审核任务。运营可以修改草稿、查看风险、通过或退回；系统不连接店铺，也不执行真实上架。

1. 配置模型凭据。可以复制 `.env.example` 为 `.env` 后填入真实密钥，或直接设置环境变量：

   ```powershell
   $env:DEEPSEEK_API_KEY = "你的密钥"
   ```

   默认模型为 `deepseek-flash`，可通过 `DEEPSEEK_MODEL`、`DEEPSEEK_BASE_URL` 和 `DEEPSEEK_TIMEOUT_SECONDS` 调整。`.env` 已被忽略，不要把真实密钥写进仓库。

2. 启动服务：

   ```powershell
   uv run --frozen uvicorn sellerflow.main:app --reload
   ```

3. 在 `http://127.0.0.1:8000/docs` 打开接口文档，找到 `POST /api/v1/listing-drafts` 并提交 `examples/thermos_bottle.json`；也可以在当前 PowerShell 直接运行：

   ```powershell
   $body = Get-Content -Raw -Encoding UTF8 -LiteralPath 'examples/thermos_bottle.json'
   $response = Invoke-RestMethod -Method Post `
     -Uri 'http://127.0.0.1:8000/api/v1/listing-drafts' `
     -ContentType 'application/json; charset=utf-8' `
     -Body ([System.Text.Encoding]::UTF8.GetBytes($body)) `
     -TimeoutSec 180
   $response | ConvertTo-Json -Depth 10
   ```

返回内容包含三部分：

- `facts`：从原始资料提取的商品事实，每条都有 `evidence`，服务会核对它是否是原文引用；
- `draft`：英文标题、1 至 5 条卖点、描述、搜索词和属性建议，每段文案通过 `source_fields` 指向支持它的事实；
- `review`：确定性检查结果，包括缺少的核心字段、风险文案和 `requires_human_review: true`。
- `review.issues`：统一检查问题，包含稳定编号、严重级别、建议和处理要求；健康/安全宣称与无条件保证为阻断问题。

返回的任务还包含 `id`、`status`、`current_version`、`original_draft`、`original_review`、`reviewer_name`、`reviewed_at`、`review_comment` 和按时间排序的 `history`。AI 原稿固定保存为版本 1，每次人工保存都会追加新版本，模型输出或保存失败时不会写入半成品任务。

审核队列支持组合查询：`q` 对 SKU 和商品名称做不区分大小写搜索；`data_source` 按真实试用、构造样例、测试或历史未分类筛选；`has_risk=true|false` 按风险文案数量筛选；`has_missing_fields=true|false` 按缺失核心字段筛选；`priority=low|normal|high|urgent` 按优先级筛选；`overdue=true|false` 只返回服务端判定为逾期或未逾期的任务；`sort=updated_desc|updated_asc|risk_desc|missing_desc|due_asc|priority_desc` 控制排序。`total` 始终是组合过滤后的总数，再按 `limit/offset` 分页，SQLite 与 PostgreSQL 使用同一语义。

缺少 `DEEPSEEK_API_KEY` 时接口返回 HTTP 503；模型服务失败或输出不合法、依据无法核对时返回 HTTP 502。该接口当前只实现通用完整性与风险用语检查，不替代平台类目资质审核。
风险规则会扫描标题、卖点、描述、搜索词和结构化属性。`food-grade`、`food-safe`、`BPA-free`、`LFGB-certified` 等食品接触或材质安全宣称会阻断通过，直到草稿删除该措辞或审核人补充可核验依据并记录处理结论；规则依据、构造样例暴露的漏报和维护门槛见 [合规规则目录](docs/listing-compliance-rules.md)。

审核任务接口：

| 方法与地址 | 用途 |
| --- | --- |
| `POST /api/v1/listing-drafts` | 生成、核验并保存一份待审核任务，响应含任务编号和版本信息 |
| `POST /api/v1/listing-drafts/batch` | 批量导入 1 至 50 个商品资料，逐条返回生成成功或失败结果 |
| `GET /api/v1/listing-drafts?status=needs_review` | 分页查询审核队列；支持 `q` 搜索 SKU/商品名，以及来源、风险、缺失、排序组合筛选 |
| `GET /api/v1/listing-drafts/{task_id}` | 读取当前草稿、AI 原稿、检查报告和操作历史 |
| `GET /api/v1/listing-drafts/{task_id}/versions` | 查看全部不可变草稿版本及每版关联的修改、审核和重开事件 |
| `GET /api/v1/listing-drafts/{task_id}/versions/{version}` | 读取指定历史版本的草稿、事实和检查报告用于对照 |
| `POST /api/v1/listing-drafts/{task_id}/versions/{version}/restore` | 填写原因，把历史版本恢复成新的待审核草稿版本 |
| `POST /api/v1/listing-drafts/{task_id}/revisions` | 从已批准定稿复制出新的待审核修订任务，记录来源任务/版本和原因 |
| `PUT /api/v1/listing-drafts/{task_id}/assignment` | 管理员分配/改派/取消负责人；审核员只能认领或释放自己 |
| `PATCH /api/v1/listing-drafts/{task_id}/plan` | 调整待审核或已退回任务的优先级与截止时间；显式提交 `due_at: null` 取消截止 |
| `POST /api/v1/listing-drafts/{task_id}/comments` | 增加跟进备注，解析 `@username` 并记录启用账号快照 |
| `POST /api/v1/listing-drafts/{task_id}/comments/{comment_id}/resolve` | 标记跟进备注已解决，记录处理人和结论 |
| `GET /api/v1/listing-drafts/workbench/my-work` | 汇总当前用户的分配任务、未解决 @ 提醒和未分配待审核数量 |
| `PATCH /api/v1/listing-drafts/{task_id}` | 提交 `editor_name` 和完整 `draft`，保存人工修改并追加版本 |
| `POST /api/v1/listing-drafts/{task_id}/review` | 提交 `approve` 或 `return`、`reviewer_name`、`comment`；退回必须填写原因 |
| `POST /api/v1/listing-drafts/{task_id}/reopen` | 填写原因，把已退回任务重新放回待审核队列并继续修订 |
| `GET /api/v1/listing-drafts/{task_id}/export?format=json` | 下载已批准内部定稿的 JSON 或 CSV 交接文件；不调用外部平台 |
| `POST /api/v1/listing-drafts/batch-export` | 提交 1 至 100 个已批准任务编号，一次生成多商品 CSV 或 JSON 交接文件 |
| `PUT /api/v1/listing-drafts/{task_id}/issues/{issue_id}` | 对当前版本问题记录接受风险或不适用及理由；操作人来自认证身份 |
| `POST /api/v1/listing-drafts/{task_id}/feedback/issues` | 将当前版本一条检查问题标记为有效问题或误报并填写依据；不解除审批门禁 |
| `POST /api/v1/listing-drafts/{task_id}/feedback/missed` | 记录规则没有发现、但审核人认为应提示的疑似漏报及位置和原文片段 |
| `GET /api/v1/rule-feedback` | 跨任务查看规则反馈线索和最新处置，可按 `open/triaged/all` 筛选 |
| `POST /api/v1/rule-feedback/{feedback_kind}/{feedback_id}/dispositions` | 管理员追加“纳入规则评估”或“不纳入调整”的处置结论和理由 |

待审核任务可以保存修改、通过或退回；通过后任务关闭，重复审核或继续修改返回 HTTP 409。退回后任务默认关闭，但具备审核权限的用户可以填写原因将任务重新打开修订：任务回到待审核队列，当前版本保持不变，原退回人、原因和时间继续留在历史中；后续修改追加新版本，再由审核人处理。审核通过只记录内部审核结论和定稿版本，不调用任何电商平台。数据库默认保存在 `data/sellerflow.db`，可通过 `SELLERFLOW_DATABASE_PATH` 修改；`data/` 已被 Git 忽略。

工作台“版本时间线与修订对照”把 AI 原稿和每次人工保存展示为不可变版本卡片，并把创建、修改字段、退回、重开和通过事件归到对应版本。运营可以选择任意基准版本和目标版本，并排查看标题、卖点、描述、搜索词、结构化属性以及缺失/风险数量变化。历史 GET 接口只读；待审核任务另可填写原因把历史版本恢复为下一版新草稿，系统重新核对事实引用并运行当前规则，记录来源版本、原因、操作人和时间。恢复不覆盖旧版本，已批准或已退回任务不能直接恢复，也不能绕过审批。

已批准定稿可以在工作台下载 JSON 或 CSV。JSON 使用带 `export_schema_version: 1` 的稳定白名单结构；CSV 使用 UTF-8 BOM 中文表头和公式注入保护。文件只包含定稿标题、卖点、描述、搜索词、属性及必要审核元信息，不包含供应商原文、内部事实引用、版本或操作历史。待审核、已退回和定稿版本不一致的任务返回 409；导出不会修改任务，也不会写入任何外部平台。设计见 [ADR 0010](docs/adr/0010-approved-listing-export.md)。

已批准定稿还可通过“发起新修订任务”进入下一版：填写修订原因和可选新 SKU，系统复制定稿为新的待审核任务 v1，按当前规则重新检查并记录来源任务/版本。原已批准任务和导出结果保持不变，不能直接在定稿上编辑。

“已通过”队列支持跨页勾选多个定稿，再生成一份批量 CSV（每个商品一行）或 JSON（`item_count` 加 `items`）。后端按请求顺序校验并导出 1 至 100 个任务；混入未批准、不存在或重复编号时整批拒绝，不会悄悄生成缺行的半份交接文件。批量格式复用单任务的白名单与 CSV 公式保护，不增加外部平台动作。资料批量导入支持 JSON 数组、JSON Lines 和 CSV 表格，CSV 可使用引号内逗号/换行；前端每五条分批处理并持续显示进度，可在当前批次结束后停止，后续只重试失败或尚未处理的 SKU，不会重复成功项，并提供 CSV/JSON 模板下载。

待审核和已退回任务支持负责人分配：管理员可从启用中的管理员/审核员里分配、改派或取消；审核员只能认领未分配任务给自己，或释放自己负责的任务，不能抢占他人任务。队列可按“我的待办/未分配/全部负责人”筛选，任务卡与详情显示负责人，分配事件进入操作历史和统一审计。已批准定稿不能改派。

待审核和已退回任务还带有计划信息：`priority` 为 `low`、`normal`（默认）、`high` 或 `urgent`，可选 `due_at` 必须携带时区并统一转换为 UTC ISO 保存；新设置或修改的截止时间必须晚于服务端当前时间。`PATCH /{task_id}/plan` 可只改优先级、设置/移动截止时间或提交 `due_at: null` 取消，已批准定稿返回 409。每次调整写入 `plan_updated` 审核事件及统一审计，保存操作人、时间和旧/新优先级、旧/新截止时间，不改变草稿版本或审核状态。

任务摘要、详情、个人工作台和队列都返回 `priority`、`due_at`、`is_overdue`。`is_overdue` 由服务端按当前 UTC 时间统一计算：仅待审核或已退回且截止时间已过的任务为 true；已批准定稿结束 SLA，不会因历史截止时间继续标记逾期。队列和个人工作台只展示服务端结果，不根据浏览器时钟自行判断。

阻断问题未处理时后端拒绝通过；处理结论必须填写理由并记录当前草稿版本、可信操作人和时间。重新保存草稿时，仍然存在且编号不变的问题继承处理结论，被修改掉的问题自然消失。警告问题不会单独阻断通过，但审核人仍可明确记录接受风险或不适用。

审核工作台的“试用反馈与规则质量”区域用于记录规则复盘意见。审核人可以逐条确认规则提示是有效问题还是误报，也可以单列现有规则没有发现的疑似漏报；已关闭任务仍可补充证据。反馈与任务版本、认证账号和时间绑定，只追加不覆盖，不会修改草稿、审核结论或自动解除阻断门禁。总览中的误报率只统计已明确判断的问题，尚无反馈时显示“待反馈”；有效问题数只统计明确确认的记录，漏报数表示待评估线索，不直接代表违规成立。

顶部“规则反馈”页面把分散在各任务中的有效/误报判断和疑似漏报集中成待处置队列。审核人、运营和审计等角色可以查看线索并打开来源任务；只有具备规则写权限的管理员可以填写理由，标记“纳入规则评估”或“不纳入调整”。处置记录只追加不覆盖，改判保留旧结论，任务详情显示最新结果，每次处置同时进入统一审计。排队线索按“同一问题的最新判断”展示，较早判断仍保留在原任务历史中。该页面不直接修改规则配置、草稿或审批门禁，实际规则调整仍需结合真实商品、平台要求、回归样例和代码评审完成。

新任务必须选择资料真实来源：`real_trial`（真实且获授权的商品试用）、`constructed_sample`（构造样例）或 `test`（测试）。未声明来源的旧客户端按构造样例保存；真实试用必须同时填写试用批次，另外两类不能携带批次。迁移前已经存在的任务保持 `legacy_unclassified`，不会追认为真实试用。

`GET /api/v1/review-metrics/summary` 默认只返回明确标记为 `real_trial` 的任务及其版本、编辑和反馈；可用 `scope=internal` 查看构造样例与测试的内部规则验证，或 `scope=all` 查看全部。响应同时给出数据库中四种来源各自的任务数，筛选前后口径清楚可见。总览默认展示真实试用指标；没有真实任务时显示 0 样本和其余来源数量，不把构造样例算作试点效果。当前真实资料和真实试用任务仍为 0。

`GET /api/v1/review-metrics/trends` 在相同来源口径上按 UTC 日桶或周一 00:00 UTC 开始的周桶返回分页趋势，`from` 含边界、`to` 不含边界；`GET /api/v1/review-metrics/trends/export` 导出完整范围的安全 CSV。接口沿用 `listing:read` 权限，查询最多 730 天、单次导出最多 366 桶，非法参数返回固定中文 422。无样本桶明确标记 `sample_status=no_samples`，没有问题分类、已完成周期或人工编辑时对应平均值/误报率返回 `null`，不会伪造 0% 误报率或趋势改善。CSV 使用 UTF-8 BOM 和中文表头并防护公式注入，响应与文件都不输出商品原文、提示词、完整反馈理由、操作人或凭据。当前统一审计为只读业务投影，暂无通用追加日志，因此这两个接口尚不写导出安全事件。

设计取舍见 [ADR 0007](docs/adr/0007-review-trial-feedback.md) 和 [ADR 0008](docs/adr/0008-task-provenance-and-metrics.md)。

## 平台执行与 Shopify 开发测试店

审核通过后，当前版本默认把内部定稿提交到受控的内存模拟平台，练习真实执行链路。另提供两种显式启用的 Shopify 入口：无需真实店铺凭据的本地 Admin GraphQL 协议模拟器，以及供持有合法授权时在本机做受控联调的真实开发测试店连接器；后者尚未与真实授权测试店完成联调，两者都不属于生产集成。核心保证是先持久化本地意图再调用适配器、幂等键防重复、写后确认、未知结果先对账，以及完整审计事件。

执行接口位于 `/api/v1/executions`：`POST /listings` 提交已批准草稿，`GET` 查询列表，`GET /{id}` 查看详情，`POST /{id}/pause`、`/resume` 和 `/reconcile` 分别暂停、恢复与对账，`POST /{id}/retry` 在确认无副作用后重试明确失败的动作。请求必须携带 `idempotency_key` 和 `actor`；重试还必须填写至少 2 个字符的原因。`platform` 接受 `sandbox` 或 `shopify`，默认仍为 `sandbox`；选择未装配的 `shopify` 时返回固定 503，且不会先创建本地执行任务。模拟平台状态仅保存在进程内存，服务重启后不保留外部商品；执行任务与审计仍保存在数据库。

普通入口 `sellerflow.main:app` 不读取 `SHOPIFY_` 配置，只装配 sandbox。没有真实 Shopify 凭据时，推荐显式启动本地协议模拟入口：

```powershell
uv run --frozen uvicorn sellerflow.main:create_shopify_simulator_app --factory --reload
```

该入口不读取任何 `SHOPIFY_*` 配置，也不打开真实 Shopify 网络连接；它仍使用真实 `ShopifyPlatformAdapter` 生成协议请求，只把出站传输层替换为进程内存模拟器，因此可以完整演练提交、幂等重放、暂停、恢复、未知结果对账、审计和 CSV 导出。供应商原文、审核意见和反馈理由不会写入模拟器；模拟器只保留商品编号、确定性 handle 和状态。内存店铺在进程重启后清空，故障注入也不提供 HTTP 控制接口。本地入口同时装配 `LocalListingGenerator`，只从商品名称和受支持的结构化字段构造英文审核骨架，不调用 DeepSeek、不读取模型或 Shopify 凭据，也不代表真实模型质量；生成结果仍必须经过统一依据核验和人工审核，批准后才能提交到内存模拟器。首次使用认证数据库时，按“认证与本地单机运行”先创建本地账号。普通 `sellerflow.main:app` 与真实开发测试店入口的模型配置行为不变。

需要连接已取得合法授权的真实 Shopify 开发测试店时，改用环境配置入口：

```powershell
uv run --frozen uvicorn sellerflow.main:create_shopify_dev_app --factory --reload
```

真实开发测试店入口从 `SHOPIFY_SHOP` 和 `SHOPIFY_ADMIN_ACCESS_TOKEN`，或互斥的 `SHOPIFY_CLIENT_ID` / `SHOPIFY_CLIENT_SECRET` 读取授权；`SHOPIFY_TIMEOUT_SECONDS` 可调整超时。店铺只接受裸子域或单层 `*.myshopify.com`，接口固定为 HTTPS 和 `2026-10` Admin API。不要把真实令牌、Secret、Cookie、Authorization 或数据库 URL 写入命令、日志、截图、审计或提交记录。

外部请求只发送已批准草稿的白名单字段：SKU、标题、卖点、描述、搜索词和属性；商品原文、事实依据、审核意见、反馈理由和完整请求体不会传出。Shopify 创建使用确定性 handle `sellerflow-{execution_id}`，暂停与恢复通过商品状态更新实现；`ACTIVE` 只表示 Shopify 商品状态，不代表所有销售渠道均已发布。超时、断线、5xx、无效响应、顶层 GraphQL 错误以及商品编号或 handle 不一致都按未知结果处理，必须先读回对账，不会自动重放写入。连接器还会在进程内按 Shopify 返回的 GraphQL 成本恢复速率保守检查预算，并将 `Retry-After` 限制在最长 300 秒的本地冷却；冷却或配额不足时直接返回固定明确失败，不自动重试。第三方错误正文、访问令牌和客户端 Secret 使用固定安全文案隔离。

审核工作台顶部提供“平台执行中心”页面入口。运营可在页面中选择已批准草稿提交模拟平台，查看外部编号、当前状态与失败原因，执行暂停、恢复或对账，并查看幂等动作与审计时间线。页面持续显示 `SANDBOX · 模拟平台` 标识；网络异常重试会复用同一幂等键，避免重复平台动作。

执行中心还支持多选尚无有效执行任务的已批准定稿并批量提交到 sandbox。前端把每五份作为一个并发小批次，逐份调用既有 `POST /api/v1/executions/listings`，为每份草稿生成独立幂等键并分别展示等待、提交中、成功或失败。某一份失败不会回滚其他成功项；网络结果未确认时继续操作会复用原键，后端明确拒绝后的新提交会生成新键，待对账项必须先在执行列表核账。运营可以请求在当前小批次结束后停止，之后只继续明确失败或尚未处理的草稿，已成功项不会再次提交。

单条执行任务会把“明确失败且无副作用”的提交、暂停或恢复动作标为可重试。运营填写原因后，系统在原执行任务中追加新动作、幂等键和不可变审计，不覆盖旧失败记录；同一请求重试复用原键，再次被平台明确拒绝时保留失败状态和原因，修复后可继续重试。提交重试仍核对原批准版本，且同一定稿已有其他有效执行时拒绝重试旧任务，避免重复创建商品。平台超时、断线等结果未知的状态不会显示直接重试入口，仍须先读回平台状态对账；这条规则在 sandbox 和 Shopify 连接器上共用。

默认首页为“运营总览”，从真实审核任务和执行记录计算待审核、待执行、可售、暂停、待对账/失败数量，并提供四段流程导航和待办列表。完整页面地图见 [docs/frontend-pages.md](docs/frontend-pages.md)。

顶部“库存中心”页面只读展示 sandbox 执行任务的模拟库存、平台状态、暂停来源和三条库存规则说明，并读取全部分页后再汇总指标。人工或补货恢复经平台确认 `active` 后会清除库存规则暂停来源，已恢复商品不会继续计入自动暂停；库存上报与批量导入仍在平台执行中心操作。该页面不代表真实多仓 WMS，真实库存接口接入后再扩展。

## 独立审计中心

“审计中心”直接读取 SQLite 中审核任务事件、平台执行事件、库存观察和规则版本，统一按发生时间倒序展示，支持按领域、事件类型、操作人、全文关键词和时间范围筛选。库存上报归入库存域，执行域中的同一上报镜像不会重复计数。

- `GET /api/v1/audit-events`：分页查询统一审计事件，最多每页 100 条。
- `GET /api/v1/audit-events/export`：按相同筛选导出全部记录为带 UTF-8 BOM 的 CSV；单次最多 10,000 条，超量返回 422 并要求缩小范围。
- 查询连接设置 `query_only`，页面和导出不能修改审计证据；CSV 对以公式字符开头的不可信文本加单引号，避免表格软件执行内容。
- 页面时间输入按浏览器本地时区转换为 UTC，页面显示本地时间，CSV 明确使用 UTC ISO 时间。

审计事件记录本地审核、sandbox 或显式 Shopify 开发适配器执行、模拟库存和规则反馈处置；外部错误正文、商品原文和凭据不进入事件。正式生产审计留存、外部集中日志与不可抵赖访问控制尚未实现。

## sandbox 规则配置

“规则配置”页面通过 `GET/PUT /api/v1/inventory-rules/sandbox-low-stock-pause` 读取和追加规则版本。默认版本启用且阈值为 0：库存不高于阈值时暂停可售 sandbox 商品，库存高于阈值时只恢复由本规则暂停的商品；人工暂停保护不变。停用规则后仍保存库存观察，但不执行自动暂停或恢复。

每次更新必须携带原因、预期版本和幂等键；操作人由已认证会话覆盖请求体中的本地试用姓名。服务端以版本号防止覆盖并发修改，同键同内容重试返回原版本，同键不同内容返回 409；配置历史只追加不覆盖，并进入独立审计中心。阈值变更只影响后续库存上报，不会自动重新评估历史库存。

## 登录与角色权限

正式应用入口默认要求登录。首次使用先在项目根目录创建本地账号，密码通过隐藏输入读取且至少 12 位：

```powershell
uv run python -m sellerflow.auth.cli create-user --username admin --display-name "平台管理员" --role admin
```

角色包括 `admin`（全部权限）、`reviewer`（起草、编辑和审核）、`operator`（sandbox 执行与库存写入）和 `auditor`（只读及审计）。登录页不保存密码；会话 Cookie 设置为 HttpOnly 和 SameSite=Lax，写请求还需携带页面内存中的 CSRF 令牌。所有业务写接口用服务端身份覆盖请求体中的操作人，最近修改草稿的人不能批准自己的修改。

同一账号与直连来源在 15 分钟内连续失败 5 次会锁定 15 分钟，正确密码在锁定期内也不能绕过。管理员可在“账号管理”页面或 `/api/v1/auth/users` 创建、启停和调整角色；最后一名启用管理员不能被停用或降级。登录、注销和账号变更进入统一审计，密码和原始令牌不会进入事件。

本地 HTTP 调试保持 `SELLERFLOW_COOKIE_SECURE=false`；生产 HTTPS 部署必须设为 `true`。当前是单机本地认证基线，账号和会话可随领域存储使用 SQLite 或 PostgreSQL；外部身份、多租户、密码自助重置、生产级托管/异地备份、备份失败告警和正式部署尚未完成。本机自动备份与隔离恢复校验已提供，但需由运维显式注册计划任务，不能视为生产备份方案。

## PostgreSQL 数据库

本机可使用仓库的 `compose.yaml` 启动 PostgreSQL 16。数据库只监听 `127.0.0.1`，数据保存在独立命名卷 `sellerflow-postgres-data`；真实密码只放在被 Git 忽略的 `.env`。

```powershell
docker volume create sellerflow-postgres-data
docker compose up -d
docker compose ps
```

`.env` 至少配置 `POSTGRES_PASSWORD` 和对应的 `SELLERFLOW_DATABASE_URL`，示例见 `.env.example`。配置 URL 后，审核、执行、库存规则、认证和审计存储统一使用 PostgreSQL；不配置时继续使用本地 SQLite 文件供测试和兼容试用。

启动或更新应用前执行版本化表结构迁移：

```powershell
uv run alembic upgrade head
uv run alembic current
```

`compose.yaml` 中 API 容器也会在启动 Uvicorn 前执行同一迁移命令。读写连接池默认每个进程最多 10 个连接，只读审计池独立限制为 5 个，避免两种会话状态混用。

`/health/live` 只检查进程存活；`/health/ready` 会检查数据库可查询且 PostgreSQL 位于当前 Alembic revision，失败时返回 HTTP 503，便于部署入口停止转发流量。

从旧 SQLite 数据迁移时，先确保 PostgreSQL 目标表为空，再执行：

```powershell
uv run python -m sellerflow.sqlite_to_postgres --source data/sellerflow.db
```

迁移在单个 PostgreSQL 事务中复制固定表清单并逐表核对行数；目标表已有业务数据时会拒绝覆盖。迁移前建议停止旧服务并备份 `data/sellerflow.db`。数据库连接与迁移不会把密码写入日志。结构变更必须新增 Alembic revision，不能在已共享数据库上直接改表。

备份与隔离恢复校验：

```powershell
uv run python -m sellerflow.db_backup backup --keep 7
uv run python -m sellerflow.db_backup restore-verify artifacts/backups/清单.json --target-database sellerflow_restore_verify
uv run python -m sellerflow.db_backup scheduled-run --output-dir artifacts/backups --keep 7
```

备份使用容器内 `pg_dump` 自定义格式，配套 JSON 清单包含 UTC 时间、Alembic revision、全部表行数、大小和 SHA-256；恢复只允许 `sellerflow_restore_` 前缀的隔离库，校验通过后默认删除隔离库，已有目标必须显式 `--replace`。`scheduled-run` 或 `scripts/run-backup.ps1 -Keep 7` 会在排他锁保护下依次完成备份、随机隔离库恢复校验和轮转，并把固定字段结果原子写入 `artifacts/backups/backup-status.json`；迁移版本或表行数不一致时保留备份与隔离库，并只记录固定错误码和中文原因。备份默认保留最近 7 份。仓库提供计划任务入口脚本，但不会自动注册系统计划任务；当前主机仍需运维显式配置定时执行，本机自动备份也不等同于生产级托管或异地备份。命令输出、状态文件和日志不包含完整数据库 URL、密码或底层异常文本。

PostgreSQL 集成测试默认跳过，使用独立测试库时可以运行：

```powershell
$env:SELLERFLOW_TEST_DATABASE_URL = "你的独立测试库连接地址"
uv run pytest tests/test_postgres_integration.py
```

执行中心还提供库存规则演练：模拟库存为 0 时自动暂停可售商品；补货大于 0 时只恢复由库存规则暂停的商品。人工暂停不会被补货自动恢复。库存上报 `POST /api/v1/executions/{id}/inventory` 保存数量、幂等键、操作人和审计事件，自动动作使用派生幂等键并复用失败与对账机制。当前库存是人工模拟，不来自真实 ERP 或仓库。

批次库存导入 `POST /api/v1/executions/inventory/batch` 接收最多 500 行 `SKU,库存数量`，逐项执行同一规则并返回 `auto_paused/auto_resumed/unchanged/skipped`。未知 SKU 或同 SKU 有多个有效执行任务时安全跳过，不误操作；执行中心可粘贴清单并查看逐项结果。

## 运营审核工作台

`frontend/` 是面向运营人员的 React + TypeScript 内部工作台，提供：

- 待审核、已通过、已退回和全部任务队列，支持 SKU/商品名搜索、来源/风险/缺失/优先级/逾期组合筛选、截止时间与优先级排序和分页；
- 任务卡与详情显示优先级、截止时间、逾期状态，详情“任务计划”面板可设置优先级、设置/修改或取消截止时间；
- 新建商品上架审核任务，可一键填入保温杯样例；
- 批量粘贴 JSON 数组/JSON Lines 生成多个审核任务，并查看逐条成功失败结果；
- 商品原文、AI 提取事实和每条事实的原文依据；
- 可编辑的英文标题、卖点、描述、搜索关键词和结构化属性；
- 缺失核心字段与风险文案检查报告；
- 保存修改、通过形成内部定稿、退回修改、填写原因重新打开修订和查看每轮审核记录；
- 下载已批准定稿的 JSON/CSV 交接文件；
- 在已通过队列跨页选择多个定稿并批量导出 CSV/JSON；
- 认领自己的审核任务、管理员分配/改派负责人，并按“我的待办”筛选；
- 在任务内添加跟进备注、@ 启用账号，并标记备注已解决；
- 在运营总览的个人工作台直接查看分配任务、@ 提醒、逾期与紧急数量；分配任务先显示逾期，再按优先级和截止时间排列并可打开对应任务；
- 查看 AI 原始草稿、当前版本、操作人和完整操作历史；
- 查看多轮修订时间线，并选择任意两个版本按字段对照；
- 待审核阶段可填写原因把历史版本恢复为新草稿版本，旧版本和事件保持不可变；

本机首次使用先在 `frontend/` 安装依赖，然后打开两个终端：

```powershell
# 终端 1: 启动后端, 默认监听 8000 端口
cd C:\Users\mezhate\Documents\ChatGPT\sellerflow-ai-platform
uv run --frozen uvicorn sellerflow.main:app --reload
```

```powershell
# 终端 2: 启动前端, 默认监听 5173 端口
cd C:\Users\mezhate\Documents\ChatGPT\sellerflow-ai-platform\frontend
npm install
npm run dev
```

浏览器打开 `http://127.0.0.1:5173`。开发服务器会把浏览器的 `/api` 请求代理到 `http://127.0.0.1:8000`，浏览器端不持有模型密钥。若后端使用了其他端口，可以在启动前端前设置 `$env:VITE_API_PROXY_TARGET = "http://127.0.0.1:8765"`。

## 本地验证

```powershell
uv sync --frozen
uv run ruff check .
uv run ruff format --check .
uv run pyright
uv run pytest
uv run uvicorn sellerflow.main:app --reload
```

服务启动后可访问 `http://127.0.0.1:8000/health/live`、`/health/ready` 与 `/docs`。

前端检查与构建：

```powershell
cd C:\Users\mezhate\Documents\ChatGPT\sellerflow-ai-platform\frontend
npm run typecheck
npm test
npm run build
```

项目设计入口：[架构](docs/architecture.md) · [技术选型 ADR](docs/adr/0002-technology-stack.md) · [审核工作台 ADR](docs/adr/0003-internal-review-workbench.md) · [运行手册](docs/operations/runbook.md) · [里程碑](docs/milestones.md) · [当前进度](docs/status.md)。
