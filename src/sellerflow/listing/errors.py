"""生成上架草稿过程中使用的业务异常."""


class ListingGenerationError(Exception):
    """上架草稿生成失败的基类, 接口层据此统一转换 HTTP 错误."""


class AIProviderNotConfiguredError(ListingGenerationError):
    """未配置模型凭据时抛出, 对应 HTTP 503."""


class AIProviderRequestError(ListingGenerationError):
    """模型服务不可达、超时或拒绝请求时抛出, 对应 HTTP 502."""


class InvalidAIResponseError(ListingGenerationError):
    """模型输出格式错误或依据无法核对时抛出, 对应 HTTP 502."""


class ListingTaskError(Exception):
    """审核任务操作失败的基类."""


class ListingTaskNotFoundError(ListingTaskError):
    """审核任务不存在时抛出, 对应 HTTP 404."""


class InvalidTaskStateError(ListingTaskError):
    """任务当前状态不允许本次修改或审核时抛出, 对应 HTTP 409."""


class InvalidDraftEditError(ListingTaskError):
    """人工修改稿不符合约定或引用了不存在的事实时抛出, 对应 HTTP 422."""


class InvalidTaskPlanError(ListingTaskError):
    """优先级或截止时间不满足当前时间约束时抛出, 对应 HTTP 422."""


class ReviewQualityTrendExportTooLargeError(ListingTaskError):
    """趋势桶数量超过单次导出上限时抛出, 对应 HTTP 422."""
