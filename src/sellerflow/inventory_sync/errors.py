"""库存同步领域异常, 由服务层和接口层映射为明确结果."""


class InventorySyncError(Exception):
    """库存同步失败的领域基类."""


class InventorySyncNotFoundError(InventorySyncError):
    """库存同步运行不存在, 对应 HTTP 404."""


class InventorySyncIdempotencyConflictError(InventorySyncError):
    """相同幂等键被用于不同来源或操作人, 对应 HTTP 409."""


class InventorySyncNotRetryableError(InventorySyncError):
    """库存同步运行当前状态不允许重试, 对应 HTTP 409."""


class InventorySourceUnavailableError(InventorySyncError):
    """尚未装配真实库存源适配器, 对应 HTTP 503."""


class InventorySyncExportTooLargeError(InventorySyncError):
    """库存同步运行数量超过单次导出上限, 对应 HTTP 422."""
