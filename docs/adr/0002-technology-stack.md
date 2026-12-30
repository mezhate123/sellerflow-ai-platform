# ADR 0002：SellerFlow AI 技术栈

- 状态：已接受
- 记录日期：2026-12-30

## 背景

项目需要从可验证的本地 MVP 开始，逐步发展为具有可靠外部执行能力的电商运营服务。当前第一版要解决的问题是：安全接入模型生成结构化上架草稿、由本地规则核对依据、保存人工审核历史和提供内部审核界面，同时为后续平台适配器、工作流和审计留出清晰边界。

## 决策

### 后端与数据模型

- Python 3.12 至 3.13，使用 `uv` 和 `uv.lock` 固定依赖。
- FastAPI 提供 HTTP API、输入校验、OpenAPI 文档和依赖注入入口；Uvicorn 作为开发运行服务器。
- Pydantic 2 和 pydantic-settings 负责请求/响应模型、严格 JSON 校验和环境配置。
- 领域模型和外部 HTTP 模型分开定义；模型生成结构必须先通过 Pydantic 校验，再由业务规则核对原文依据。

### 模型接入

- 当前使用 DeepSeek 的 OpenAI 兼容 `/chat/completions` 接口，默认模型为 `deepseek-flash`，使用 JSON Output 模式并关闭思考模式以降低首版起草任务延迟和费用。
- 直接使用 `httpx.AsyncClient` 封装调用，没有引入额外 LLM SDK；请求格式、错误映射、超时和测试时的 `MockTransport` 由项目自身控制。
- 模型配置只从环境变量或本地 `.env` 读取，密钥保留在后端；提示词、模型调用和校验逻辑位于 `src/sellerflow/listing/`。

### 持久化

- 本地第一版使用 Python 标准库 `sqlite3`，在 `ReviewTaskStore` 中隔离存储实现。任务是主记录，草稿是不可变版本，操作是不可变事件。
- SQLite 适合当前单机试运行、测试和演示，便于无额外服务启动。
- 正式多人或生产使用前需要按 M1-10 升级数据库、备份、迁移和权限；当前不把 SQLite 当作生产最终方案。

### 前端

- React 19、TypeScript 严格模式和 Vite 8 构建内部单页审核工作台。
- 使用原生 CSS 建立三栏审核布局，不引入大型 UI 组件库，减少首版依赖和定制负担。
- 开发环境由 Vite 代理 `/api` 到 FastAPI，浏览器不直接接触模型密钥；API 类型在 `frontend/src/types.ts` 中显式声明。
- Vitest、jsdom 和 Testing Library 用于前端自动化测试。详细前端取舍见 ADR 0003。

### 质量工具

- 后端使用 Ruff 做代码检查和格式检查，Pyright strict 做静态类型检查，pytest 与 pytest-asyncio 做测试。
- 前端使用 TypeScript 严格类型检查、Vitest 和 Vite 生产构建。
- 所有新增或修改代码必须带中文文档字符串或关键中文注释。

### 可观测性依赖

- `pyproject.toml` 已声明 Structlog 与 OpenTelemetry 相关依赖，为后续结构化日志和链路追踪预留。
- 当前尚未在业务代码中完成接入，运行主要依赖 Uvicorn 日志；生产化前必须补齐日志、追踪、告警和敏感信息脱敏。

## 结果

- 后端、前端、数据库和模型调用可以在本机分别运行、测试和替换，适合小步迭代。
- SQLite、手工操作人、无登录权限和本地 Vite 开发服务器是明确的试用限制，不是生产完成状态。
- DeepSeek 通过可替换的 `ListingGenerator` 协议接入，后续可增加其他模型或企业内部服务而不改变审核任务模型。
- 后续平台写入不能直接绕过现有核验与审核记录，需要在独立工具网关中实现幂等、审计、重试和恢复。
