"""统一审计查询与导出的业务异常."""


class AuditExportTooLargeError(Exception):
    """导出记录超过安全上限时抛出的业务异常."""
