"""库存同步运行的只读 CSV 导出格式与安全边界."""

import csv
import io
from collections.abc import Sequence
from datetime import UTC, datetime

from sellerflow.inventory_sync.errors import InventorySyncExportTooLargeError
from sellerflow.inventory_sync.models import InventorySyncRunSummary
from sellerflow.inventory_sync.store import InventorySyncStore

MAX_INVENTORY_SYNC_EXPORT_ROWS = 10_000

_HEADERS = [
    "运行编号",
    "重试原运行编号",
    "来源",
    "操作人",
    "状态",
    "总条目数",
    "已应用数",
    "无需动作数",
    "跳过数",
    "失败数",
    "结果说明",
    "创建时间(UTC)",
    "开始时间(UTC)",
    "完成时间(UTC)",
    "更新时间(UTC)",
]


def export_inventory_sync_runs(
    store: InventorySyncStore,
    *,
    generated_at: datetime | None = None,
) -> tuple[bytes, str]:
    """按稳定顺序导出运行摘要, 超过固定上限时整体拒绝而不静默截断."""
    result = store.list_runs(limit=MAX_INVENTORY_SYNC_EXPORT_ROWS + 1, offset=0)
    if result.total > MAX_INVENTORY_SYNC_EXPORT_ROWS or (
        len(result.items) > MAX_INVENTORY_SYNC_EXPORT_ROWS
    ):
        raise InventorySyncExportTooLargeError(
            f"库存同步运行超过 {MAX_INVENTORY_SYNC_EXPORT_ROWS} 条导出上限, 无法生成 CSV"
        )
    content = build_inventory_sync_runs_csv(result.items)
    timestamp = (generated_at or datetime.now(UTC)).astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
    filename = f"sellerflow-inventory-sync-runs-{timestamp}.csv"
    return content, filename


def build_inventory_sync_runs_csv(runs: Sequence[InventorySyncRunSummary]) -> bytes:
    """生成带 UTF-8 BOM 和中文表头的 CSV, 所有外部可控单元格均防公式注入."""
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(_HEADERS)
    for run in runs:
        writer.writerow(
            [
                safe_cell(run.id),
                safe_cell(run.retry_of_run_id),
                safe_cell(run.source),
                safe_cell(run.actor),
                safe_cell(run.status.value),
                safe_cell(run.total_items),
                safe_cell(run.applied_count),
                safe_cell(run.unchanged_count),
                safe_cell(run.skipped_count),
                safe_cell(run.failed_count),
                safe_cell(run.result_message),
                safe_cell(_utc_iso(run.created_at)),
                safe_cell(_utc_iso(run.started_at)),
                safe_cell(_utc_iso(run.completed_at)),
                safe_cell(_utc_iso(run.updated_at)),
            ]
        )
    # BOM 让 Excel 正确识别中文表头; 固定 UTF-8 字节避免平台默认编码改变导出内容.
    return ("\ufeff" + output.getvalue()).encode("utf-8")


def safe_cell(value: object | None) -> str:
    """给表格公式危险前缀加单引号, 空值导出为空单元格."""
    if value is None:
        return ""
    text = str(value)
    if text.startswith(("=", "+", "-", "@", "\t", "\r")):
        return f"'{text}"
    return text


def _utc_iso(value: datetime | None) -> str | None:
    """把可空时间统一为 UTC ISO 8601, 无时区的历史值按 UTC 解释."""
    if value is None:
        return None
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=UTC).isoformat()
    return value.astimezone(UTC).isoformat()
