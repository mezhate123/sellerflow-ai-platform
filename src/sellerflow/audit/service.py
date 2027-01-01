"""统一审计查询编排与受控导出服务."""

from sellerflow.audit.errors import AuditExportTooLargeError
from sellerflow.audit.export import build_audit_csv
from sellerflow.audit.models import AuditEventListResponse, AuditEventQuery
from sellerflow.audit.store import AuditStore
from sellerflow.auth.store import AuthStore
from sellerflow.database import database_identity
from sellerflow.execution.store import ExecutionStore
from sellerflow.inventory_sync.store import InventorySyncStore
from sellerflow.listing.review_sla_store import ReviewSlaStore
from sellerflow.listing.task_store import ReviewTaskStore
from sellerflow.rules.store import InventoryRuleStore

MAX_AUDIT_EXPORT_ROWS = 10_000


class AuditService:
    """确保各领域业务表已初始化后执行只读检索, 并限制单次导出规模."""

    def __init__(
        self,
        review_store: ReviewTaskStore,
        execution_store: ExecutionStore,
        rule_store: InventoryRuleStore | None = None,
        store: AuditStore | None = None,
        *,
        inventory_sync_store: InventorySyncStore | None = None,
    ) -> None:
        # 统一查询必须读取同一个 SQLite 文件; 路径不一致时拒绝静默漏掉某个领域的记录.
        if database_identity(review_store.database_target) != database_identity(
            execution_store.database_target
        ):
            raise ValueError("审核、执行与审计查询必须使用同一个数据库")
        self._review_store = review_store
        self._execution_store = execution_store
        self._rule_store = (
            rule_store
            if rule_store is not None
            else InventoryRuleStore(review_store.database_target)
        )
        self._inventory_sync_store = (
            inventory_sync_store
            if inventory_sync_store is not None
            else InventorySyncStore(review_store.database_target)
        )
        expected_identity = database_identity(review_store.database_target)
        if database_identity(self._inventory_sync_store.database_target) != expected_identity:
            raise ValueError("库存同步与审计查询必须使用同一个数据库")
        self._auth_store = AuthStore(review_store.database_target)
        self._sla_store = ReviewSlaStore(review_store.database_target)
        self._store = store if store is not None else AuditStore(review_store.database_target)

    def list_events(self, query: AuditEventQuery) -> AuditEventListResponse:
        """初始化空库表结构后返回筛选后的审计事件页."""
        self._review_store.ensure_schema()
        self._execution_store.ensure_schema()
        self._rule_store.ensure_schema()
        self._inventory_sync_store.ensure_schema()
        self._auth_store.ensure_schema()
        self._sla_store.ensure_schema()
        return self._store.list_events(query)

    def export_csv(self, query: AuditEventQuery) -> bytes:
        """导出筛选后的全部事件; 超过上限时要求缩小范围, 不生成静默截断的审计文件."""
        export_query = query.model_copy(update={"limit": MAX_AUDIT_EXPORT_ROWS, "offset": 0})
        result = self.list_events(export_query)
        if result.total > MAX_AUDIT_EXPORT_ROWS:
            raise AuditExportTooLargeError(
                f"当前筛选条件包含 {result.total} 条记录, 单次最多导出 "
                f"{MAX_AUDIT_EXPORT_ROWS} 条, 请缩小时间范围或增加筛选条件"
            )
        return build_audit_csv(result.items)
