"""统一审计事件的 CSV 导出格式与安全处理."""

import csv
import io

from sellerflow.audit.models import AuditDomain, AuditEvent

_DOMAIN_LABELS = {
    AuditDomain.REVIEW: "审核",
    AuditDomain.EXECUTION: "平台执行",
    AuditDomain.INVENTORY: "库存",
    AuditDomain.RULES: "规则配置",
    AuditDomain.AUTH: "认证与账号",
}

_RESOURCE_LABELS = {
    "listing_task": "审核任务",
    "platform_execution": "平台执行任务",
    "inventory_sync_run": "库存同步运行",
    "inventory_rule": "库存规则",
    "auth_account": "认证账号",
}

_HEADERS = [
    "事件时间(UTC)",
    "领域代码",
    "领域",
    "事件类型",
    "事件摘要",
    "操作人",
    "资源类型",
    "资源ID",
    "关联审核任务ID",
    "SKU",
    "商品或资源名称",
    "外部编号",
    "版本",
    "库存数量",
    "详情",
]


def build_audit_csv(events: list[AuditEvent]) -> bytes:
    """生成适合 Excel 打开的 UTF-8 BOM CSV; 不可信文本按公式注入风险转义."""
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(_HEADERS)
    for event in events:
        writer.writerow(
            [
                _safe_cell(event.occurred_at.isoformat()),
                _safe_cell(event.domain.value),
                _safe_cell(_DOMAIN_LABELS[event.domain]),
                _safe_cell(event.event_type),
                _safe_cell(event.summary),
                _safe_cell(event.actor),
                _safe_cell(_RESOURCE_LABELS[event.resource_type]),
                _safe_cell(event.resource_id),
                _safe_cell(event.listing_task_id),
                _safe_cell(event.sku),
                _safe_cell(event.resource_name),
                _safe_cell(event.external_id),
                _safe_cell(event.version),
                _safe_cell(event.quantity),
                _safe_cell(event.detail),
            ]
        )
    # BOM 让 Excel 正确识别中文; 使用 UTF-8 字节避免平台默认编码改变审计内容.
    return ("\ufeff" + output.getvalue()).encode("utf-8")


def _safe_cell(value: object | None) -> str:
    """阻止操作人或详情中的公式字符被表格软件执行, 空值导出为空单元格."""
    if value is None:
        return ""
    text = str(value)
    if text.startswith(("=", "+", "-", "@", "\t", "\r")):
        return f"'{text}"
    return text
