# ADR 0011：接入受控的 Shopify 开发测试店连接器

- 状态：已接受（开发测试店范围）
- 日期：2026-12-31

## 背景

平台执行底座此前只有内存 `sandbox`，可以验证幂等、先写意图后调用、未知结果对账和审计，但无法验证真实 GraphQL 字段映射、授权交换和第三方响应分类。直接面向生产店铺又会同时引入多租户授权、密钥轮换、限流、监控和销售渠道发布等尚未完成的能力，风险过高。

## 决策

1. 保留 `sellerflow.main:app` 的 sandbox-only 行为，不读取 `SHOPIFY_*` 配置；Shopify 连接器只能通过 `create_app(shopify_adapter=...)` 显式注入，或由 `create_shopify_dev_app()` 开发工厂从环境创建。
2. 连接器只面向一个合法授权的 Shopify 开发测试店，店铺值只接受裸子域或单层 `*.myshopify.com`；管理端接口固定使用 HTTPS 与 Admin API `2026-10`。
3. 外部适配器只接收 `ApprovedListingPayload` 白名单，包含 SKU、标题、卖点、描述、搜索词和结构化属性。商品原文、事实依据、反馈理由、审核意见和内部标识不进入外部请求、错误详情或审计。
4. 商品创建使用由执行编号派生的确定性 handle `sellerflow-{execution_id}`，SKU、搜索词和属性写入 JSON metafield；暂停和恢复映射为 `ProductUpdateInput.status` 的 `DRAFT`/`ACTIVE`。`ACTIVE` 不代表所有销售渠道已发布。
5. 直连管理员访问令牌与 Client Credentials 的 ID/Secret 互斥。Client Credentials 短期令牌只缓存在进程内；写请求收到 401 时清除缓存但不自动重放，后续人工动作再获取新令牌。
6. 400、401、403、429 和 GraphQL `userErrors` 按明确拒绝处理；超时、断线、5xx、无效 JSON、顶层 GraphQL 错误、未知状态、商品编号或 handle 不一致均按未知结果进入 `reconciling`，必须先读回对账。
7. 第三方错误正文、访问令牌、Client Secret、Cookie、Authorization、数据库 URL 和完整请求体不进入响应、CSV、审计或日志。跨平台复用同一提交幂等键返回 409；已持久化的 Shopify 执行在未装配连接器的进程中只读可查，新动作返回固定 503 且不新增本地意图。
8. 适配器在进程内解析 GraphQL 响应 `extensions.cost.throttleStatus`，按已观察到的最高查询成本和官方恢复速率在出站前保守预扣；429/503 响应的 `Retry-After` 转为最长 300 秒的本地冷却，并拒绝迟到的并发旧快照覆盖新状态。冷却或预算不足时返回固定明确拒绝，不自动重试任何 GraphQL 请求，写操作仍等待人工确认后的下一次动作。

## 后果

- 可以在不连接生产店铺的前提下，用真实协议形态的 GraphQL 请求验证白名单、状态映射、失败分类和对账纪律。
- 真实授权 Shopify 测试店尚未联调，当前证据只来自使用 `httpx.MockTransport` 的自动化测试；该连接器不能作为生产能力或上线证据。
- 已具备单适配器实例的保守配额预扣和 `Retry-After` 冷却，但不做自动退避重试，也不在多实例间共享预算或承诺精确还原 Shopify 全局额度；集中监控、告警和 API 版本升级审查仍待补齐。
- 尚未覆盖销售渠道发布、商品集合/分类、图片媒体、批量任务和生产级超时/重试策略；创建成功也不保证可在所有渠道购买。
- 生产化仍需补齐多租户授权、密钥轮换与托管、集中日志和告警、限流监控、审批边界、幂等约束的生产数据库验证以及真实测试店联调。
