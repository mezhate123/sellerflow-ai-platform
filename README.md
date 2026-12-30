# SellerFlow AI Platform

SellerFlow AI 面向跨境电商运营团队，目标是逐步建设有证据支撑、可人工审核、可审计的 AI 运营执行平台。当前阶段聚焦商品上架资料整理、英文草稿生成、确定性检查和人工审核工作台。

## 仓库状态

当前 `main` 和 `develop` 只包含仓库治理、协作文档和 CI 规则，不包含应用代码。应用代码将从 `develop` 开始，通过短生命周期功能分支和 Pull Request 交付；`main` 只接收经过验证的发布 PR。

## 分支规则

- `main`：稳定发布分支，受保护，只接受发布 PR 或紧急修复 PR，禁止直接提交。
- `develop`：日常集成分支，默认开发分支，受保护，只接受功能、修复和文档 PR。
- 功能分支：从最新 `develop` 创建，使用 `feat/<主题>`、`fix/<主题>`、`docs/<主题>` 等小写英文前缀，完成后通过 PR 合入 `develop` 并删除。
- 发布流程：稳定版本由 `develop` 经发布 PR 合入 `main`，并通过必需 CI 检查。

## 质量门禁

每个 PR 必须通过：

- `Python quality gates`：锁定依赖安装、Ruff 格式与检查、Pyright、pytest；
- `Frontend quality gates`：锁定前端依赖安装、TypeScript、Vitest 和 Vite 生产构建；
- `Container build smoke check`：Docker 运行时镜像构建检查。

当前仓库只有治理文档时，相关代码任务不运行；引入应用代码后，所有新增和修改必须满足对应质量门禁。

## 文档入口

- [贡献与 PR 流程](CONTRIBUTING.md)
- [仓库分支与发布治理](docs/governance.md)
- [治理决策 ADR](docs/adr/0001-branch-and-pr-governance.md)
- [协作编码约定](AGENTS.md)
- [安全策略](SECURITY.md)
- [当前进度](docs/status.md)
