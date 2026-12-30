# 项目进度与当前计划

最后更新：2026-12-30

本文是项目实际进度的唯一台账。长期方向和阶段路线见 `docs/milestones.md`。状态只使用：待办、进行中、已完成、受阻、暂缓。

## 当前快照

- 当前阶段：M0 工程基线已完成；M1 AI 上架助手进行中。新仓库 `main` 和默认分支 `develop` 仅含治理文档，应用代码位于 `feat/listing-review-workbench`，PR #1 已通过全部托管检查，等待 Squash 合入 `develop`。
- 项目现状：已有可运行 FastAPI 服务、DeepSeek 草稿生成、原文依据核对、基础检查规则、SQLite 审核任务与版本/事件持久化、完整人工审核接口和 React + TypeScript 审核工作台。后端 30 个测试、前端 13 个测试全部通过，真实模型和 SQLite 已完成生成、修改、通过、重复审核拦截、重启读取及前端代理联调；尚未由真实运营用真实商品长期试用，也尚未实现正式登录、角色权限和生产级部署。
- 当前重点：在真实运营审核工作台中试用真实商品资料，评估 AI 草稿准确性、人工修改量和审核效率；继续完善 Amazon US 完整性与风险检查规则。
- 下一项任务：确认最新状态提交的 CI 仍通过后，将 PR #1 以 Squash 合入 `develop` 并删除远程任务分支；首版稳定后再创建发布 PR 合入 `main`。
- 当前阻塞：新仓库是 GitHub Free 私有仓库，服务端分支保护与 rulesets 返回 403，需要升级套餐或改为公开仓库才能启用强制保护；当前通过 `main` 仅治理、`develop` PR 流程和 CI 自律执行。M1 真实运营试用和量化指标仍待完成。

## 里程碑总览

| 阶段 | 目标 | 状态 |
| --- | --- | --- |
| M0 工程基线 | 服务可运行，质量检查和测试可执行，文档与实际一致 | 已完成 |
| M1 AI 上架助手 | 从商品资料生成经过检查、可由运营审核的商品页面草稿 | 进行中 |
| M2 受控的真实上架 | 对接真实平台和上游资料，经批准后提交并可靠跟踪结果 | 待办 |
| M3 规则驱动的自动上下架 | 库存、补货、季节和风险规则触发受控上下架 | 待办 |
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
| M1-01 | 确定试点平台、目标客户、输入资料和成功指标 | 进行中 | 按建议暂定 Amazon US；输入格式确定为含 SKU、商品名称、原始资料文本的 JSON；已建立保温杯样例。目标客户、真实商品资料和成功指标目标值尚未确认 |
| M1-02 | 读取商品资料并整理商品事实 | 已完成 | 支持从结构化商品文本提取事实、值和原文依据；服务逐条核对依据是否存在于原始资料。真实保温杯样例提取 8 条事实，全部通过核对 |
| M1-03 | 生成商品页面内容草稿 | 已完成 | 真实样例生成英文标题、5 条卖点、描述、9 个搜索词和 7 个属性建议；所有标题、卖点和描述引用的事实字段均通过服务端校验 |
| M1-04 | 完整性与合规检查 | 进行中 | 已实现 5 个通用核心字段缺失检查和 5 类风险文案规则；尚未覆盖 Amazon 类目特定资质、认证和变体完整性要求 |
| M1-05 | 后端输出待审核草稿与检查报告 | 已完成 | 真实模型经 `POST /api/v1/listing-drafts` 返回 HTTP 200，响应含 `facts`、`draft`、`review` 和 `needs_review`；正确报告缺少 `package_contents`，风险文案为 0 条，并标记 `requires_human_review: true`。本项只完成后端输出，不代表运营审核闭环已完成 |
| M1-06 | 用样本集评估效果 | 待办 | 记录单个商品耗时、人工大幅修改比例、有效问题数量等指标，形成是否进入 M2 的判断 |
| M1-07 | 后端审核任务保存与审核接口 | 已完成 | `src/sellerflow/listing/task_store.py` 使用 SQLite 保存任务、版本和事件；`POST/GET/PATCH` 与 `/review` 共 5 个接口已实现并完成真实模型联调。AI 原稿为 v1，人工修改追加版本；通过记录 `approved_version`，退回必须填写原因；重复审核或修改已关闭任务返回 409；服务重启后仍可读取任务和完整历史 |
| M1-08 | 内部审核前端页面 | 已完成 | `frontend/` 使用 React + TypeScript + Vite 实现待审核队列、新建任务、三栏原文/事实/草稿对照、缺失和风险报告、保存/通过/退回、AI 原稿查看和操作历史；`npm run typecheck`、13 个 Vitest 测试、生产构建通过，Vite 代理和 Chrome 无头浏览器真实渲染验证通过；真实运营试用尚未进行 |
| M1-09 | 审核版本、意见与操作留痕 | 已完成 | 本地试用基线完成：每次操作记录 created、draft_edited、approved 或 returned 事件及操作人、时间、版本、改动字段和意见；人工修改不覆盖 AI 原稿。当前操作人由页面手工填写并保存在浏览器本地，仅适用于本地试运行；正式登录和角色权限列为 M1-10 |
| M1-10 | 正式登录、角色权限与生产存储硬化 | 待办 | 正式多人使用前实现登录、操作人身份不可伪造、角色和审批权限、数据库备份与迁移；本地试运行使用 SQLite 和手工操作人，不满足生产安全要求 |

## 最近验证记录

验证时间：2026-12-30，范围为当前后端、前端、真实模型联调和 SQLite 持久化。

| 检查 | 结果 | 说明 |
| --- | --- | --- |
| `uv run --frozen ruff check .` | 通过 | 退出码 0，所有检查通过 |
| `uv sync --locked --all-groups` | 通过 | 按远程 CI 等价命令同步锁定依赖成功 |
| `uv run --no-sync ruff format --check .` | 通过 | 退出码 0，32 个文件格式符合要求 |
| `uv run --frozen pyright` | 通过 | 退出码 0，0 errors、0 warnings、0 informations |
| `uv run --no-sync ruff check .` | 通过 | 所有检查通过 |
| `uv run --no-sync pyright` | 通过 | 0 errors、0 warnings、0 informations |
| `uv run --no-sync pytest` | 通过 | 退出码 0，收集 30 个测试，30 passed；新增任务保存、状态筛选、人工版本、原稿保留、风险重算、通过、退回原因、重复审核、错误映射、分页和重启读取测试 |
| `npm ci`（`frontend/`） | 通过 | 按 `package-lock.json` 安装 97 个前端依赖包成功 |
| `npm run typecheck`（`frontend/`） | 通过 | TypeScript 严格类型检查退出码 0 |
| `npm test`（`frontend/`） | 通过 | 4 个测试文件、13 个测试全部通过；覆盖中文标签、搜索词解析、API 请求与错误、审核工作区渲染与编辑、根组件队列/详情加载和错误状态 |
| `npm run build`（`frontend/`） | 通过 | Vite 生产构建成功，输出 JS 和 CSS；验证后保留构建产物在已被 Git 忽略的 `frontend/dist/` |
| `docker build --tag sellerflow-ai:ci .` | 未完成（环境网络） | Docker 29.6.1 可用，但解析 `docker/dockerfile:1.7` 时访问 `auth.docker.io` 超时，镜像尚未真正构建；需由 GitHub 托管 Runner 验证 |
| GitHub Actions run `52685609985` | 通过 | PR #1 上 Python quality gates、Frontend quality gates、Container build smoke check 全部 pass；容器运行时镜像已由托管 Runner 构建成功 |
| 真实模型 + SQLite 完整审核链路 | 通过 | 通过真实 DeepSeek 创建任务 `b96bd1c3-a616-4f33-ab6f-764116822dc8`，返回 `needs_review` v1；PATCH 修改标题生成人工 v2，原 AI 标题保持不变；通过后状态 `approved`、`approved_version=2`，审核人和意见写入历史；重复审核返回 409；停止并重启服务后仍能读取 approved v2 和 3 条事件 |
| Vite 代理与真实页面渲染 | 通过 | Vite 5173 代理的 GET 和 POST 均可访问本地 FastAPI；通过前端代理创建待审核任务 `0e4e7c61-4c8c-47ab-9ac3-ed9568341f78`；无头 Chrome 用真实任务渲染页面并截图到已忽略的 `artifacts/review-workbench-full.png`，确认三栏对照、检查报告、审核按钮和操作历史正常显示 |
| 用户手工试用新样例 | 通过（用户反馈） | 用户使用新 SKU `VAC-BOTTLE-A102` 和替换后的保温杯供应商资料在工作台完成一次手工测试并反馈通过；本次未提供单任务耗时、人工修改比例、误报或漏报明细，因此不替代 M1-01、M1-06 的量化试用，也不代表真实运营已长期使用 |

## 完成记录

| 日期 | 完成内容 | 产物与证据 |
| --- | --- | --- |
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

## 下一步

1. 等待本次状态提交的 CI 通过，将 PR #1 使用 Squash 合入 `develop` 并删除远程任务分支；`main` 继续保持治理和发布基线。
2. 首版稳定后创建 release PR，将 `develop` 的已验证版本合入 `main` 并打语义化标签。
3. 如需服务端强制分支保护，将新仓库升级为支持规则集的套餐或与用户确认后改为公开仓库，再绑定 `main` 与 `develop` 保护规则。
4. 找一位真实运营使用审核工作台审核真实商品资料，记录耗时、修改比例、误报和漏报，推进 M1-01、M1-04、M1-06；正式多人使用前实施 M1-10。

## 待决策与风险

| 事项 | 当前情况 | 影响 |
| --- | --- | --- |
| 首个试点平台 | 按建议暂定 Amazon US | 当前字段要求和检查规则按 Amazon US 编写；最终试点仍需确认 |
| 目标客户与试点资料 | 仅有自建保温杯样例 | 真实商品资料决定输入适配、样本集和真实价值验证 |
| 成功指标目标值 | 未确定 | 决定 M1 是否有足够证据进入 M2 |
| 真实店铺与平台接口授权 | 尚未提供 | M1 不依赖真实写入；M2 之前必须明确授权范围和操作边界 |
| 代码托管平台 | 新私有仓库 `mezhate123/sellerflow-ai-platform` 已创建，默认分支 `develop`，`main` 和 `develop` 目前只有治理文档 | 新仓库 GitHub Free 不支持私有仓库服务端保护；当前靠流程自律，升级套餐或改为公开后才能强制保护 |
| 前端技术栈与部署方式 | 已按 ADR 0003 使用 React + TypeScript + Vite；仅完成本地开发服务器验证 | 正式部署还需要确定静态资源托管、HTTPS、访问控制和前后端发布方式 |
| 审核身份与权限方式 | 本地试用由操作人手工填写姓名并记入历史，没有密码或登录校验 | 手工姓名可被冒用, 只适合本地单人或受信任试用; 正式多人使用前必须实施 M1-10 |
| 数据库备份与生产存储 | 本地 SQLite 文件适用于单机试运行 | 多人并发、备份恢复、迁移和审计留存尚未验证; 生产使用前需升级并制定迁移方案 |

