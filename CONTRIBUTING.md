# 参与 SellerFlow AI Platform 开发

本项目采用企业协作规范：受保护集成分支、短生命周期任务分支、中文 Conventional Commits、中文 Pull Request、强制 CI 和可追溯回滚。

## 1. 分支模型

| 分支 | 用途 | 保护规则 |
| --- | --- | --- |
| `main` | 稳定发布与治理基线 | 禁止直接推送、强推和删除；仅发布 PR 或紧急修复 PR 可合入 |
| `develop` | 默认开发与集成分支 | 禁止直接推送、强推和删除；只接受任务分支 PR |
| `feat/<主题>` | 新功能或纵向能力切片 | 从最新 `develop` 创建，PR 合入后删除 |
| `fix/<主题>` | 缺陷修复 | 从最新 `develop` 创建；紧急线上问题可从 `main` 创建并同步回 `develop` |
| `docs/<主题>` | 文档、ADR、治理规则 | 保持小而明确 |
| `test/<主题>`、`refactor/<主题>`、`chore/<主题>`、`ci/<主题>` | 测试、重构、维护和流水线 | 一个分支只解决一个问题 |

分支名使用小写英文字母、数字和连字符；提交说明、PR 标题与正文、评审记录使用中文。

## 2. 日常工作流

```powershell
git switch develop
git pull --ff-only
git switch -c feat/listing-review-workbench

# 小步开发并运行对应质量检查
git add <files>
git commit
git push -u origin feat/listing-review-workbench

gh pr create --base develop --fill
```

合并后删除远程和本地任务分支，再从最新 `develop` 开始下一项任务。若 `develop` 已前进，先同步再请求评审：

```powershell
git fetch origin
git rebase origin/develop
```

只对个人任务分支在确有必要时使用 `git push --force-with-lease`，禁止强推受保护分支。

## 3. 提交与 PR 规范

提交标题：

```text
<type>(<scope>): <中文摘要>
```

- `type` 使用 `feat`、`fix`、`docs`、`test`、`refactor`、`perf`、`build`、`ci`、`chore`、`revert`；
- `scope` 可选，例如 `listing`、`frontend`、`api`、`governance`；
- 冒号后的摘要使用中文，直接说明做了什么，建议不超过 50 个汉字且不以句号结尾；
- 正文用中文说明为什么改、改了什么、如何验证、未验证部分与风险；
- PR 采用 Squash 合并，PR 标题会成为最终提交标题；
- PR 正文按 `.github/pull_request_template.md` 填写，未运行的检查必须明确写“未运行”及原因。

## 4. 评审与合并

- 作者不能批准自己的 PR；单人维护阶段必需批准数暂为 0，但必须通过 PR、必需 CI 和对话解决检查。
- 新增稳定维护者后，将必需批准数提高到至少 1 并启用 CODEOWNERS 复核。
- 只允许 Squash 合并；合并后自动删除任务分支。
- 任何紧急修复同样走小分支和 PR，不得绕过分支保护或伪造检查结果。

## 5. 质量要求

后端存在代码时至少运行：

```powershell
uv sync --locked --all-groups
uv run --no-sync ruff format --check .
uv run --no-sync ruff check .
uv run --no-sync pyright
uv run --no-sync pytest
```

前端存在代码时至少运行：

```powershell
cd frontend
npm ci
npm run typecheck
npm test
npm run build
```

容器存在 Dockerfile 时执行：

```powershell
docker build --tag sellerflow-ai:ci .
```

新增或修改行为必须包含成功路径和失败路径测试；外部模型、数据库或平台调用在普通测试中使用可控替身，不依赖真实凭据。

## 6. 安全与文档

- 禁止提交 `.env`、Token、Cookie、密钥、SQLite 本地数据、截图和 `node_modules` 等运行产物。
- 真实凭据只能保存在本地 `.env` 或部署环境密钥管理系统，仓库只提交 `.env.example` 的安全占位。
- 行为变化同步更新架构、ADR、运行手册、README 与进度记录。
- 所有新增和修改源码必须带中文文档字符串或关键中文注释，方便非技术成员理解。
- 当前系统只允许本地审核或受控测试；连接真实平台写入必须另行设计授权、审计、幂等、重试、对账和回滚。
