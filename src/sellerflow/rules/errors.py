"""规则配置的业务异常."""


class RuleNotFoundError(Exception):
    """请求的规则键不存在时抛出."""


class RuleVersionConflictError(Exception):
    """调用方基于过期版本更新规则时抛出."""


class RuleIdempotencyConflictError(Exception):
    """同一幂等键被用于不同规则内容时抛出."""
