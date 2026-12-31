# 项目进度与当前计划

最后更新：2026-12-31

本文是项目实际进度的唯一台账。长期方向和阶段路线见 `docs/milestones.md`。状态只使用：待办、进行中、已完成、受阻、暂缓。

## 当前快照

- 当前阶段：PR #49 优先级/SLA 与 PR #50 已批准定稿发起新修订任务均已合入 `develop`。
- 项目现状：rebase 合并后后端 86 个常规测试、2 个隔离 PostgreSQL 集成测试和前端 67 个测试通过；Ruff、Pyright、TypeScript 与生产构建通过。
- 当前重点：已批准定稿可复制定为新待审核 v1，保留来源任务/版本和原因，按当前规则重算，原定稿不变；M1-25 已收口。
- 下一项任务：待统筹选择下一项业务闭环；真实审核试用和类目规则校准仍需用户提供真实商品与平台资料。
- 当前阻塞：没有获授权的真实商品资料，无法开展真实审核试用、估计真实误报率或形成进入 M2 的业务判断；真实平台写入和 ERP/仓库同步也仍需用户先提供测试店铺、账号、授权与接口资料。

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
| M1-06 | 用样本集评估效果 | 进行中 | 审核指标默认只统计 `real_trial` 任务及其编辑和反馈，可用 `scope=internal` 查看构造样例/测试、`scope=all` 核对全部并附来源计数。旧任务迁为历史未分类；本机真实试用指标为 0 任务、0 漏报，内部范围的 1 条构造样例验证不会污染业务指标。真实样本仍为 0，无法判断修改比例、真实误报率或是否进入 M2 |
| M1-07 | 后端审核任务保存与审核接口 | 已完成 | `src/sellerflow/listing/task_store.py` 使用 SQLite 保存任务、版本和事件；`POST/GET/PATCH` 与 `/review` 共 5 个接口已实现并完成真实模型联调。AI 原稿为 v1，人工修改追加版本；通过记录 `approved_version`，退回必须填写原因；重复审核或修改已关闭任务返回 409；服务重启后仍可读取任务和完整历史 |
| M1-08 | 内部审核前端页面 | 已完成 | `frontend/` 使用 React + TypeScript + Vite 实现待审核队列、来源标记与新建来源选择、三栏原文/事实/草稿对照、缺失和风险报告、编辑、通过/退回/重开、定稿下载、反馈和操作历史；当前 `npm run typecheck`、10 个测试文件共 42 个 Vitest 测试、生产构建通过，真实运营试用尚未进行 |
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

## M2 执行底座任务看板

| 编号 | 任务 | 状态 | 证据与边界 |
| --- | --- | --- | --- |
| M2-01 | 平台适配器协议与内存模拟平台 | 已完成（沙箱范围） | `execution/sandbox.py` 支持幂等提交、暂停、恢复和状态读回；不连接真实店铺，状态不跨进程持久化 |
| M2-02 | 执行任务、幂等动作、未知结果对账与审计 | 已完成（沙箱范围） | `execution/store.py`、`service.py` 与 `/api/v1/executions` 实现先写意图、幂等键、明确失败/未知分类、读回对账和事件时间线 |
| M2-03 | 真实平台连接器与授权联调 | 待办 | 需要合法测试店铺和官方 API 授权；禁止用抓取或绕过登录替代 |
| M2-04 | 前端执行中心与真实状态展示 | 已完成 | React 页面支持选择已批准草稿提交 sandbox、外部编号与状态、失败原因、暂停/恢复/对账、幂等动作和审计时间线；显著标注模拟平台，网络重试复用幂等键 |

## M3 库存规则任务看板

| 编号 | 任务 | 状态 | 证据与边界 |
| --- | --- | --- | --- |
| M3-01 | 库存为 0 自动暂停与补货恢复规则 | 已完成（sandbox 范围） | `update_inventory` 保存库存观察并调用既有暂停/恢复流程；只恢复 `paused_by_inventory=true` 的商品 |
| M3-02 | 人工暂停保护与自动动作幂等审计 | 已完成（sandbox 范围） | 人工暂停保持 paused；自动动作 actor 为库存规则引擎，派生幂等键防止重复平台效果 |
| M3-03 | 执行中心库存上报与规则展示 | 已完成 | 页面可填模拟库存并触发规则，显示最近库存和暂停来源 |
| M3-04 | sandbox 批量库存清单导入 | 已完成 | `/inventory/batch` 最多 500 SKU，逐项返回自动暂停/恢复/无需动作/跳过；未知或归属不唯一安全跳过，前端支持粘贴清单与查看结果 |
| M3-05 | 真实 ERP/仓库库存同步与生产规则配置 | 待办 | 当前库存为手工模拟或导入文本，不来自真实库存系统 |
| M3-06 | sandbox 库存规则版本配置 | 已完成 | PR #13 已合入默认阈值 0、可调非负阈值/启停、不可变版本、乐观并发、幂等更新和统一审计；只影响后续库存观察 |

## 最近验证记录

验证时间：2026-12-31，范围为当前后端、前端、模型联调、构造样例回归和 PostgreSQL 持久化；真实商品运营试用尚未开始。

| 检查 | 结果 | 说明 |
| --- | --- | --- |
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

## 下一步

1. 推送 rebase 后的 `feat/approved-revision-task`，等待三项 CI 通过后 Squash 合并。
2. 完成后等待用户前端人工验收；真实商品、平台账号或 ERP/库存资料具备后再推进外部接入。

## 待决策与风险

| 事项 | 当前情况 | 影响 |
| --- | --- | --- |
| 首个试点平台 | 按建议暂定 Amazon US | 当前字段要求和检查规则按 Amazon US 编写；最终试点仍需确认 |
| 目标客户与试点资料 | 用户已确认没有真实商品资料；本机只有构造样例、工程样例和内部规则验证 | 无法开展真实审核试用、估计真实误报率或验证类目规则；缺少合法真实资料会阻塞 M1 价值证据和进入 M2 的业务判断 |
| 任务来源声明 | 新任务的操作人选择真实试用、构造样例或测试；系统校验字段组合但不能独立证明资料真实性和授权 | 错误选择真实试用仍可能污染指标；需要培训、身份审计和后续对授权资料的抽查，不能把来源字段当作真实性认证 |
| 定稿导出后的数据管理 | JSON/CSV 文件只含定稿页面内容和必要审核元数据，但不含外部平台回执或使用记录 | 文件离开系统后的复制、转发和导入由运营所在组织管理；下载不代表已上架，后续仍需平台执行或人工核对 |
| 成功指标目标值 | 未确定 | 决定 M1 是否有足够证据进入 M2 |
| 真实店铺与平台接口授权 | 尚未提供 | M1 不依赖真实写入；M2 之前必须明确授权范围和操作边界 |
| ERP/仓库库存接入 | 尚未提供真实系统、账号、授权、接口文档和库存字段资料 | 当前库存仍为 sandbox 模拟/手工导入，不能把 M3 规则验证当成生产库存自动化的证据 |
| 代码托管平台 | 公开仓库 `mezhate123/sellerflow-ai-platform`，默认 `develop`；`main` 与 `develop` 服务端保护已启用，三项必需检查、管理员保护、禁止强推/删除、线性历史、对话解决、Secret Scanning 和推送保护生效 | 单人维护阶段必需批准数暂为 0，但必须通过 PR 与 CI；增加第二位稳定维护者后提高到至少 1 |
| 前端技术栈与部署方式 | 已按 ADR 0003 使用 React + TypeScript + Vite；仅完成本地开发服务器验证 | 正式部署还需要确定静态资源托管、HTTPS、访问控制和前后端发布方式 |
| 审核身份与权限方式 | 本地分支已使用 scrypt 账号、HttpOnly 会话、CSRF、角色授权和可信操作人；生产 HTTPS Secure Cookie、登录限流、账号管理、多租户和外部身份尚未完成 | 可以防请求体伪造和服务端越权；仍只适合单机受控试用，不能视为生产身份系统 |
| 数据库备份与生产存储 | 本机使用 Docker PostgreSQL 16、独立卷、Alembic 版本化 DDL 和读写/只读连接池；已有一次性迁移和人工 `pg_dump` 示例 | 尚无自动备份恢复与恢复演练、生产 TLS 和连接池容量压测；生产使用前仍需完成这些硬化项 |
| SLA 口径与提醒 | 逾期按服务端当前 UTC 时间与截止时间瞬时比较；仅待审核/已退回计算，已批准结束 SLA | 当前没有工作日历、节假日、暂停时钟、自动升级、站内/邮件提醒或后台定时扫描；页面读取时才返回最新逾期状态 |
| 计划调整权限 | 具备 `listing:edit` 的管理员/审核员可调整待审核或已退回任务的优先级与截止时间，不要求是当前负责人 | 当前适合受信任审核团队协作；若后续要求“只有负责人或主管可调”，需在角色基础上增加对象级权限规则 |

