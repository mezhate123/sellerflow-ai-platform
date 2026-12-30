# 项目进度

最后更新：2026-12-30

## 当前阶段

- 阶段：仓库治理基线初始化。
- `main`：仅包含治理、协作、安全、ADR、PR 模板和 CI 规则，不含应用代码。
- `develop`：由治理基线创建，作为默认集成分支。
- 应用代码状态：尚未合入；首个候选为功能分支 `feat/listing-review-workbench` 的审核工作台原型 PR。

## 已规划门禁

| 检查 | 状态 | 说明 |
| --- | --- | --- |
| Python quality gates | 待首次代码 PR 验证 | 锁定依赖、Ruff、Pyright、pytest |
| Frontend quality gates | 待首次代码 PR 验证 | npm ci、TypeScript、Vitest、Vite 构建 |
| Container build smoke check | 待首次代码 PR 验证 | Docker 运行时镜像构建 |

## 下一步

1. 启用 `main` 与 `develop` 分支保护和仓库合并策略。
2. 从 `develop` 推送 `feat/listing-review-workbench`，创建中文 PR。
3. 等待 GitHub 托管 CI，修复失败项，完成首版代码评审与 Squash 合并。
4. 首版稳定后通过发布 PR 将版本合入 `main` 并打标签。
