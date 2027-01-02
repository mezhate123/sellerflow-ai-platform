# 项目进度与当前计划

最后更新：2027-01-01

本文是项目实际进度的唯一台账。长期方向和阶段路线见 `docs/milestones.md`。状态只使用：待办、进行中、已完成、受阻、暂缓。

## 当前快照

- 当前阶段：PR #63 审核 SLA 站内提醒、PR #64 商品资料更新派生任务与谱系、PR #65 审核质量趋势与 CSV 导出、PR #66 Shopify 开发测试店连接器、PR #67 库存同步适配与运行闭环、PR #68 季节性上下架窗口规则、PR #70 库存规则只读批量预演、PR #71 审核洞察工作台、PR #72 库存健康与补货待办只读视图、PR #73 平台能力查询与本地 Shopify 协议模拟以及 PR #74 库存同步失败运行受控重试均已进入 `develop`；最新 `develop` 为 `a45c703`。
- 项目现状：最新 `develop` `a45c703` 对应的完整代码状态已通过 Ruff 格式（126 个文件）、Ruff、Pyright（0 errors）、后端 309 项常规测试、前端 25 个测试文件共 151 项测试、TypeScript 类型检查和 Vite 生产构建；后端另 2 项 PostgreSQL 集成测试因本机未提供测试库而跳过。本批十一项 PR 的 Python、Frontend、Container 托管 CI 均通过。
- 当前重点：M1 内部审核闭环已补齐 SLA 站内提醒与提醒工作台、资料更新谱系、质量趋势、CSV 导出和审核洞察；M2 已提供仅显式入口或依赖注入可启用的 Shopify 开发测试连接器、平台能力查询、执行筛选分页及本地 Shopify 协议模拟；M3 已提供可注入库存源适配器的同步运行、失败受控重试与谱系、sandbox 批量预演、库存健康与补货待办只读视图，以及按需手动应用的季节性暂停/恢复窗口。普通运行入口仍只装配 sandbox，默认不注入 Shopify 或库存源适配器。
- 下一项任务：Shopify 连接器需要在合法授权的开发测试店上完成真实网络联调，库存同步需要在取得真实 ERP/仓库资料后实现连接器；季节窗口需要另行设计后台调度、分布式锁、错过窗口补偿和运行告警；M1 真实试用仍等待真实商品资料与成功指标目标值。
- 当前阻塞：没有获授权的真实商品资料，无法形成真实审核样本、真实误报率或是否进入 M2 的业务判断；真实 Shopify 测试店联调和 ERP/仓库库存接入仍需合法账号、授权、接口资料与字段映射。当前未把 MockTransport、本地协议模拟器、sandbox 或构造样例验证描述为真实平台或生产库存能力。

## 里程碑总览

| 阶段 | 目标 | 状态 |
| --- | --- | --- |
| M0 工程基线 | 服务可运行，质量检查和测试可执行，文档与实际一致 | 已完成 |
| M1 AI 上架助手 | 从商品资料生成经过检查、可由运营审核的商品页面草稿 | 进行中 |
| M2 受控的真实上架 | 对接真实平台和上游资料，经批准后提交并可靠跟踪结果 | 进行中 |
| M3 规则驱动的自动上下架 | 库存、补货、季节和风险规则触发受控上下架 | 进行中 |
| M4 扩展运营场景 | 运营复盘、异常分析、评论洞察、内容与素材优化 | 待办 |
| 长期多平台智能运营 | 把标准化运营动作沉淀为多平台可组合的 Agent 能力 | 待办 |

各阶段的范围和验收方向以 `docs/milestones.md` 为准。这里只记录执行进度。

## M0 任务看板

| 编号 | 任务 | 状态 | 完成标准或当前证据 |
| --- | --- | --- | --- |
| M0-01 | 产品方向、长期能力和阶段路线文档 | 已完成 | `docs/milestones.md` 已建立；本文与 `AGENTS.md` 已建立并核对 |
| M0-02 | 协作规则与进度台账 | 已完成 | 根目录 `AGENTS.md` 规定开工前必读、完工后更新以及新增或修改代码必须带中文注释；`docs/status.md` 记录真实进度 |
| M0-03 | 依赖、质量工具与测试目录基线 | 已完成 | `pyproject.toml`、`uv.lock` 与 `tests/` 已配置；ruff、格式、pyright 和 pytest 均已通过，详见验证记录 |
| M0-04 | 可运行服务与健康检查 | 已完成 | `src/sellerflow/main.py` 已建立；实际启动服务后 `/health/live`、`/health/ready` 和 `/docs` 均返回 HTTP 200 |
| M0-05 | 测试基线 | 已完成 | `tests/test_health.py` 覆盖两个健康检查接口；`uv run --frozen pytest` 收集 2 个测试并全部通过 |
| M0-06 | 持续集成 | 已完成 | PR #1 的 GitHub Actions run `52685609985` 在提交 `085c12a` 上三项通过：Python quality gates 18s、Frontend quality gates 14s、Container build smoke check 27s；托管 CI 弥补了本地 Docker Hub 网络限制 |
| M0-07 | 架构、ADR 与运行手册 | 已完成 | `docs/architecture.md`、`docs/adr/0002-technology-stack.md`、`docs/adr/0003-internal-review-workbench.md`、`docs/operations/runbook.md` 已建立；新仓库另有 `docs/governance.md` 与 `docs/adr/0001-branch-and-pr-governance.md` 记录分支、PR 和发布规则 |

M0 的完成条件是 M0-03 至 M0-07 全部完成并通过验证。当前 M0-03 至 M0-07 均已完成，M0 工程基线关闭用于继续推进 M1。

## M1 任务看板

用户已明确要求在 M0 收尾期间提前实现 M1。首版后端流程已通过真实模型联调；通用基础检查仍不完整，运营试用和价值指标尚未完成，因此整个 M1 保持“进行中”。

| 编号 | 任务 | 状态 | 依赖或完成标准 |
| --- | --- | --- | --- |
| M1-01 | 确定试点平台、目标客户、输入资料和成功指标 | 进行中 | 按建议暂定 Amazon US；输入格式确定为含 SKU、商品名称、原始资料文本的 JSON；本机 `VAC-BOTTLE-A102` 是构造样例，不是真实商品资料。用户已确认没有真实商品；目标客户和成功指标目标值尚未确认 |
| M1-02 | 读取商品资料并整理商品事实 | 已完成 | 支持从结构化商品文本提取事实、值和原文依据；服务逐条核对依据是否存在于原始资料。构造保温杯样例提取 8 条事实，全部通过核对 |
| M1-03 | 生成商品页面内容草稿 | 已完成 | 构造样例生成英文标题、5 条卖点、描述、9 个搜索词和 7 个属性建议；所有标题、卖点和描述引用的事实字段均通过服务端校验 |
| M1-04 | 完整性与合规检查 | 进行中 | 已实现 5 个通用核心字段缺失检查、6 类风险规则，并将风险扫描覆盖标题、卖点、描述、搜索词及结构化属性；新增官方误导性/材质声明要求驱动的食品接触安全宣称阻断规则和构造样例回归。规则依据与变更门槛见 `docs/listing-compliance-rules.md`；没有真实样本支撑类目特定资质、认证和变体规则 |
| M1-05 | 后端输出待审核草稿与检查报告 | 已完成 | 真实模型经 `POST /api/v1/listing-drafts` 返回 HTTP 200，响应含 `facts`、`draft`、`review` 和 `needs_review`；正确报告缺少 `package_contents`，风险文案为 0 条，并标记 `requires_human_review: true`。本项只完成后端输出，不代表运营审核闭环已完成 |
| M1-06 | 用样本集评估效果 | 进行中 | 审核指标默认只统计 `real_trial` 任务及其编辑和反馈，可用 `scope=internal` 查看构造样例/测试、`scope=all` 核对全部并附来源计数；已增加 UTC 日/周桶趋势与 CSV 导出，空样本显式返回 `null`/`no_samples` 而不伪造改善。旧任务迁为历史未分类；本机真实试用指标为 0 任务、0 漏报，内部范围构造样例验证不会污染业务指标。真实样本仍为 0，无法判断修改比例、真实误报率或是否进入 M2 |
| M1-07 | 后端审核任务保存与审核接口 | 已完成 | `src/sellerflow/listing/task_store.py` 使用 SQLite 保存任务、版本和事件；`POST/GET/PATCH` 与 `/review` 共 5 个接口已实现并完成真实模型联调。AI 原稿为 v1，人工修改追加版本；通过记录 `approved_version`，退回必须填写原因；重复审核或修改已关闭任务返回 409；服务重启后仍可读取任务和完整历史 |
| M1-08 | 内部审核前端页面 | 已完成 | `frontend/` 使用 React + TypeScript + Vite 实现待审核队列、来源标记与新建来源选择、三栏原文/事实/草稿对照、缺失和风险报告、编辑、通过/退回/重开、定稿下载、反馈、操作历史、个人保存视图和资料更新派生入口；当前 `npm run typecheck`、25 个测试文件共 151 个 Vitest 测试、生产构建通过，真实运营试用尚未进行 |
| M1-09 | 审核版本、意见与操作留痕 | 已完成 | 本地试用基线完成：每次操作记录 created、draft_edited、approved 或 returned 事件及操作人、时间、版本、改动字段和意见；人工修改不覆盖 AI 原稿。当前操作人由页面手工填写并保存在浏览器本地，仅适用于本地试运行；正式登录和角色权限列为 M1-10 |
| M1-10 | 正式登录、角色权限与生产存储硬化 | 进行中 | 已实现认证管理、PostgreSQL、SQLite 迁移、Alembic 首个版本及空库升级/降级验证、读写/只读连接池和 Compose 启动迁移；自动备份恢复、多租户和外部身份仍待完成 |
| M1-11 | 退回任务重开修订闭环 | 已完成 | PR #34 已合入 `reopen` 认证写接口、`reopened` 审计事件和 PostgreSQL/SQLite 迁移；只有已退回任务可填写原因重开，原版本和退回历史保留，重开后可追加新版本并再次审核。后端 69 项、PostgreSQL 集成 2 项、前端 41 项与构建通过 |
| M1-12 | 已批准定稿 JSON/CSV 交接导出 | 已完成 | PR #36 已合入只读白名单导出器与认证接口，只允许已批准且版本一致的定稿；JSON 带结构版本，CSV 带 BOM/中文表头/公式注入保护，文件不含供应商原文、内部事实引用和操作历史。工作台提供下载按钮。后端 71 项、PostgreSQL 集成 2 项、前端 42 项与构建通过 |
| M1-13 | 审核队列搜索、组合筛选与分页 | 已完成 | PR #38 已合入 SKU/商品名搜索、来源/风险/缺失组合、四种排序、过滤后总数与每页 20 条分页；无数据库结构变化，SQLite/PostgreSQL 共用语义。后端 72 项、PostgreSQL 集成 2 项、前端 45 项与构建通过 |
| M1-14 | 不可变版本时间线与任意版本对照 | 已完成 | PR #39 已合入版本历史/指定版本只读接口、事件按版本归类和前端多轮时间线；默认对照 AI 原稿与当前稿，可切换任意两版并对比标题、卖点、描述、搜索词、属性及检查摘要。无数据库迁移和 ADR。后端 73 项、PostgreSQL 集成 2 项、前端 48 项与构建通过 |
| M1-15 | 历史版本恢复为新草稿 | 已完成 | PR #40 已合入恢复接口和工作台表单；仅待审核任务可恢复非当前版本，追加新版本并重新核对当前事实和规则，记录来源版本/原因/可信操作人。已批准/已退回拒绝，旧版本不覆盖。无迁移/ADR。后端 74 项、PostgreSQL 集成 2 项、前端 50 项与构建通过 |
| M1-16 | 已批准定稿批量交接 | 已完成 | PR #41 在已通过队列增加跨页勾选、本页选择/取消和 CSV/JSON 批量下载；后端按顺序校验 1 至 100 个不重复且全部已批准的任务，不合格整批 404/409/422，不生成半份文件。复用单份白名单/公式保护，无迁移/ADR。后端 75 项、PostgreSQL 集成 2 项、前端 52 项与构建通过 |
| M1-17 | M1 审核工作台端到端收口验证 | 已完成 | 通过前端 5173 同源代理实际登录并运行独立测试任务：创建、人工修改、自批拦截、退回、重开、恢复旧稿触发当前规则阻断、修订风险措辞形成 v4、再次通过、四版时间线、恢复审计、队列搜索、单份 JSON/CSV 和批量 JSON 全部通过；未发现需改代码的阻断问题 |
| M1-18 | 审核任务负责人分配与我的待办 | 已完成 | PR #43 已合入负责人分配、角色约束、我的待办/未分配筛选和审计。后端 76 项、PostgreSQL 2 项、前端 54 项与构建通过 |
| M1-19 | 跟进备注与 @ 协作 | 已完成 | PR #44 已合入备注追加、启用账号 @ 解析、解决状态和工作台协作区。后端 77 项、PostgreSQL 2 项、前端 54 项与构建通过 |
| M1-20 | 个人工作台与协作提醒 | 已完成 | PR #45 已合入个人工作查询与总览面板。后端 78 项、PostgreSQL 2 项、前端 54 项与构建通过 |
| M1-21 | 商品资料批量导入 | 已完成 | PR #46 已合入批量导入接口与弹窗。后端 79 项、前端 57 项与构建通过 |
| M1-22 | 批量导入 CSV 与失败项重试 | 已完成 | PR #47 已合入 CSV 解析和失败项重试。前端 59 项与构建通过 |
| M1-23 | 批量导入进度、停止与模板 | 已完成 | PR #48 已合入五条小批次、实时进度、当前批后停止、未完成/失败 SKU 继续和 CSV/JSON 模板下载；纯前端，前端 60 项与构建通过 |
| M1-24 | 审核任务优先级、截止时间与逾期 SLA | 已完成 | 新增 `priority`、可空 UTC `due_at`、服务端 `is_overdue`、Alembic 0008、认证计划更新接口和 `plan_updated` 审计；队列支持优先级/逾期筛选与截止/优先级排序，计划面板支持设置/修改/取消截止，个人工作台返回逾期/紧急计数并优先排列逾期/urgent 任务。后端 85 项、隔离 PostgreSQL 2 项、前端 67 项与构建通过；不改审核状态，不新增 ADR |
| M1-25 | 已批准定稿发起新修订任务 | 已完成 | PR #50 已合入修订接口、来源任务/版本审计、可选新 SKU 和前端表单；只复制已批准定稿为新待审核 v1并按当前规则重算，原定稿不变。无迁移/ADR。后端 86 项、前端 67 项与构建通过 |
| M1-26 | 规则反馈集中处置闭环 | 已完成 | 新增跨任务规则反馈队列、管理员处置接口与“规则反馈”页面；只处置同一问题的最新判断，改判追加记录，任务详情显示最新结论并进入统一审计。Alembic 0009 只新增处置表，不回填旧数据；不自动修改规则或审批门禁，无 ADR。后端 88 项、隔离 PostgreSQL 2 项、前端 71 项与构建通过 |
| M1-27 | 本地账号密码修改与管理员重置闭环 | 已完成 | 本人改密必须验证当前密码且新密码至少 12 位、不同于当前密码；管理员为其他账号重置时必须填写新密码和原因，不能自重置；成功撤销目标全部会话、清除按用户名关联的失败锁定，停用账号保持停用且最后管理员保护不变。新增 Alembic `0010` 只补充登录失败记录用户名，改密/重置与审计在同一事务；后端 102 项、隔离 PostgreSQL 2 项、前端 93 项与构建通过；无 ADR |
| M1-28 | 审核队列个人保存视图 | 已完成 | PR #60 在浏览器本地按登录用户编号隔离保存八项队列条件，支持保存、应用、内联重命名、删除、刷新恢复和非法名称提示；搜索、来源、风险、缺失、优先级、逾期、负责人与排序可整体恢复，状态页签保持独立。纯前端、无新后端接口或数据库迁移；前端 22 个测试文件共 110 项测试、类型检查和生产构建通过。视图不跨浏览器或设备同步 |
| M1-29 | 审核任务受控批量分配与认领 | 已完成 | PR #61 新增认证批量分配接口，单次处理 1 至 50 个不重复任务；管理员可指定、改派或取消启用账号负责人，审核员只能认领未分配或自己的任务并释放自己的任务。越权返回 403，目标不存在返回 404，任务不允许或负责人未变化返回 409，非法参数返回 422，整批事务回滚且有 `assigned`/`unassigned` 审计。只完成后端接口，不改审核状态或任务内容，无迁移和前端改动；分支验证 106 passed、2 skipped，合并后完整套件 117 passed、2 skipped |
| M1-30 | 请求上下文、结构化访问日志与敏感信息保护 | 已完成 | PR #59 新增纯 ASGI 观测中间件与统一异常处理：安全接收或生成 `X-Request-ID`，拒绝超长、重复、非 ASCII 或含非法字符的外部编号；响应头返回确认编号，标准输出写入固定白名单字段的单行 JSON 访问日志。正常、404、405、500、503 请求均记录方法与路径、状态码、耗时和请求编号；不读取或记录请求正文，也不记录认证、Cookie、CSRF、数据库 URL、模型密钥、商品原文或提示词。无迁移且不改变业务响应；集中采集、链路追踪、指标和告警仍不在本次范围 |
| M1-31 | 审核 SLA 站内提醒与逾期升级 | 已完成 | PR #63 新增管理员扫描接口、当前用户通知分页与未读过滤、接收人幂等已读和 `review_sla_notified` 统一审计；按即将到期、逾期、逾期升级三阶段幂等生成站内提醒，修改截止时间形成新提醒周期。Alembic `20261231_0011` 只新增 `review_sla_notifications`。扫描不改变审核状态、负责人、优先级或版本，不发送邮件/短信，也没有后台定时器；分支验证 122 passed、2 skipped |
| M1-32 | 商品资料更新派生任务与谱系 | 已完成 | PR #64 支持从待审核、已退回或已批准任务提交修正/补充资料派生新待审核任务，可提供新 SKU 并强制填写原因；继承来源归属，重新调用模型和执行当前规则，成功后原子创建 v1，原任务不变。事件记录来源任务/版本、派生类型、改动字段和原因，前端显示谱系与跳转入口。无迁移；重复提交可能创建独立派生任务，当前没有幂等键；分支验证后端 122 passed、2 skipped，前端 22 个测试文件 114 项通过 |
| M1-33 | 审核质量趋势与 CSV 导出 | 已完成 | PR #65 在 `/api/v1/review-metrics` 增加默认 `real_trial`、可选 `internal/all` 的 UTC 日/周趋势分页与完整范围 CSV 导出；周桶从周一 00:00 UTC 开始，严格校验时间跨度、分桶、分页和 366 桶导出上限。复用现有指标口径并聚合任务、人工编辑、有效问题/误报、漏报线索及规则反馈处置；无样本返回 `null`/`no_samples`。CSV 含 UTF-8 BOM、中文表头、安全文件名和公式注入防护，不输出商品原文、提示词、完整反馈理由或凭据。当前统一审计只读，导出暂不追加访问审计事件；分支验证 131 passed、2 skipped |
| M1-34 | 审核洞察工作台 | 已完成 | PR #71 新增审核洞察页面，默认查询 `real_trial` 最近 30 个完整 UTC 日，支持 `real_trial`、`internal`、`all`、日桶/周一 00:00 UTC 周桶、730 天范围校验、趋势分页和当前完整范围 CSV 导出；空样本显示空状态而不解释为 0% 误报率或趋势改善。页面同时展示当前登录用户的 SLA 提醒、未读筛选、分页与已读操作，管理员可触发幂等扫描，`operator` 与 `auditor` 保持只读。复用现有后端接口，无后端、数据库迁移或 ADR；分支验证前端 23 个测试文件 132 项通过，未执行真实浏览器端到端下载联调 |
| M1-35 | 审核任务受控批量重开 | 进行中 | 当前 `feat/review-batch-reopen` 分支已实现 `POST /api/v1/listing-drafts/batch-reopen`：去空白后校验 1 至 50 个非空且不重复任务和 2 至 2000 字符原因，复用 `listing:review`、CSRF 与可信会话操作人；先确认整批任务存在且全部为 `returned`，再在单事务中更新状态、清空当前退回元数据并逐项追加 `reopened` 事件，任一失败整体回滚。响应按请求顺序返回 `updated_count` 与完整详情，草稿版本和原退回历史不变；无迁移、模型或平台调用。分支定向 57 passed、完整 314 passed（2 skipped），等待 PR/CI 合入后再更新当前快照 |

## M2 执行底座任务看板

| 编号 | 任务 | 状态 | 证据与边界 |
| --- | --- | --- | --- |
| M2-01 | 平台适配器协议与内存模拟平台 | 已完成（沙箱范围） | `execution/sandbox.py` 支持幂等提交、暂停、恢复和状态读回；不连接真实店铺，状态不跨进程持久化 |
| M2-02 | 执行任务、幂等动作、未知结果对账与审计 | 已完成（沙箱范围） | `execution/store.py`、`service.py` 与 `/api/v1/executions` 实现先写意图、幂等键、明确失败/未知分类、读回对账和事件时间线 |
| M2-03 | 真实平台生产连接器、授权联调与发布边界 | 待办 | 需要合法测试店铺或正式店铺、官方 API 授权、销售渠道发布控制与生产运维方案；当前只有开发测试连接器，禁止用抓取或绕过登录替代 |
| M2-04 | 前端执行中心与真实状态展示 | 已完成 | React 页面支持选择已批准草稿提交 sandbox、外部编号与状态、失败原因、暂停/恢复/对账、幂等动作和审计时间线；显著标注模拟平台，网络重试复用幂等键 |
| M2-05 | 已批准定稿批量提交到 sandbox | 已完成 | 执行中心多选尚无有效执行任务的已批准定稿，按五份小批次复用 `POST /api/v1/executions/listings` 并发提交；逐项显示等待、提交中、成功、失败，独立幂等键在未确认重试时复用，支持批次边界停止和仅继续失败/未处理项。纯前端，无后端改动、数据库迁移或 ADR；前端 19 个测试文件 79 个测试与生产构建通过 |
| M2-06 | sandbox 明确失败动作受控重试 | 已完成 | 新增 `POST /api/v1/executions/{id}/retry`、服务端 `retryable_action` 判定和执行中心原因表单；只重试明确拒绝且无副作用的提交、暂停或恢复，未知结果必须对账，同一定稿已有替代执行时拒绝旧任务重试。重试留在原执行编号，追加动作、幂等键、操作人、原因和统一审计；无迁移/ADR。后端 96 项、隔离 PostgreSQL 2 项、前端 83 项与构建通过 |
| M2-07 | Shopify 开发测试店连接器 | 已完成（开发测试范围） | PR #66 新增仅显式开发入口或依赖注入才启用的 Shopify Admin GraphQL `2026-10` 连接器，普通入口仍只装配 sandbox；支持经批准定稿白名单提交、确定性 handle、暂停/恢复映射、错误分类、读回对账、凭据隔离及进程内配额/冷却保护。尚无合法测试店真实网络联调，仅由 `httpx.MockTransport` 验证；配额预算与冷却不跨进程共享，因此不代表生产平台已接通。记录 ADR 0011；分支验证 170 passed、2 skipped |
| M2-08 | 平台能力查询、执行筛选分页与本地 Shopify 协议模拟 | 已完成（本地协议模拟范围） | PR #73 新增受 `execution:read` 权限保护的平台能力接口，返回 sandbox 始终可用、Shopify 仅显式注入时可用；执行列表支持平台/状态筛选、筛选后总数、稳定倒序排序和服务端分页。新增 `create_shopify_simulator_app()` 显式入口，装配不读取外部凭据的本地确定性草稿生成器和仅驻留进程内的 Shopify 协议模拟器，仍由正式适配器生成 GraphQL 请求，可注入响应丢失和顶层 GraphQL 错误，不访问网络或真实 `SHOPIFY_*` 环境变量。前端支持平台选择、异常快捷筛选和分页，批量提交继续固定 sandbox。无数据库迁移；分支验证后端 245 passed、2 skipped，前端 24 个文件 132 项通过。模拟器不代表真实授权、限流或生产能力 |

## M3 库存规则任务看板

| 编号 | 任务 | 状态 | 证据与边界 |
| --- | --- | --- | --- |
| M3-01 | 库存为 0 自动暂停与补货恢复规则 | 已完成（sandbox 范围） | `update_inventory` 保存库存观察并调用既有暂停/恢复流程；只恢复 `paused_by_inventory=true` 的商品 |
| M3-02 | 人工暂停保护与自动动作幂等审计 | 已完成（sandbox 范围） | 人工暂停保持 paused；自动动作 actor 为库存规则引擎，派生幂等键防止重复平台效果 |
| M3-03 | 执行中心库存上报与规则展示 | 已完成 | 页面可填模拟库存并触发规则，显示最近库存和暂停来源 |
| M3-04 | sandbox 批量库存清单导入 | 已完成 | `/inventory/batch` 最多 500 SKU，逐项返回自动暂停/恢复/无需动作/跳过；未知或归属不唯一安全跳过，前端支持粘贴清单与查看结果 |
| M3-05 | 真实 ERP/仓库库存同步与生产规则配置 | 待办 | 当前仍无真实 ERP/仓库连接器、账号授权、字段映射或生产规则配置；sandbox 规则、只读预演、失败重试和库存健康视图均不代表真实库存系统已接入 |
| M3-06 | sandbox 库存规则版本配置 | 已完成 | PR #13 已合入默认阈值 0、可调非负阈值/启停、不可变版本、乐观并发、幂等更新和统一审计；只影响后续库存观察 |
| M3-07 | 库存同步适配层与运行闭环 | 已完成（适配层范围） | PR #67 新增库存源适配器协议、同步运行/逐项结果/不可变事件持久化、可信操作人、幂等键冲突校验、500 条快照上限、逐项隔离并复用 sandbox 库存规则；默认未注入适配器时在任何写入前返回中文 503。Alembic `20261231_0012` 创建三张同步表。没有真实 ERP/仓库连接器或部署配置，不把协议和持久化验证当作生产库存接入；分支验证 143 passed、2 skipped，隔离 PostgreSQL 2 passed |
| M3-08 | sandbox 库存规则只读批量预演 | 已完成（sandbox 范围） | PR #70 新增 `POST /api/v1/inventory-rules/sandbox-low-stock-pause/preview`，复用 `rule:write` 与 CSRF，最多评估 500 条库存事实并固定返回 `read_only: true`。按现有执行快照确定性预测低库存暂停、规则暂停后补货恢复、人工暂停保护、规则停用和无动作；未知、重复、归属不唯一或状态不适用的 SKU 返回跳过。预演不写规则版本、库存观察、执行任务/动作/事件，也不调用平台适配器；422 只保留白名单字段和固定中文说明。无迁移，定向测试 7 passed；不代表真实 ERP/仓库已接入 |
| M3-09 | 季节性暂停与恢复窗口 | 已完成（手动规则窗口） | PR #68 新增 `POST /api/v1/executions/seasonal/apply`，校验计划标识、1 至 100 个唯一执行编号及严格递增的带时区 UTC 窗口；按当前 UTC 判定 `before_start`、`in_pause`、`after_end`，开始前不写平台，窗口内只暂停 `active`，季末只恢复由当前计划成功暂停且库存安全的商品。人工暂停、库存规则暂停和其他季节计划暂停不会被接管，稳定幂等键、逐项隔离和统一审计复用既有执行状态机；结果未知进入 `reconciling` 且必须对账，不自动重发。无迁移，新增 18 项测试，分支完整 pytest 238 passed、2 skipped；无后台调度器、分布式锁、错过窗口补偿或运行告警 |
| M3-10 | 库存同步失败运行受控重试 | 已完成（适配层范围） | PR #74 新增 `POST /api/v1/inventory-sync/runs/{run_id}/retry`，仅允许 `failed` 或 `partial_failed` 运行重试；每次创建新运行并以 `retry_of_run_id` 指向原运行，继承来源后重新拉取完整快照，同一幂等键、原运行和可信操作人的重放不会重复访问适配器。`reason` 只校验不持久化，适配器与规则异常只保存固定中文说明，统一审计只展示固定摘要 `inventory_sync_retry_requested`。Alembic `20261231_0013` 只新增可空自引用列、外键和索引，不改写既有运行或事件；分支完整 pytest 244 passed、2 skipped，真实 ERP/仓库连接器仍待 M3-05 |
| M3-11 | 库存健康与补货待办只读视图 | 已完成（sandbox 只读投影） | PR #72 新增 `GET /api/v1/inventory-health`，复用 `execution:read`，返回当前规则基线、全量库存摘要和五类可叠加问题标签及对应筛选的稳定分页清单；规则缺失时只读使用默认值，旧 SQLite 缺库存列时安全降级，不建表、不迁移、不补写规则。响应使用严格字段白名单，不返回操作人、幂等键、错误正文、动作、审计事件或数据库配置；库存中心改为直接消费该接口并区分空库与空筛选。无迁移，定向 15 项测试通过；合并前完整 pytest 309 passed、2 skipped，前端 25 个测试文件 151 项通过，不代表真实 ERP/仓库已接入 |

## 最近验证记录

验证时间：2027-01-01，范围为当前后端、前端、模型联调、构造样例回归和 PostgreSQL 持久化；真实商品运营试用与真实 Shopify 测试店联调尚未开始。

| 检查 | 结果 | 说明 |
| --- | --- | --- |
| 审核任务受控批量重开分支检查（`feat/review-batch-reopen`） | 通过（待 PR/CI） | `uv run --no-sync ruff format --check .`、`uv run --no-sync ruff check .`、`uv run --no-sync pyright` 通过；`uv run --no-sync pytest -q tests/test_listing_tasks_api.py tests/test_auth_permissions.py`：57 passed；`uv run --no-sync pytest -q`：314 passed、2 skipped。覆盖成功重开与请求顺序、版本和退回历史保留、统一审计、50 项边界、422/404/409 整批拒绝、事件写入故障整批回滚、认证/CSRF/角色权限与伪造操作人；2 项跳过均因本机未配置 `SELLERFLOW_TEST_DATABASE_URL` |
| #69 收口前完整门禁（`develop` `a45c703` 对应代码状态） | 通过 | `uv run --no-sync ruff format --check .`：126 个文件符合格式；Ruff 无问题；Pyright `0 errors, 0 warnings, 0 informations`；`uv run --no-sync pytest -q`：309 passed、2 skipped；前端 `npm run typecheck`、25 个测试文件 151 项测试与 Vite 生产构建通过。2 项跳过均因本机未设置 `SELLERFLOW_TEST_DATABASE_URL`，不是失败；容器检查由 PR #72 托管 CI 的 Container build smoke check 验证 |
| GitHub Actions run `53148286953`（PR #72） | 通过 | Python、Frontend、Container 三项必需检查通过；Squash 提交 `a45c703 feat(inventory): 增加库存健康与补货待办只读视图 (#72)`；变基后完整 pytest 309 passed、2 skipped，前端 25 个测试文件 151 项通过，库存健康定向 15 passed；覆盖五类问题标签、叠加筛选、摘要与稳定分页、严格白名单、规则缺失与旧 SQLite 降级、空库无写入、非法参数及认证权限。无新增数据库迁移，未连接真实 ERP/仓库 |
| GitHub Actions run `53147168072`（PR #71） | 通过 | Python、Frontend、Container 三项必需检查通过；Squash 提交 `2580953 feat(review): 增加审核洞察工作台 (#71)`；分支验证后端 pytest 220 passed、2 skipped，前端类型检查、23 个测试文件 132 项测试与生产构建通过；覆盖来源与时间范围校验、UTC 日/周桶、无样本语义、分页、完整范围 CSV 字节级 BOM 与安全文件名、SLA 权限和 API 错误路径。仅修改前端与文档，未执行真实浏览器端到端下载联调 |
| GitHub Actions run `53146505666`（PR #74） | 通过 | Python、Frontend、Container 三项必需检查通过；Squash 提交 `c8ffbdc feat(inventory): 增加库存同步失败运行受控重试 (#74)`；分支验证 `tests/test_inventory_sync.py` 50 passed、完整 pytest 244 passed、2 skipped；覆盖状态限制、幂等冲突、404/503、认证/CSRF/可信操作人、异常脱敏、统一审计、响应脱敏和 SQLite 旧表兼容。Alembic `20261231_0013` 仅增加可空重试谱系列、自引用外键与索引；2 项 PostgreSQL 测试仍因未提供测试库跳过，未使用真实 ERP/仓库 |
| GitHub Actions run `53145662600`（PR #68） | 通过 | Python、Frontend、Container 三项必需检查通过；Squash 提交 `24c567e feat(execution): 增加季节性上下架窗口规则 (#68)`；新增 18 项季节执行测试，相关测试 70 passed，分支完整 pytest 238 passed、2 skipped；覆盖计划与时间窗口边界、UTC 阶段、主动暂停/限定恢复、人工与库存暂停保护、低库存阻断、幂等、逐项隔离、未知结果对账、权限与敏感信息脱敏。无数据库迁移，仅提供手动调用窗口，不含后台调度器 |
| GitHub Actions run `53138844881`（PR #70） | 通过 | Python、Frontend、Container 三项必需检查通过；Squash 提交 `3ec5f60 feat(rules): 增加库存规则只读批量预演 (#70)`；`tests/test_inventory_rule_preview.py` 定向 7 passed，覆盖最多 500 条、确定性的暂停/恢复/保护/跳过语义、只读与不调用适配器、权限、CSRF 和白名单 422 错误。无数据库迁移，未运行真实 ERP/仓库、Shopify 或真实网络写操作 |
| GitHub Actions run `53133529446`（PR #73） | 通过 | Python、Frontend、Container 三项必需检查通过；Squash 提交 `a54b8d5 feat(execution): 增加平台能力查询、执行筛选分页与本地 Shopify 协议模拟 (#73)`；分支完整 pytest 245 passed、2 skipped，前端 24 个测试文件 132 项通过，定向覆盖平台权限、筛选分页、显式平台提交、幂等隔离、本地确定性生成器和无网络模拟闭环。无数据库迁移，未使用真实 Shopify 店铺或凭据 |
| 五项 PR 合并后完整门禁（`develop` `0c96e19`） | 通过 | `uv run --no-sync ruff format --check .`：116 个文件符合格式；Ruff 无问题；Pyright `0 errors, 0 warnings, 0 informations`；`uv run --no-sync pytest -q`：220 passed、2 skipped；前端 `npm run typecheck`、22 个测试文件 114 项测试和 Vite 生产构建通过。2 项跳过均因本机未设置 `SELLERFLOW_TEST_DATABASE_URL`，不是失败 |
| GitHub Actions run `53093624085`（PR #67） | 通过 | Python、Frontend、Container 三项必需检查通过；Squash 提交 `0c96e19 feat(inventory): 增加库存同步适配与运行闭环 (#67)`；分支 pytest 143 passed、2 skipped，隔离 PostgreSQL 2 passed。并发迁移最终将库存同步顺延为 Alembic `20261231_0012`，依赖审核 SLA 的 `0011` |
| GitHub Actions run `53092754963`（PR #66） | 通过 | Python、Frontend、Container 三项必需检查通过；Squash 提交 `6cc5272 feat(execution): 接入 Shopify 开发测试店连接器 (#66)`；分支 pytest 170 passed、2 skipped。连接器仅通过 `httpx.MockTransport` 验证，未使用真实 Shopify 店铺或凭据 |
| GitHub Actions run `53092063931`（PR #65） | 通过 | Python、Frontend、Container 三项必需检查通过；Squash 提交 `277d92a feat(review): 增加审核质量趋势与 CSV 导出 (#65)`；分支 pytest 131 passed、2 skipped；覆盖空样本、来源过滤、UTC 日/周边界、非法参数、权限、CSV BOM/中文表头/注入防护与敏感内容排除，无数据库迁移 |
| GitHub Actions run `53091847422`（PR #64） | 通过 | Python、Frontend、Container 三项必需检查通过；Squash 提交 `d78ebff feat(listing): 支持商品资料更新派生任务与谱系 (#64)`；分支 pytest 122 passed、2 skipped，前端 22 个测试文件 114 项通过；覆盖来源归属继承、当前规则重算、谱系事件、权限和原子失败边界，无数据库迁移 |
| GitHub Actions run `53072601570`（PR #63） | 通过 | Python、Frontend、Container 三项必需检查通过；Squash 提交 `4f1e8e5 feat(listing): 增加审核 SLA 站内提醒与逾期升级 (#63)`；分支 pytest 122 passed、2 skipped；Alembic `20261231_0011` 创建 `review_sla_notifications`，未改写既有任务、事件或认证数据 |
| 三批合并后收口检查（`develop` `180157a`） | 通过 | `uv run --no-sync ruff format --check .`：97 个文件符合格式；Ruff、Pyright 0 errors；`uv run --no-sync pytest -q`：117 passed、2 skipped；前端 `npm run typecheck`、22 个测试文件 110 项测试与 Vite 生产构建通过 |
| GitHub Actions run `53004949084`（PR #61） | 通过 | Python 38s、Frontend 18s、Container 19s 全部通过；Squash 合并提交 `180157a feat(listing): 支持审核任务受控批量分配与认领 (#61)` |
| GitHub Actions run `53004680597`（PR #60） | 通过 | Python、Frontend 18s、Container 22s 全部通过；Squash 合并提交 `025d444 feat(frontend): 增加审核队列个人保存视图 (#60)` |
| GitHub Actions run `52995241957`（PR #59） | 通过 | Python、Frontend、Container 全部通过；Ruff、Pyright、观测与健康检查定向 15 项及完整 pytest 113 passed、2 skipped；Squash 合并提交 `a3437e4 feat(observability): 增加请求上下文与结构化访问日志 (#59)` |
| 审核任务批量分配分支检查 | 通过 | Ruff 格式与检查、Pyright 通过；`uv run --no-sync pytest -q`：106 passed、2 skipped；新增管理员流转、审核员认领/释放、权限越界、1/50 边界、422/404/409 和事务故障回滚测试 |
| 审核队列个人保存视图分支检查 | 通过 | `npm run typecheck`、22 个测试文件 110 项测试、`npm run build` 通过；覆盖用户隔离、刷新恢复、重命名、删除、非法名称、损坏载荷和本地存储异常 |
| 账号密码生命周期 Ruff 格式、Ruff 与 Pyright | 通过 | 95 files already formatted；Ruff 无问题；Pyright `0 errors, 0 warnings, 0 informations` |
| `uv run --no-sync pytest -q`（账号密码生命周期分支） | 通过 | 102 passed、2 skipped；覆盖本人改密成功、当前密码错误、弱/同密码、CSRF、跨会话撤销、目标账号锁定精确清除、管理员重置与权限、管理员自重置、停用账号、最后管理员、审计脱敏和 SQLite 旧限流表升级 |
| 隔离 PostgreSQL 集成测试（账号密码生命周期分支） | 通过 | 临时独立角色与数据库 2 passed；覆盖 Alembic 空库升级到 `20261231_0010`、失败锁定、管理员重置、目标会话撤销、新密码登录、统一审计和降级/再升级；测试后删除临时库和角色 |
| 前端类型、测试与构建（账号密码生命周期分支） | 通过 | `npm run typecheck`、21 个测试文件 93 个测试、Vite 生产构建通过；覆盖本人改密入口与一次性结果、本地校验、后端失败保留输入、管理员重置成功/失败、本人入口排除、API 路径和 CSRF |
| 账号密码生命周期真实页面渲染 | 通过 | 临时 SQLite + 真实 FastAPI/Vite + Chrome 无头完成审核员本人改密、返回登录页提示、旧密码拒绝及新密码登录；管理员账号管理页重置 reviewer1 后显示会话撤销与锁定清除结果，目标可用新密码重新登录。截图位于被忽略的 `artifacts/password-changed-login.png`、`artifacts/admin-password-reset.png`，未改开发库 |
| 失败动作受控重试分支 Ruff 格式、Ruff 与 Pyright | 通过 | Ruff 格式与检查无问题；Pyright `0 errors, 0 warnings, 0 informations` |
| `uv run --no-sync pytest -q`（失败动作受控重试分支） | 通过 | 96 passed、2 skipped；新增提交/暂停/恢复成功重试、重复明确失败、替代执行保护、未知结果拦截、幂等键复用、权限与可信操作人、统一审计测试 |
| 隔离 PostgreSQL 集成测试（失败动作受控重试分支） | 通过 | 临时独立数据库 2 passed；无新迁移，复用现有执行动作、事件和审计表回归通过；临时库已删除 |
| 前端类型、测试与构建（失败动作受控重试分支） | 通过 | `npm run typecheck`、20 个测试文件 83 个测试、Vite 生产构建通过；覆盖原因校验、幂等键复用、再次明确失败保留输入、成功回显、未知结果只显示对账入口 |
| 规则反馈迁移就绪修复检查 | 通过 | Ruff 格式与检查、Pyright 通过；pytest 89 passed、2 skipped；新增 Alembic head 与就绪检查版本一致性测试，本机 `/health/ready` 在重启后复核 |
| 规则反馈处置分支 Ruff 格式、Ruff 与 Pyright | 通过 | 94 个 Python 文件格式符合要求；Ruff 无问题；Pyright `0 errors, 0 warnings, 0 informations` |
| `uv run --no-sync pytest -q`（规则反馈处置分支） | 通过 | 88 passed、2 skipped；新增跨任务队列、最新判断归并、管理员处置、只读角色、处置改判、理由校验、404/422、任务详情、统一审计及 SQLite 新表测试 |
| 隔离 PostgreSQL 集成测试（规则反馈处置分支） | 通过 | 临时独立数据库 2 passed；Alembic 0009 创建处置表、管理员处置与审计、完整降级和重新升级通过；临时库已删除，未改本机开发库 |
| 前端类型、测试与构建（规则反馈处置分支） | 通过 | `npm run typecheck`、17 个测试文件 71 个测试、Vite 生产构建通过；覆盖引用来源任务、管理员填写理由处置、改判、只读角色、筛选、失败保留输入和任务详情处置结果 |
| 定稿修订分支 rebase 后检查 | 通过 | 与优先级/SLA 合并后 Ruff/Pyright 通过；pytest 86 passed、2 skipped；前端 typecheck、67 tests、生产构建通过 |
| 批量进度分支前端检查 | 通过 | TypeScript、15 个测试文件 60 个测试、Vite 生产构建通过；后端未改 |
| 批量导入增强分支前端检查 | 通过 | TypeScript、14 个测试文件 59 个测试、Vite 生产构建通过；后端未改动 |
| 优先级/SLA 分支 Ruff 格式、Ruff 与 Pyright | 通过 | `uv run --no-sync ruff format --check .`：91 files already formatted；Ruff 无问题；Pyright `0 errors, 0 warnings, 0 informations` |
| `uv run --no-sync pytest -q`（优先级/SLA 分支） | 通过 | 85 passed、2 skipped；覆盖默认优先级、修改/取消截止、非法优先级/空请求/无时区/过去时间、已批准 409、服务端 UTC 逾期、返回/批准 SLA 边界、组合筛选/两种排序、个人逾期/紧急计数、可信操作人、统一审计与 SQLite 旧库补列 |
| 隔离 PostgreSQL 集成测试（优先级/SLA 分支） | 通过 | 在临时独立测试角色与数据库运行，2 passed；Alembic 空库升级到 `20261231_0008`、完整业务（计划更新、过滤排序、统一审计）、降级/再升级与旧任务默认 normal/无截止通过；测试后删除临时库和角色 |
| 前端类型、测试与构建（优先级/SLA 分支） | 通过 | `npm run typecheck`、`npm test -- --run`、`npm run build` 均通过；16 个测试文件共 67 个测试；覆盖计划面板本地时间转 UTC、保存/取消/锁定/失败保留、队列优先级/逾期组合、详情回调、个人工作台逾期/紧急计数与徽标 |
| 优先级/SLA 页面真实渲染 | 通过 | 使用被 Git 忽略的临时 SQLite 与模拟任务启动真实 FastAPI/Vite，Chrome 无头浏览器登录后确认个人工作台显示逾期 2/紧急 1，逾期与 urgent 排在前面；审核工作台显示未处理任务的紧急/逾期徽标、计划面板、优先级与截止状态筛选及任务卡；截图位于 `artifacts/sla-overview.png`、`artifacts/sla-review-workspace.png`，未调用真实模型或修改业务库 |
| 本地容器构建（优先级/SLA 分支） | 未完成（环境网络） | `docker build --tag sellerflow-ai:sla-ci .` 在解析 `docker/dockerfile:1.7` 时访问 Docker Hub 匿名令牌超时；容器镜像需由 GitHub 托管 Container build smoke check 验证 |
| 批量导入分支静态与自动化检查 | 通过 | Ruff/Pyright 通过；pytest 79 passed、2 skipped；前端 typecheck、57 tests、生产构建通过 |
| 个人工作台分支静态与自动化检查 | 通过 | Ruff/Pyright 通过；pytest 78 passed、2 skipped；PostgreSQL 集成 2 passed；前端 typecheck、54 tests、生产构建通过 |
| 跟进协作分支静态与自动化检查 | 通过 | Ruff/Pyright 通过；pytest 77 passed、2 skipped；PostgreSQL 集成 2 passed；前端 typecheck、54 tests、生产构建通过 |
| 负责人分配分支 Ruff 格式、Ruff 与 Pyright | 通过 | 89 个文件格式符合要求；Ruff 无问题；Pyright `0 errors, 0 warnings, 0 informations` |
| `uv run --no-sync pytest -q`（负责人分配分支） | 通过 | 76 passed、2 skipped；新增审核员认领、禁止抢占、审计员 403、管理员改派、我的待办过滤、取消负责人及事件留痕测试 |
| 隔离 PostgreSQL 集成测试（负责人分配分支） | 通过 | 2 passed；Alembic 空库升级到 `0006`、完整业务、降级/再升级通过 |
| 前端类型、测试与构建（负责人分配分支） | 通过 | TypeScript 通过；13 个测试文件共 54 个测试通过；Vite 生产构建成功；新增认领、管理员账号过滤/改派及负责人筛选测试 |
| GitHub Actions run `52911923682`（PR #41） | 通过 | Python 19s、Frontend 18s、Container 19s；Squash 合入 `e9d0252`；之后 PR #42 收口验证已合入 `f84fb4f` |
| 前端同源代理 M1 端到端收口 | 通过 | 使用本地 `admin` 与临时审核员，在 `5173` 代理的新版后端上运行 `E2E-FLOW-437BD612`：最终 approved v4；事件包含 created、draft_edited、returned、reopened、恢复后的 draft_edited、修订与 approved；恢复来源审计、队列搜索、单份 JSON/CSV、批量 JSON 全部通过；临时审核员已停用 |
| 端到端规则的阻断分支 | 符合预期 | 恢复旧 AI 原稿时当前 `material_safety_claim` 规则重新发现 6 条阻断，审核按门禁拒绝；把相关措辞改成中性描述形成 v4 后再次审核通过，证明恢复不能绕过当前规则 |
| GitHub Actions run `52911923682`（PR #41） | 通过 | Python quality gates 19s、Frontend quality gates 18s、Container build smoke check 19s 全部 pass；Squash 合并提交 `e9d0252`，远程与本地任务分支已清理 |
| 批量交接分支 Ruff 格式、Ruff 与 Pyright | 通过 | 88 个文件格式符合要求；Ruff 无问题；Pyright `0 errors, 0 warnings, 0 informations` |
| `uv run --no-sync pytest -q`（批量交接分支） | 通过 | 75 passed、2 skipped；新增多定稿 JSON/CSV、请求顺序、白名单复用、混入待审核 409、缺失 404、重复/空/格式无效 422 测试 |
| 隔离 PostgreSQL 集成测试（批量交接分支） | 通过 | 2 passed；真实 PostgreSQL 审批后以认证 CSRF 请求批量导出，返回一个完整 JSON 项 |
| 前端类型、测试与构建（批量交接分支） | 通过 | TypeScript 通过；12 个测试文件共 52 个测试通过；Vite 生产构建成功；新增批量按钮、勾选、本页选择及带 CSRF 的 API 请求测试 |
| GitHub Actions run `52908104334`（PR #40） | 通过 | Python quality gates 35s、Frontend quality gates 23s、Container build smoke check 20s 全部 pass；Squash 合并提交 `18d7fba`，远程与本地任务分支已清理 |
| 历史恢复分支 Ruff 格式、Ruff 与 Pyright | 通过 | 88 个文件格式符合要求；Ruff 无问题；Pyright `0 errors, 0 warnings, 0 informations` |
| `uv run --no-sync pytest -q`（历史恢复分支） | 通过 | 74 passed、2 skipped；新增待审核恢复、当前版本/已批准拒绝、来源不存在 404、过短原因 422、新版本字段变化与检查重算、旧版本不变、审计详情测试 |
| 隔离 PostgreSQL 集成测试（历史恢复分支） | 通过 | 2 passed；真实 PostgreSQL 中人工 v2 后恢复 v1 为 v3，由另一审核员批准，核对恢复事件、版本时间线和定稿导出标题 |
| 前端类型、测试与构建（历史恢复分支） | 通过 | TypeScript 通过；12 个测试文件共 50 个测试通过；Vite 生产构建成功；新增待审核恢复表单、原因校验、成功清空及非待审核隐藏入口测试 |
| GitHub Actions run `52906468731`（PR #39） | 通过 | Python quality gates 23s、Frontend quality gates 23s、Container build smoke check 18s 全部 pass；Squash 合并提交 `c973e58`，远程与本地任务分支已清理 |
| 版本对照分支 Ruff 格式、Ruff 与 Pyright | 通过 | 88 个文件格式符合要求；Ruff 无问题；Pyright `0 errors, 0 warnings, 0 informations` |
| `uv run --no-sync pytest -q`（版本对照分支） | 通过 | 73 passed、2 skipped；新增多轮修改/退回/重开/通过事件按版本归类、三个不可变版本读取、当前稿不变和不存在版本 404/版本号 422 测试 |
| 隔离 PostgreSQL 集成测试（版本对照分支） | 通过 | 2 passed；真实 PostgreSQL 审批后读取 v1/v2 时间线并读取人工 v2 修订标题 |
| 前端类型、测试与构建（版本对照分支） | 通过 | TypeScript 通过；12 个测试文件共 48 个测试通过；Vite 生产构建成功；新增版本时间线、事件、任意目标切换、字段变化及接口失败提示测试 |
| GitHub Actions run `52904665534`（PR #38） | 通过 | Python quality gates 18s、Frontend quality gates 22s、Container build smoke check 18s 全部 pass；Squash 合并提交 `507ee77`，远程与本地任务分支已清理 |
| 队列查找分支 Ruff 格式、Ruff 与 Pyright | 通过 | 88 个文件格式符合要求；Ruff 无问题；Pyright `0 errors, 0 warnings, 0 informations` |
| `uv run --no-sync pytest -q`（队列查找分支） | 通过 | 72 passed、2 skipped；新增 SKU/商品名大小写不敏感搜索、来源/风险/缺失组合、风险/缺失排序、过滤后总数、分页和无效参数 422 测试 |
| 隔离 PostgreSQL 集成测试（队列查找分支） | 通过 | 2 passed；真实 PostgreSQL 创建任务后使用 `q`、来源、缺失与 `missing_desc` 组合过滤，核对总数和 SKU |
| 前端类型、测试与构建（队列查找分支） | 通过 | TypeScript 通过；11 个测试文件共 45 个测试通过；Vite 生产构建成功；新增组合筛选、清空、分页和 API 查询参数测试 |
| GitHub Actions run `52902139914`（PR #36） | 通过 | Python quality gates 23s、Frontend quality gates 22s、Container build smoke check 17s 全部 pass；Squash 合并提交 `3088993`，远程与本地任务分支已清理 |
| 定稿导出分支 Ruff 格式、Ruff 与 Pyright | 通过 | 88 个文件格式符合要求；Ruff 无问题；Pyright `0 errors, 0 warnings, 0 informations` |
| `uv run --no-sync pytest -q`（定稿导出分支） | 通过 | 71 passed、2 skipped；新增已批准 JSON/CSV 内容白名单、BOM/中文表头、未批准和已退回 409、未知任务 404、无效格式 422 及 CSV 公式转义测试 |
| 隔离 PostgreSQL 集成测试（定稿导出分支） | 通过 | 2 passed；在真实 PostgreSQL 审批链路后，由认证审核员成功导出已批准 JSON 并核对定稿标题和可信审核人 |
| 前端类型、测试与构建（定稿导出分支） | 通过 | TypeScript 通过；10 个测试文件共 42 个测试通过；Vite 生产构建成功；新增已批准任务 JSON/CSV 下载入口测试 |
| GitHub Actions run `52897436346`（PR #34） | 通过 | Python quality gates 23s、Frontend quality gates 21s、Container build smoke check 18s 全部 pass；Squash 合并提交 `ad059f3`，远程与本地任务分支已清理 |
| 退回修订分支 Ruff 格式、Ruff 与 Pyright | 通过 | 86 个文件格式符合要求；Ruff 无问题；Pyright `0 errors, 0 warnings, 0 informations` |
| `uv run --no-sync pytest -q`（退回修订分支） | 通过 | 69 passed、2 skipped；新增退回原因校验、重开/重复重开/已通过拒绝、重开后编辑和再次通过完整链路，以及旧 SQLite 事件表无损升级测试 |
| 隔离 PostgreSQL 集成测试（退回修订分支） | 通过 | 2 passed；空库升级到 `0005`、完整业务、旧任务来源迁移保留、完整降级和再次升级通过 |
| 前端类型、测试与构建（退回修订分支） | 通过 | TypeScript 通过；10 个测试文件共 41 个测试通过；Vite 生产构建成功；新增退回任务填写重开原因交互测试 |
| 本机 PostgreSQL 审核事件迁移 | 通过 | 本机从 `0004` 升级到 `0005`，`/alembic current` 为 head；新增 `reopened` 事件约束，未改写已有任务、版本和事件 |
| GitHub Actions run `52894827408`（PR #32） | 通过 | Python quality gates 24s、Frontend quality gates 12s、Container build smoke check 15s 全部 pass；Squash 合并提交 `ea0dc33`，远程与本地任务分支已清理 |
| 任务来源分支 Ruff 格式、Ruff 与 Pyright | 通过 | 83 个文件格式符合要求；Ruff 无问题；Pyright `0 errors, 0 warnings, 0 informations` |
| `uv run --no-sync pytest -q`（任务来源分支） | 通过 | 67 passed、2 skipped；新增默认来源、真实批次必填、内部来源不可夹带批次、旧来源拒绝和指标事件过滤测试 |
| 隔离 PostgreSQL 集成测试（任务来源分支） | 通过 | 2 passed；Alembic 先升级到 `0003` 写入旧任务再升级 `0004`，确认旧任务变为 `legacy_unclassified/trial_cohort=NULL`，随后完成完整降级、再升级和测试库清理 |
| 前端类型、测试与构建（任务来源分支） | 通过 | TypeScript 通过；10 个测试文件共 40 个测试通过；Vite 生产构建成功；新增内置样例默认构造来源及真实试用缺批次拒绝测试 |
| 本机 PostgreSQL 来源指标核对 | 通过 | 本机从 `0003` 升级到 `0004`；4 条历史任务均为 `legacy_unclassified`。默认 `real_trial` 返回 0 任务/0 漏报，`internal` 返回 0，`all` 返回 4 任务及 1 条内部漏报，证明历史内部验证不会污染真实业务指标 |
| 真实资料状态核对（2026-12-31） | 已纠正 | 用户确认没有真实商品资料；台账、规则目录、README 和页面说明均改为“构造样例/内部规则验证”，明确当时指标未按来源过滤、不能作为真实试用证据；相关静态检查、65 项后端与 38 项前端测试及构建通过 |
| GitHub Actions run `52891058846`（PR #29） | 通过 | Python quality gates 28s、Frontend quality gates 24s、Container build smoke check 22s 全部 pass；Squash 合并提交 `2a497a4`，远程头分支已自动删除 |
| Ruff、格式与 Pyright（规则修复分支） | 通过 | 81 个文件格式符合要求；Ruff 全部通过；Pyright `0 errors, 0 warnings, 0 informations` |
| `uv run --no-sync pytest -q`（规则修复分支） | 通过 | 65 passed、2 skipped；新增食品接触宣称在各买家可见区域的命中、阻断级别和普通用途反例测试 |
| 前端类型、测试与构建（规则修复分支） | 通过 | TypeScript 通过；9 个测试文件、38 个测试全部通过；Vite 生产构建成功；新增搜索词/结构化属性中文位置标签测试 |
| 构造 `VAC-BOTTLE-A102` 新规则只读回测 | 通过 | 该构造样例的历史报告保持不变；新规则离线读取同一 v1 草稿后命中 `attributes[4]`、`description`、`key_points[2]`，共 6 处 `material_safety_claim` 且全部为阻断问题；只证明规则回归，不是真实商品效果 |
| GitHub Actions run `52889595307`（PR #27） | 通过 | Python quality gates 29s、Frontend quality gates 14s、Container build smoke check 16s 全部 pass；Squash 合并提交 `eef355a`，远程头分支已自动删除 |
| `uv run --no-sync ruff check .`、Ruff 格式和 Pyright（2026-12-31） | 通过 | 79 个文件格式符合要求；Ruff 全部通过；Pyright `0 errors, 0 warnings, 0 informations` |
| `uv run --no-sync pytest -q`（2026-12-31） | 通过 | 63 passed、2 skipped；跳过的是需要独立 PostgreSQL 测试库的集成用例，新增反馈成功、覆盖后保留历史、旧问题拒绝和指标最新判断测试 |
| `SELLERFLOW_TEST_DATABASE_URL=… uv run --no-sync pytest tests/test_postgres_integration.py -q` | 通过 | 在 Docker 中临时创建隔离 `sellerflow_test` 后 2 passed，覆盖完整业务、Alembic 升级/降级/再升级，结束后删除测试库 |
| `npm run typecheck`、`npm test -- --run`、`npm run build`（`frontend/`，2026-12-31） | 通过 | TypeScript 通过；9 个测试文件、38 个前端测试通过；Vite 生产构建成功 |
| 本机 PostgreSQL migration `20261231_0002 → 20261231_0003` | 通过 | 新增两张反馈表后 `/health/ready` 返回 200；迁移只增表，不修改已有任务、版本和事件 |
| 内部规则验证：管理员接口记录构造样例漏报 | 通过 | 目标仓库独立实例登录本地 `admin` 后在构造样例 `VAC-BOTTLE-A102` v1 记录 1 条 `risk_claim/attributes` 疑似漏报；详情保留账号、片段和理由，现有指标返回漏报 1 条、涉及 1 个任务。该记录不是用户或真实运营人员对真实商品的反馈，且当前指标尚未按来源排除 |
| `uv run --frozen ruff check .` | 通过 | 退出码 0，所有检查通过 |
| `uv sync --locked --all-groups` | 通过 | 按远程 CI 等价命令同步锁定依赖成功 |
| `uv run --no-sync ruff format --check .` | 通过 | 退出码 0，42 个文件格式符合要求 |
| `uv run --frozen pyright` | 通过 | 退出码 0，0 errors、0 warnings、0 informations |
| `uv run --no-sync ruff check .` | 通过 | 所有检查通过；本轮补齐库存来源修复后的注释规范 |
| `uv run --no-sync pyright` | 通过 | 0 errors、0 warnings、0 informations |
| `uv run --no-sync pytest` | 通过 | 退出码 0，55 个测试全部通过；新增失败锁定、正确密码不可绕过、管理员账号管理和认证审计测试 |
| `npm ci`（`frontend/`） | 通过 | 按 `package-lock.json` 安装 97 个前端依赖包成功 |
| `npm run typecheck`（`frontend/`） | 通过 | TypeScript 严格类型检查退出码 0 |
| `npm test`（`frontend/`） | 通过 | 9 个测试文件、35 个测试全部通过；新增账号创建、密码清空、角色更新和后端保护错误展示 |
| `npm run build`（`frontend/`） | 通过 | Vite 生产构建成功，输出 JS 和 CSS；验证后保留构建产物在已被 Git 忽略的 `frontend/dist/` |
| `docker build --tag sellerflow-ai:ci .` | 未完成（环境网络） | Docker 29.6.1 可用，但解析 `docker/dockerfile:1.7` 时访问 `auth.docker.io/token` 连接超时，镜像尚未在本地完成构建；需由 GitHub 托管 Runner 验证 |
| PostgreSQL 16 集成测试 | 通过 | 使用 Docker 中独立 `sellerflow_test` 数据库完成全业务链路，以及 Alembic 空库升级、完整降级回滚和再次升级，2 项通过 |
| SQLite → PostgreSQL 本机迁移 | 通过 | 单事务迁移并核对 4 个审核任务、5 个版本、7 个审核事件、2 个执行任务、3 个动作、8 个执行事件、2 个库存观察和 1 个管理员；正式应用入口验证管理员登录、读取任务、认证审计和注销 |
| GitHub Actions run `52685609985` | 通过 | PR #1 上 Python quality gates、Frontend quality gates、Container build smoke check 全部 pass；容器运行时镜像已由托管 Runner 构建成功 |
| 真实模型 + SQLite 完整审核链路 | 通过 | 通过真实 DeepSeek 创建任务 `b96bd1c3-a616-4f33-ab6f-764116822dc8`，返回 `needs_review` v1；PATCH 修改标题生成人工 v2，原 AI 标题保持不变；通过后状态 `approved`、`approved_version=2`，审核人和意见写入历史；重复审核返回 409；停止并重启服务后仍能读取 approved v2 和 3 条事件 |
| Vite 代理与真实页面渲染 | 通过 | Vite 5173 代理的 GET 和 POST 均可访问本地 FastAPI；通过前端代理创建待审核任务 `0e4e7c61-4c8c-47ab-9ac3-ed9568341f78`；无头 Chrome 用真实任务渲染页面并截图到已忽略的 `artifacts/review-workbench-full.png`，确认三栏对照、检查报告、审核按钮和操作历史正常显示 |
| 用户手工试用构造样例 | 通过（用户反馈） | 用户使用新 SKU `VAC-BOTTLE-A102` 和替换后的保温杯构造资料在工作台完成一次手工测试并反馈通过；用户已确认没有真实商品资料，本次也未提供单任务耗时、人工修改比例、误报或漏报明细，因此不构成 M1-01、M1-06 的真实运营试用 |

## 完成记录

| 日期 | 完成内容 | 产物与证据 |
| --- | --- | --- |
| 2027-01-01 | 合并 PR #72，库存健康与补货待办只读视图进入 `develop` | GitHub Actions run `53148286953` 三项通过；Squash 提交 `a45c703 feat(inventory): 增加库存健康与补货待办只读视图 (#72)`；新增受 `execution:read` 保护的健康接口和五类可叠加问题筛选、全量摘要与稳定分页，旧 SQLite 缺列和规则表缺失仅做只读降级。库存中心改为直接消费服务端视图并区分空库与空筛选。无迁移，未修改真实库存来源或平台写入路径；合并前完整门禁为 Ruff 126 个文件符合、Pyright 0 errors、pytest 309 passed、2 skipped、前端 25 个文件 151 项通过，仍不代表真实 ERP/仓库已接入 |
| 2027-01-01 | 合并 PR #71，审核洞察工作台进入 `develop` | GitHub Actions run `53147168072` 三项通过；Squash 提交 `2580953 feat(review): 增加审核洞察工作台 (#71)`；新增真实试用来源与 UTC 日/周趋势查询、无样本空态、分页、当前完整范围 CSV 安全下载，以及当前用户 SLA 提醒、未读筛选、已读和管理员扫描入口。复用已合并后端接口，无数据库迁移或后端业务改动；验证记录不将未执行的真实浏览器端到端下载联调写成已完成 |
| 2027-01-01 | 合并 PR #74，库存同步失败运行受控重试进入 `develop` | GitHub Actions run `53146505666` 三项通过；Squash 提交 `c8ffbdc feat(inventory): 增加库存同步失败运行受控重试 (#74)`；失败或部分失败运行可创建带 `retry_of_run_id` 谱系的新运行，重放按幂等键、原运行和可信操作人隔离，适配器异常与 `reason` 不进入数据库、审计或响应。Alembic `20261231_0013` 仅增加可空列、外键和索引；默认未注入适配器仍返回 503，真实 ERP/仓库连接器仍待 M3-05 |
| 2027-01-01 | 合并 PR #68，季节性上下架窗口规则进入 `develop` | GitHub Actions run `53145662600` 三项通过；Squash 提交 `24c567e feat(execution): 增加季节性上下架窗口规则 (#68)`；新增手动触发的 UTC 窗口接口，开始前不写平台，窗口内只暂停 active 商品，季末只恢复由当前计划暂停且库存安全的商品，并使用稳定幂等键、逐项隔离、固定中文脱敏说明和未知结果对账。人工暂停、库存规则暂停和其他季节计划暂停保持受保护；无迁移，当前不含后台调度器、分布式锁、错过窗口补偿或运行告警 |
| 2027-01-01 | 合并 PR #70，sandbox 库存规则只读批量预演进入 `develop` | GitHub Actions run `53138844881` 三项通过；Squash 提交 `3ec5f60 feat(rules): 增加库存规则只读批量预演 (#70)`；新增受权限和 CSRF 保护的只读批量预演接口及执行快照批量查询，最多评估 500 条库存事实，按既有规则确定性预测暂停、恢复、保持不变或跳过；响应固定 `read_only: true`，不写业务数据、不调用平台适配器，422 不回显未知字段或敏感输入值。无迁移，未修改 listing、auth、frontend 业务路径；仍不代表真实 ERP/仓库库存同步已完成 |
| 2027-01-01 | 合并 PR #73，平台能力查询、执行筛选分页与本地 Shopify 协议模拟进入 `develop` | GitHub Actions run `53133529446` 三项通过；Squash 提交 `a54b8d5 feat(execution): 增加平台能力查询、执行筛选分页与本地 Shopify 协议模拟 (#73)`；新增执行平台能力接口、平台/状态筛选和服务端分页，执行中心增加平台选择与异常定位；新增本地确定性草稿生成器和仅驻留进程内的 Shopify 协议模拟器，通过独立显式工厂装配且不使用真实凭据或网络。无数据库迁移；普通入口仍只装配 sandbox，模拟结果不能作为真实授权、限流、模型质量或平台上线证据 |
| 2027-01-01 | 合并 PR #67，库存同步适配层与运行闭环进入 `develop` | GitHub Actions run `53093624085` 三项通过；Squash 提交 `0c96e19 feat(inventory): 增加库存同步适配与运行闭环 (#67)`；新增适配器协议、运行/逐项结果/事件表、幂等与可信操作人、逐项隔离及统一审计；Alembic `20261231_0012`，默认未配置适配器返回 503。真实 ERP/仓库连接器仍未实现 |
| 2027-01-01 | 合并 PR #66，Shopify 开发测试店连接器进入 `develop` | GitHub Actions run `53092754963` 三项通过；Squash 提交 `6cc5272 feat(execution): 接入 Shopify 开发测试店连接器 (#66)`；普通入口继续只装配 sandbox，显式开发入口支持白名单商品写入、状态更新、错误分类、对账、凭据隔离及固定脱敏边界，并记录 ADR 0011；仅以 MockTransport 验证，未完成真实授权测试店联调，配额与冷却仅限单进程 |
| 2027-01-01 | 合并 PR #65，审核质量趋势与 CSV 导出进入 `develop` | GitHub Actions run `53092063931` 三项通过；Squash 提交 `277d92a feat(review): 增加审核质量趋势与 CSV 导出 (#65)`；新增来源范围、UTC 日/周趋势分页和完整范围导出，严格校验 730 天查询跨度与 366 桶导出上限，无样本保持空值；CSV 带 BOM、中文表头、安全文件名和公式注入防护。无迁移，响应、CSV 和错误不输出商品原文、提示词、完整反馈理由或凭据；统一审计当前只读，因此未追加导出访问事件 |
| 2027-01-01 | 合并 PR #64，商品资料更新派生任务与谱系进入 `develop` | GitHub Actions run `53091847422` 三项通过；Squash 提交 `d78ebff feat(listing): 支持商品资料更新派生任务与谱系 (#64)`；新增认证派生接口和前端入口，继承来源归属、用修正资料重新生成并按当前规则检查，成功后才创建新 v1，原任务不变；事件记录来源、改动字段和原因，不新增迁移。重复提交缺少幂等保护 |
| 2027-01-01 | 合并 PR #63，审核 SLA 站内提醒与逾期升级进入 `develop` | GitHub Actions run `53072601570` 三项通过；Squash 提交 `4f1e8e5 feat(listing): 增加审核 SLA 站内提醒与逾期升级 (#63)`；新增管理员幂等扫描、当前用户提醒分页/未读过滤、接收人幂等已读和统一审计，Alembic `20261231_0011` 创建提醒表；只生成站内提醒，不自动改任务状态、不发送外部消息，也没有后台定时器。与 PR #67 的迁移编号冲突在合并后顺延，审核提醒保留 `0011`，库存同步使用 `0012` |
| 2026-12-31 | 合并 PR #61，审核任务受控批量分配与认领后端接口进入 `develop` | GitHub Actions run `53004949084` 三项通过；Squash 提交 `180157a feat(listing): 支持审核任务受控批量分配与认领 (#61)`；分支在合并前 rebase 到最新 `develop` 并重跑托管 CI |
| 2026-12-31 | 合并 PR #60，审核队列个人保存视图进入 `develop` | GitHub Actions run `53004680597` 三项通过；Squash 提交 `025d444 feat(frontend): 增加审核队列个人保存视图 (#60)`；视图仅保存在当前浏览器并按登录用户隔离 |
| 2026-12-31 | 合并 PR #59，请求上下文、结构化访问日志与敏感信息保护进入 `develop` | GitHub Actions run `52995241957` 三项通过；Squash 提交 `a3437e4 feat(observability): 增加请求上下文与结构化访问日志 (#59)`；固定白名单日志不包含请求正文、认证信息或业务原文 |
| 2026-12-31 | 完成 M1-27 本地账号密码修改与管理员重置闭环 | 新增认证改密/管理员重置接口、全量会话撤销、按规范化用户名清除失败锁定、`password_changed/password_reset` 审计、Alembic `0010`、登录后修改密码弹窗和管理员账号重置表单；后端 102 项、隔离 PostgreSQL 2 项、前端 93 项与构建通过；无 ADR |
| 2026-12-31 | 合并 PR #56，sandbox 明确失败动作受控重试进入 `develop` | GitHub Actions run `52965912023` 三项通过；Squash 提交 `f958913 feat(execution): 增加失败动作受控重试 (#56)`；临时工作目录和分支已清理 |
| 2026-12-31 | 完成 sandbox 明确失败动作受控重试 | 新增服务端可重试判定、认证重试接口、执行中心原因表单和审计事件；明确失败的提交、暂停或恢复可在原执行编号内重试，未知结果继续先对账，替代有效执行保护防止重复商品；无迁移/ADR，后端 96 项、隔离 PostgreSQL 2 项、前端 83 项与构建通过 |
| 2026-12-31 | 修复规则反馈迁移后服务就绪版本滞后 | 将 `REQUIRED_SCHEMA_REVISION` 同步到 Alembic `20261231_0009`，新增 head 一致性回归测试，避免数据库升级完成后 `/health/ready` 仍返回 503；后端 89 项通过 |
| 2026-12-31 | 合并 PR #52，规则反馈集中处置闭环进入 `develop` | GitHub Actions run `52959370350` 三项通过；Squash 提交 `845d8a4 feat(listing): 增加规则反馈处置闭环 (#52)`；本机开发库已升级到 Alembic `20261231_0009`，临时工作目录和分支已清理 |
| 2026-12-31 | 完成规则反馈集中处置闭环 | PR #52 新增跨任务反馈队列、管理员处置 API 与页面、任务详情最新结论和统一审计；Alembic `20261231_0009` 只新增处置表；后端 88 项、隔离 PostgreSQL 2 项、前端 71 项与构建通过；不自动修改规则或审批门禁，无 ADR |
| 2026-12-31 | 合并 PR #50，已批准定稿发起新修订任务进入 `develop` | GitHub Actions run `52956857394` 三项通过；Squash 提交 `e721e1e feat(listing): 支持从批准定稿发起新修订任务 (#50)`；远程分支和本地临时工作目录已清理 |
| 2026-12-31 | 完成已批准定稿发起新修订任务并与优先级/SLA 合并 | 新任务记录来源任务/版本/原因、支持可选新 SKU、按当前规则重算，原定稿不变；rebase 后后端 86 项、前端 67 项与构建通过 |
| 2026-12-31 | 完成批量导入分批进度与模板 | 五条一批、实时成功失败进度、当前批后停止、仅继续失败/未处理 SKU、CSV/JSON 模板下载；前端 60 项与构建通过 |
| 2026-12-31 | 完成批量导入 CSV 与失败项重试 | 前端支持 JSON/JSON Lines/CSV、BOM、引号内逗号换行和双引号转义、表头/列数/未闭合错误定位；部分失败仅重试失败 SKU。前端 59 项与构建通过 |
| 2026-12-31 | 完成审核任务优先级、截止时间与逾期 SLA | Alembic `20261231_0008`、任务模型/存储/API/统一审计、队列筛选排序、计划面板、任务计划徽标与个人工作台风险汇总；可信身份来自登录会话；后端 85 项、隔离 PostgreSQL 2 项、前端 67 项与生产构建通过 |
| 2026-12-31 | 完成商品资料批量导入 | 新增批量生成接口与前端弹窗，支持 JSON 数组/JSON Lines、1–50 条、重复 SKU 拒绝、来源批次校验、顺序生成及逐条成功失败结果；后端 79 项、前端 57 项与构建通过 |
| 2026-12-31 | 完成个人工作台与协作提醒 | 新增按登录用户汇总分配活动任务、未解决 @ 跟进和未分配待审核数量的接口；总览显示并可直接打开任务。无迁移；后端 78 项、PostgreSQL 2 项、前端 54 项与构建通过 |
| 2026-12-31 | 完成审核任务跟进备注与 @ 协作 | 新增独立协作表、Alembic 0007、备注追加与 @username 启用账号解析、解决状态/处理人/结论和工作台协作区；后端 77 项、PostgreSQL 2 项、前端 54 项与构建通过 |
| 2026-12-31 | 完成审核任务负责人分配与我的待办 | 新增 `assigned_reviewer_*` 可空字段、Alembic 0006、assigned/unassigned 审计事件和负责人筛选；管理员可分配/改派/取消，审核员只能认领空任务或释放自己，不能抢占；详情面板和任务卡显示负责人。后端 76 项、PostgreSQL 2 项、前端 54 项与构建通过 |
| 2026-12-31 | 完成 M1 审核工作台端到端收口验证 | 通过真实前端代理完整执行登录、修改、退回、重开、历史恢复、当前规则重算、风险修订、批准、时间线、搜索和单份/批量导出；未发现需改代码的阻断问题，临时审核员停用 |
| 2026-12-31 | 合并 PR #41，已批准定稿批量交接进入 `develop` | GitHub Actions run `52911923682` 三项通过；Squash 提交 `e9d0252 feat(listing): 增加已批准定稿批量交接 (#41)`；远程分支自动删除，本地同步后清理 |
| 2026-12-31 | 完成已批准定稿批量交接 | 已通过队列支持跨页勾选、本页选择/取消和批量 CSV/JSON 下载；后端按请求顺序校验 1 至 100 个去重任务，任一未批准/不存在即整批拒绝，复用单份白名单、BOM 和公式保护。无迁移/ADR；后端 75 项、PostgreSQL 集成 2 项、前端 52 项与构建通过 |
| 2026-12-31 | 合并 PR #40，历史版本恢复为新草稿进入 `develop` | GitHub Actions run `52908104334` 三项通过；Squash 提交 `18d7fba feat(listing): 支持从历史版本恢复为新草稿 (#40)`；远程分支自动删除，本地同步后清理 |
| 2026-12-31 | 完成历史版本恢复为新草稿 | 新增认证恢复接口与版本面板恢复表单；仅待审核任务可把非当前历史版本追加为下一版，重新核对当前事实并运行当前规则，事件记录来源版本、原因和可信操作人；已批准/已退回拒绝，旧版本和历史不被覆盖，统一审计可读显示恢复来源。无迁移/ADR；后端 74 项、PostgreSQL 集成 2 项、前端 50 项与构建通过 |
| 2026-12-31 | 合并 PR #39，多轮版本时间线与字段对照进入 `develop` | GitHub Actions run `52906468731` 三项通过；Squash 提交 `c973e58 feat(listing): 增加多轮修订时间线与版本对照 (#39)`；远程分支自动删除，本地同步后清理 |
| 2026-12-31 | 完成不可变版本时间线与任意版本业务对照 | 新增版本历史与指定版本只读接口，事件按版本归类；工作台展示 AI/人工版本作者和时间、修改/审核/重开事件，可任选两版并排对照标题、卖点、描述、搜索词、属性和检查摘要。无迁移/ADR；后端 73 项、PostgreSQL 集成 2 项、前端 48 项与构建通过 |
| 2026-12-31 | 合并 PR #38，审核队列高级查找进入 `develop` | GitHub Actions run `52904665534` 三项通过；Squash 提交 `507ee77 feat(listing): 增加审核队列组合查找与分页 (#38)`；远程分支自动删除，本地同步后清理 |
| 2026-12-31 | 完成审核队列搜索、组合筛选、排序与分页 | 列表接口增加 `q/data_source/has_risk/has_missing_fields/sort`，工作台侧栏增加搜索框、来源/风险/缺失筛选、四种排序、清空、匹配总数和每页 20 条分页；过滤后总数与选中任务保持一致且跨 SQLite/PostgreSQL 同语义。无数据库迁移和 ADR；后端 72 项、PostgreSQL 集成 2 项、前端 45 项与构建通过 |
| 2026-12-31 | 合并 PR #36，已批准定稿 JSON/CSV 交接导出进入 `develop` | GitHub Actions run `52902139914` 三项通过；Squash 提交 `3088993 feat(listing): 增加定稿 JSON/CSV 交接导出 (#36)`；远程分支自动删除，本地同步后清理 |
| 2026-12-31 | 完成已批准定稿 JSON/CSV 交接导出 | 新增只读白名单导出器、认证下载接口与工作台按钮；只允许已批准且版本一致的定稿，文件含页面内容和必要审核元数据，不含供应商原文或操作历史；CSV 支持 Excel BOM/中文表头并防公式注入。新增 ADR 0010 与文档；后端 71 项、PostgreSQL 集成 2 项、前端 42 项与构建通过 |
| 2026-12-31 | 合并 PR #34，退回任务重开修订闭环进入 `develop` | GitHub Actions run `52897436346` 三项通过；Squash 提交 `ad059f3 feat(listing): 支持退回任务重开修订 (#34)`；远程分支自动删除，本地同步后清理 |
| 2026-12-31 | 完成退回任务重开修订业务闭环 | 新增认证 `reopen` 接口、原因校验、`reopened` 事件与事务状态回退；工作台退回区允许填写原因重开并自动回到待审核队列，原退回人和意见仍保留，重开后可修改并再次审核。新增 Alembic `0005`、SQLite 无损重建兼容、ADR 0009 和文档。后端 69 项、PostgreSQL 集成 2 项、前端 41 项与构建通过 |
| 2026-12-31 | 合并 PR #32，任务来源与真实指标隔离进入 `develop` | GitHub Actions run `52894827408` 三项通过；Squash 提交 `ea0dc33 feat(listing): 增加任务来源与试用指标隔离 (#32)`；远程分支自动删除，本地同步后清理 |
| 2026-12-31 | 增加任务资料真实来源与真实试用批次，隔离业务指标和内部规则验证 | 新增 `real_trial/constructed_sample/test/legacy_unclassified`、批次约束、Alembic `0004`、旧 SQLite 安全补列、默认/内部/全部指标范围及来源计数；工作台新建任务必选来源并展示来源，真实试用缺批次会被拒绝。后端 67 项、隔离 PostgreSQL 集成 2 项、前端 40 项与构建通过；本机历史 4 任务保留为未分类，真实默认指标为 0 |
| 2026-12-31 | 纠正构造样例被表述为真实商品试用的口径错误 | 更新状态台账、规则目录、README、总览/新建任务/指标说明和代码中文说明；明确真实商品资料为 0、内部反馈不计作真实运营效果，并把任务来源与指标过滤列为下一项业务功能。Ruff、Pyright、后端 65 项、前端 38 项测试及构建通过 |
| 2026-12-31 | 合并 PR #29，接触材料宣称与风险扫描范围修复进入 `develop` | GitHub Actions run `52891058846` 三项通过；Squash 提交 `2a497a4 fix(listing): 修复接触材料宣称漏报 (#29)`；远程与本地任务分支清理 |
| 2026-12-31 | 修复构造样例暴露的接触材料宣称漏报并扩大风险扫描覆盖 | 新增 `material_safety_claim` 阻断规则，扫描标题、卖点、描述、搜索词和结构化属性；提示词避免把口头材料说明升级为食品级/BPA-free/LFGB 文案；新增合规规则目录记录构造样例、Amazon 官方依据、适用范围和变更门槛。后端 65 项、前端 38 项测试与构建通过；构造样例 v1 草稿只读回测命中 3 个区域共 6 处 |
| 2026-12-31 | 合并 PR #27，审核反馈采集进入 `develop` | GitHub Actions run `52889595307` 三项通过；Squash 提交 `eef355a feat(listing): 增加真实试用误报漏报反馈 (#27)`；远程与本地任务分支清理。该能力可用于真实试用，但当前尚无真实资料，已提交记录均属于内部验证 |
| 2026-12-31 | 建立审核反馈与误报/漏报采集能力 | 新增反馈/漏报数据模型、只追加表、Alembic `20261231_0003`、两个认证写接口、工作台反馈区和总览指标；记录明确提交的问题判断、误报率、漏报线索及对应解释。后端 63 项、PostgreSQL 集成 2 项、前端 38 项通过与构建通过；管理员接口在构造样例 `VAC-BOTTLE-A102` 记录 1 条内部规则验证 |
| 2026-12-29 | 建立产品方向、路线、协作约定与进度台账 | `docs/milestones.md`、`AGENTS.md`、`docs/status.md`、`README.md` |
| 2026-12-29 | 完成 M0-03、M0-04、M0-05：最小可运行服务、健康检查和测试基线 | `src/sellerflow/main.py`、`tests/test_health.py`；ruff、格式、pyright、pytest 和实际启动验证全部通过 |
| 2026-12-29 | 开始 M1：实现 AI 上架草稿第一版后端闭环 | 新增 `src/sellerflow/listing/`、`src/sellerflow/api/listing_drafts.py`、`examples/thermos_bottle.json`、`.env.example` 及 20 个新增测试；静态检查和 22 个测试通过；真实模型调用因 HTTP 401 尚未完成，因此 M1-02 至 M1-05 未标记完成 |
| 2026-12-29 | 完成真实模型端到端联调，M1-02、M1-03、M1-05 标记完成 | 保温杯样例经真实 DeepSeek 返回 HTTP 200；事实依据逐条核对通过，草稿字段引用通过，缺失包装清单被正确报告；未执行任何真实店铺操作 |
| 2026-12-29 | 按用户要求建立中文注释规范并回填当前代码说明 | `AGENTS.md` 增加代码与中文注释规范；`src/` 和 `tests/` 下现有 Python 文件补充中文文档字符串、关键逻辑和异常分支的中文行内注释；ruff、格式、pyright 和 22 个测试全部通过 |
| 2026-12-29 | 补齐人工审核工作台的产品范围与任务规划 | 明确 M1 需要后端持久化、内部前端审核页面、版本与操作留痕；新增 M1-07 至 M1-09 待办；本项只更新规划文档，没有实现新功能 |
| 2026-12-30 | 完成 M1-07 与 M1-09 本地基线：审核任务持久化、人工修改、通过/退回和操作留痕 | 新增 `task_models.py`、`task_store.py`、`task_service.py`，扩展 5 个审核任务接口和 SQLite 表结构；真实模型完成创建、人工修改、通过、重复审核 409 和重启读取验证；后端 30 个测试通过 |
| 2026-12-30 | 完成 M1-08：React + TypeScript 运营审核工作台 | 新增 `frontend/`、API 客户端、队列侧栏、新建任务弹窗、三栏审核工作区、审核动作面板、操作历史、样式和 4 个测试文件；类型检查、13 个测试、生产构建、Vite 代理和真实 Chrome 渲染通过；记录 ADR 0003 |
| 2026-12-30 | 用户完成新样例手工验证并反馈通过 | 用户使用 `VAC-BOTTLE-A102` 和新的供应商资料进行操作；记录为用户反馈，未采集量化效率和质量指标 |
| 2026-12-30 | 完成 M0-07 并准备 M0-06 持续集成 | 补齐架构、技术栈 ADR、运行手册；保留远程 PR 模板、贡献规范和容器构建文件，CI 增加 Python、容器和前端质量任务；本地等价门禁通过，托管运行待 PR 推送 |
| 2026-12-30 | 创建新仓库并建立治理基线 | 新建私有仓库 `mezhate123/sellerflow-ai-platform`；`main` 根提交 `7e42651` 仅含治理文档和 CI；创建并设为默认的 `develop` 同样不含应用代码；仓库只能 Squash、合并后自动删分支 |
| 2026-12-30 | 推送功能分支、创建 PR #1 并通过托管 CI，完成 M0-06 与 M0 | `feat/listing-review-workbench` 提交 `9243d7e` 初始化工作台，`085c12a` 补齐 `.python-version`；PR #1 目标 `develop`；GitHub Actions run `52685609985` 三项通过 |
| 2026-12-30 | 合并 PR #1，建立首个受审查的应用基线 | PR #1 最新 run `52685951934` 三项通过，Squash 合并提交 `afe44c7 feat(listing): 初始化 AI 上架审核工作台 (#1)` 进入 `develop`；远程与本地任务分支已删除，`main` 保持 `7e42651` 治理基线 |
| 2026-12-30 | 公开新仓库并启用服务端企业级保护 | `main`、`develop` 均启用严格必需检查、PR、管理员保护、禁止强推/删除、线性历史、对话解决；Secret Scanning 与推送保护 enabled；合并策略为 Squash-only 并自动删除头分支 |
| 2026-12-30 | 建立 M2 平台执行底座（受控 sandbox） | 新增适配器协议、内存模拟平台、执行任务/动作/事件 SQLite 表、提交停恢复对账接口和 7 个可靠性测试；37 个后端测试、Ruff、Pyright 与格式检查通过；真平台尚未接入 |
| 2026-12-30 | 合并 PR #4，平台执行底座进入 develop | PR #4 的 Python、前端、容器三项托管检查通过，Squash 提交 `138858c feat(execution): 建立平台执行与对账基础底座 (#4)`；远程与本地功能分支已删除 |
| 2026-12-30 | 完成 M2-04 前端平台执行中心 | 新增 ExecutionCenter 组件、执行 API 客户端、主导航和页面样式；支持已批准草稿提交 sandbox、暂停/恢复/对账、外部编号、错误、幂等动作和审计时间线；TypeScript、14 个前端测试与生产构建通过 |
| 2026-12-30 | 合并 PR #6，执行中心进入 develop | GitHub Actions run `52723024451` 三项通过；Squash 提交 `0186a17 feat(frontend): 增加平台执行中心页面 (#6)`；远程与本地任务分支已删除 |
| 2026-12-30 | 完成 M3 sandbox 库存自动化规则 | 后端新增库存上报、人工暂停保护、自动暂停恢复与派生幂等；前端执行中心新增库存规则面板；后端 40 个测试、前端 15 个测试、静态检查和构建通过 |
| 2026-12-30 | 新增运营总览页面并梳理前端页面地图 | 默认首页汇总审核与执行指标、四段流程导航、待办和执行异常；新增 docs/frontend-pages.md 规划总览、审核、执行、库存、审计、登录权限页面；前端 17 个测试、类型检查与构建通过 |
| 2026-12-30 | 合并 PR #10，运营总览进入 `develop` | GitHub Actions run `52759513206` 的 Python、前端、容器三项检查全部通过；Squash 提交 `64f2bfd feat(frontend): 增加运营总览首页与页面流程地图 (#10)`；远程头分支已自动删除 |
| 2026-12-30 | 合并 PR #11，sandbox 库存中心进入 `develop` | GitHub Actions run `52759797354` 的 Python、前端、容器三项检查全部通过；Squash 提交 `11c05bf feat(frontend): 增加 sandbox 库存中心页面 (#11)`；远程头分支已自动删除 |
| 2026-12-30 | 完成独立审计中心本地实现 | 新增只读跨领域审计 API 与 CSV 导出，统一归并审核、执行和库存事件并排除库存重复镜像；新增独立前端检索、筛选、分页和下载页面；后端 48 个、前端 27 个测试与完整静态检查、构建通过 |
| 2026-12-30 | 合并 PR #12，独立审计中心进入 `develop` | GitHub Actions run `52760834293` 的 Python、前端、容器三项检查全部通过；Squash 提交 `67d434e feat(audit): 增加跨领域只读审计中心 (#12)`；远程头分支已自动删除 |
| 2026-12-30 | 完成 sandbox 规则版本配置本地实现 | 新增真实生效的阈值/启停版本、默认规则、乐观并发、幂等重试、批量规则快照和统一审计接入；新增规则配置前端与版本历史；相关后端 19 项、前端 31 项测试通过 |
| 2026-12-30 | 合并 PR #13，sandbox 规则配置进入 `develop` | GitHub Actions run `52761774797` 的 Python、前端、容器三项检查全部通过；Squash 提交 `19b6759 feat(rules): 增加 sandbox 库存规则版本配置 (#13)`；远程头分支已自动删除 |
| 2026-12-30 | 完成本地登录与角色权限基线 | 新增 scrypt 密码哈希、本地用户、HttpOnly 可撤销会话、CSRF、四角色后端权限矩阵、可信操作人覆盖和修改者禁止自批；前端新增登录门禁、会话恢复与退出；后端 53 个、前端 33 个测试通过并记录 ADR 0005 |
| 2026-12-30 | 合并 PR #15，本地认证基线进入 `develop` | GitHub Actions run `52764822158` 的 Python、前端、容器三项检查全部通过；Squash 提交 `48dccc1 feat(auth): 增加本地登录与后端角色权限 (#15)`；远程头分支已自动删除 |
| 2026-12-30 | 完成登录限流、账号管理与认证审计 | 15 分钟 5 次失败锁定、最后管理员保护、管理员创建/启停/换角色、认证事件进入统一审计和管理员页面；后端 55、前端 35 个测试通过 |
| 2026-12-30 | 接入 PostgreSQL 并迁移现有本机数据 | 新增 Docker Compose PostgreSQL 16、psycopg 连接适配、只读审计连接、SQLite 一次性迁移工具和集成测试；本机全部业务存储已切换 PostgreSQL，原管理员与审核执行数据验证可读 |
| 2026-12-30 | 完成 PostgreSQL 版本化迁移与连接池 | 新增 Alembic 首个完整基线和隔离库升级/降级验证、psycopg 读写/只读连接池、Compose API 启动前迁移及运维文档；实际库登记基线且数据保持不变 |
| 2026-12-30 | 完成 PostgreSQL 备份与隔离恢复演练 | 本机 Docker 生成自定义格式备份、SHA-256/表行数清单并恢复至隔离库核对后删除；备份 35,892 字节，恢复 revision 和全部表行数一致 |
| 2026-12-30 | 合并 PR #21，数据库版本迁移与连接池进入 `develop` | GitHub Actions run `52777073199` 的 Python、前端、容器三项检查全部通过；Squash 提交 `83f166f feat(storage): 增加版本化迁移与连接池 (#21)`；远程头分支已自动删除 |
| 2026-12-30 | 完成数据库就绪检查 | `/health/ready` 验证 PostgreSQL 查询与 Alembic 当前 revision，失败返回 503；SQLite 测试兼容路径保持可用，存活检查不依赖数据库 |
| 2026-12-30 | 完成 M1 审核效率与质量指标 | 新增已保存任务周期、人工编辑任务率、人工保存次数、平均改动字段、风险与缺失任务统计及总览展示；明确不将编辑率误称为大幅修改比例，后端 58 项、前端 35 项测试通过 |
| 2026-12-30 | 完成可执行审核问题与审批门禁 | 新增稳定问题编号/严重级别/修改建议、逐项处理理由、版本继承和 PostgreSQL Alembic 0002；健康安全宣称与无条件保证未处理时拒绝通过；后端 62 项、前端 36 项测试通过 |
| 2026-12-30 | 合并 PR #19，PostgreSQL 存储接入进入 `develop` | GitHub Actions run `52773761721` 的 Python、前端、容器三项检查全部通过；Squash 提交 `b44f792 feat(storage): 接入 PostgreSQL 并迁移现有数据 (#19)`；远程头分支已自动删除 |
| 2026-12-30 | 合并 PR #17，登录限流和账号管理进入 `develop` | GitHub Actions run `52769679941` 的 Python、前端、容器三项检查全部通过；Squash 提交 `a9efdd5 feat(auth): 增加登录限流与账号管理 (#17)`；远程头分支已自动删除 |
| 2026-12-30 | 新增 sandbox 库存中心前端页面 | 展示模拟库存 SKU/可售合计/零库存/库存规则暂停/人工暂停、三条规则说明、状态筛选清单和暂停来源；执行中心入口保留；TypeScript、17 个前端测试与生产构建通过 |
| 2026-12-30 | 补齐库存中心正确性与回归测试 | 库存中心改为读取全部执行分页并按执行记录汇总；有效暂停来源同时要求 `paused` 状态；人工恢复或补货恢复确认 `active` 后清除库存规则暂停标记；新增 1 项后端测试与 5 项前端测试，后端 43 个、前端 22 个测试全部通过 |
| 2026-12-31 | 合并 M2-05，已批准定稿批量提交到 sandbox 进入 `develop` | 执行中心新增多选候选、五份并发小批次、逐项状态、批次边界停止和仅继续失败/未处理项；每份草稿独立幂等键，网络未确认复用原键，成功项不再提交；复用既有单份 POST 接口，无后端改动、迁移或 ADR。前端 19 个测试文件 79 个测试、typecheck 与生产构建通过；Python 89 项、2 项 PostgreSQL 跳过、Ruff 与 Pyright 通过 |

## 下一步

1. 在取得合法授权的 Shopify 开发测试店、官方 API 授权和最小必要凭据后，完成显式开发入口的真实网络联调；随后再设计生产授权、销售渠道发布控制、跨进程限流与运维方案。普通入口继续保持 sandbox，MockTransport 和本地协议模拟结果不得作为真实店铺证据。
2. 在取得真实 ERP/仓库系统资料后实现库存源适配器、授权管理、字段映射与生产同步验证；在此之前保持默认 503，不配置伪造凭据，也不把现有适配层、失败重试、只读批量预演、库存健康视图与 sandbox 规则验证当作 M3-05 完成。
3. 为季节窗口另行设计并实现后台调度、分布式锁、可靠触发、错过窗口补偿、运行告警和部署幂等方案；在完成并验证前，PR #68 仅作为人工按需触发的 UTC 规则窗口，不表述为无人值守自动上下架。
4. 使用合法真实商品资料开展 M1 真实审核试用，确认目标客户与成功指标目标值，并从 `real_trial` 趋势观察人工编辑、误报/漏报、周期和规则反馈；真实样本仍为零时不推断误报率或趋势改善。

## 待决策与风险

| 事项 | 当前情况 | 影响 |
| --- | --- | --- |
| 首个试点平台 | 按建议暂定 Amazon US | 当前字段要求和检查规则按 Amazon US 编写；最终试点仍需确认 |
| 目标客户与试点资料 | 用户已确认没有真实商品资料；本机只有构造样例、工程样例和内部规则验证 | 无法开展真实审核试用、估计真实误报率或验证类目规则；缺少合法真实资料会阻塞 M1 价值证据和进入 M2 的业务判断 |
| 任务来源声明 | 新任务的操作人选择真实试用、构造样例或测试；系统校验字段组合但不能独立证明资料真实性和授权 | 错误选择真实试用仍可能污染指标；需要培训、身份审计和后续对授权资料的抽查，不能把来源字段当作真实性认证 |
| 定稿导出后的数据管理 | JSON/CSV 文件只含定稿页面内容和必要审核元数据，但不含外部平台回执或使用记录 | 文件离开系统后的复制、转发和导入由运营所在组织管理；下载不代表已上架，后续仍需平台执行或人工核对 |
| 成功指标目标值 | 未确定 | 决定 M1 是否有足够证据进入 M2 |
| 真实店铺与平台接口授权 | PR #66 已提供显式 Shopify 开发测试店连接器，但只用 `httpx.MockTransport` 验证；PR #73 增加平台能力查询和仅显式工厂启用的本地协议模拟器；合法测试店、官方授权和真实网络联调尚未完成，生产授权与发布渠道控制也未实现 | 普通入口仍只装配 sandbox，未配置连接器时提交 Shopify 返回 503；当前结果不代表真实店铺可上线。配额预算与冷却仅在单进程有效，多实例部署仍需平台限流兜底和共享监控 |
| 本地 Shopify 协议模拟 | PR #73 的模拟器不访问网络、不读取真实 `SHOPIFY_*` 环境变量，响应丢失和 GraphQL 错误只能通过 Python 对象注入；本地确定性生成器不是模型质量或类目规则评估依据 | 可用于验证协议适配、人工审核门禁、对账和脱敏边界，不能替代真实授权、真实网络故障、平台限流或模型效果验证；普通入口仍保持 sandbox |
| ERP/仓库库存接入 | PR #67 已完成适配器协议、运行/逐项结果/事件持久化、幂等与 sandbox 规则闭环，PR #74 增加失败运行受控重试和谱系，PR #70 增加只读批量预演，PR #72 增加 sandbox 执行快照的库存健康与补货待办只读视图；仍无真实 ERP/仓库连接器、账号、授权、接口文档或库存字段映射 | 默认未注入适配器时返回 503；现有能力只能证明协议、持久化、受控重试、失败隔离、规则预演和只读投影，不能作为生产库存同步或 M3-05 已完成的证据。健康视图也不得被页面描述为真实库存系统 |
| 季节窗口执行与自动调度 | PR #68 已提供手动调用、带 UTC 阶段判断的暂停/恢复窗口，以及来源保护、低库存阻断、稳定幂等键、逐项隔离和未知结果对账 | 当前没有后台调度器、分布式锁、错过窗口补偿、可靠任务队列或运行告警；运营必须主动调用接口，不能把该能力描述为无人值守自动上下架。未知暂停经对账仍为 `UNKNOWN` 时，季末会保守跳过恢复 |
| 代码托管平台 | 公开仓库 `mezhate123/sellerflow-ai-platform`，默认 `develop`；`main` 与 `develop` 服务端保护已启用，三项必需检查、管理员保护、禁止强推/删除、线性历史、对话解决、Secret Scanning 和推送保护生效 | 单人维护阶段必需批准数暂为 0，但必须通过 PR 与 CI；增加第二位稳定维护者后提高到至少 1 |
| 前端技术栈与部署方式 | 已按 ADR 0003 使用 React + TypeScript + Vite；仅完成本地开发服务器验证 | 正式部署还需要确定静态资源托管、HTTPS、访问控制和前后端发布方式 |
| 审核身份与权限方式 | 本地分支已使用 scrypt 账号、HttpOnly 会话、CSRF、角色授权、可信操作人、登录限流、账号管理和密码修改/重置闭环；生产 HTTPS Secure Cookie、多租户、外部身份和企业密码策略尚未完成 | 本地改密/重置会撤销目标全部会话并清除目标锁定；仍只适合单机受控试用，不能视为生产身份系统 |
| 数据库备份与生产存储 | 本机使用 Docker PostgreSQL 16、独立卷、Alembic 版本化 DDL 和读写/只读连接池；已有一次性迁移和人工 `pg_dump` 示例 | 尚无自动备份恢复与恢复演练、生产 TLS 和连接池容量压测；生产使用前仍需完成这些硬化项 |
| 结构化访问日志 | PR #59 已提供请求编号、固定字段单行 JSON、异常请求记录和敏感信息排除边界 | 尚未接入集中日志采集、检索保留策略、链路追踪、指标和自动告警；日志只适合作为当前受控部署的基础观测信号 |
| SLA 口径与提醒 | 逾期按服务端当前 UTC 时间与截止时间瞬时比较；仅待审核/已退回计算，已批准结束 SLA。PR #63 已提供管理员手工扫描、站内即将到期/逾期/逾期升级提醒、接收人幂等已读和统一审计，PR #71 已提供当前用户提醒页面、未读筛选与角色受控操作入口 | 当前没有工作日历、节假日、暂停时钟、后台定时扫描、邮件/短信或自动改变审核状态；需要管理员调用扫描接口才生成新提醒，读取 API 不会自动升级任务 |
| 计划调整权限 | 具备 `listing:edit` 的管理员/审核员可调整待审核或已退回任务的优先级与截止时间，不要求是当前负责人 | 当前适合受信任审核团队协作；若后续要求“只有负责人或主管可调”，需在角色基础上增加对象级权限规则 |
| 审核质量趋势、洞察与导出审计 | PR #65 已按来源与 UTC 日/周桶严格聚合，空样本保持 `null`/`no_samples`，CSV 有 BOM、中文表头、公式注入防护和 366 桶导出限制；PR #71 提供默认真实试用最近 30 个完整 UTC 日的洞察页面、完整范围下载和空样本展示 | 无真实样本时只能确认口径和无样本语义，不能据此判断改善；当前统一审计没有通用追加入口，趋势查询和 CSV 下载不留下访问安全事件，PR #71 也未执行真实浏览器端到端下载联调；生产若要求下载留痕需先补齐统一审计写入模型 |

