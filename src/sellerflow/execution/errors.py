"""平台执行领域异常, 由接口层映射为明确 HTTP 状态."""


class ExecutionError(Exception):
    """平台执行失败的基类."""


class ExecutionNotFoundError(ExecutionError):
    """执行任务不存在, 对应 HTTP 404."""


class InvalidExecutionStateError(ExecutionError):
    """当前状态或草稿审核状态不允许执行该命令, 对应 HTTP 409."""


class IdempotencyConflictError(ExecutionError):
    """相同幂等键被用于不同执行任务或动作, 对应 HTTP 409."""


class PlatformDefinitiveError(ExecutionError):
    """平台明确拒绝或确定没有产生副作用."""


class PlatformUnknownOutcomeError(ExecutionError):
    """调用超时或连接中断, 无法确定平台是否已经产生副作用."""


class PlatformNotConfiguredError(ExecutionError):
    """目标平台未配置可用连接器, 对应 HTTP 503 且不创建执行任务."""
