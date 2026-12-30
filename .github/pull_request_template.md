## 解决的问题

<!-- 这个 PR 解决什么具体问题？关联 Issue，例如：Closes #12。 -->

## 主要改动

<!-- 用中文说明关键改动与设计取舍；不要只列文件名。 -->

## 验证

- [ ] `uv run ruff format --check .`
- [ ] `uv run ruff check .`
- [ ] `uv run pyright`
- [ ] `uv run pytest`
- [ ] `npm run typecheck`、`npm test`、`npm run build`（存在前端时）
- [ ] `docker build --tag sellerflow-ai:ci .`（存在 Dockerfile 时）
- [ ] 新增或修改的行为有测试覆盖失败路径

实际验证结果与未运行的检查：

<!-- 写出命令结果；没有运行 Docker、数据库、真实模型或平台调用时如实说明。 -->

## 风险、限制与回滚

<!-- 是否涉及数据迁移、外部写入、未知结果、重试、敏感数据或兼容性？如何回滚？ -->

## 提交前自查

- [ ] 标题使用中文 Conventional Commits，例如 `fix(api): 修复重复审核未返回冲突`
- [ ] 一个 PR 只解决一个主要问题，已说明设计取舍和未验证部分
- [ ] 没有提交 `.env`、Token、SQLite 数据、截图、`node_modules` 或构建产物
- [ ] 行为变化已同步更新文档、ADR、运行手册和进度记录
