"""把审核质量趋势聚合安全地编码为带 UTF-8 BOM 的 CSV 附件."""

import csv
import io
from datetime import UTC

from sellerflow.listing.metrics import ReviewQualityTrendBucket, ReviewQualityTrendResponse

_HEADERS = [
    "生成时间(UTC)",
    "来源范围",
    "分桶粒度",
    "查询开始(UTC)",
    "查询结束(UTC)",
    "桶开始(UTC)",
    "桶结束(UTC)",
    "样本状态",
    "任务总数",
    "待审核任务数",
    "已通过任务数",
    "已退回任务数",
    "已关闭任务数",
    "平均审核周期(秒)",
    "人工编辑任务数",
    "人工编辑任务占比",
    "人工版本总数",
    "平均每任务人工保存次数",
    "人工编辑事件数",
    "平均每次编辑改动字段数",
    "有风险发现任务数",
    "有缺失字段任务数",
    "问题反馈总数",
    "有效问题数",
    "误报问题数",
    "误报率",
    "漏报线索数",
    "涉及漏报任务数",
    "规则反馈处置总数",
    "规则反馈处置接受数",
    "规则反馈处置拒绝数",
]


def build_review_quality_trend_csv(result: ReviewQualityTrendResponse) -> bytes:
    """生成 Excel 兼容的 UTF-8 BOM CSV, 空指标保留空单元格而不写成 None."""
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(_HEADERS)
    for item in result.items:
        writer.writerow(_csv_row(result, item))
    # BOM 让 Excel 正确识别中文表头; 固定 UTF-8 字节避免平台默认编码改变数值.
    return ("\ufeff" + output.getvalue()).encode("utf-8")


def _csv_row(
    result: ReviewQualityTrendResponse,
    item: ReviewQualityTrendBucket,
) -> list[str]:
    """把趋势元数据和单桶聚合映射到固定列, 每个单元格都经过公式注入防护."""
    return [
        safe_cell(result.generated_at.astimezone(UTC).isoformat()),
        safe_cell(result.scope),
        safe_cell(result.bucket),
        safe_cell(result.range_start.astimezone(UTC).isoformat()),
        safe_cell(result.range_end.astimezone(UTC).isoformat()),
        safe_cell(item.bucket_start.astimezone(UTC).isoformat()),
        safe_cell(item.bucket_end.astimezone(UTC).isoformat()),
        safe_cell(item.sample_status),
        safe_cell(item.total_tasks),
        safe_cell(item.pending_tasks),
        safe_cell(item.approved_tasks),
        safe_cell(item.returned_tasks),
        safe_cell(item.closed_tasks),
        safe_cell(item.average_cycle_seconds),
        safe_cell(item.human_edited_tasks),
        safe_cell(item.human_edited_task_rate),
        safe_cell(item.human_versions),
        safe_cell(item.average_human_saves_per_task),
        safe_cell(item.draft_edit_events),
        safe_cell(item.average_changed_fields_per_edit),
        safe_cell(item.tasks_with_risk_findings),
        safe_cell(item.tasks_with_missing_fields),
        safe_cell(item.issue_classifications),
        safe_cell(item.confirmed_issues),
        safe_cell(item.false_positive_issues),
        safe_cell(item.false_positive_rate),
        safe_cell(item.missed_issue_reports),
        safe_cell(item.tasks_with_missed_issues),
        safe_cell(item.rule_feedback_dispositions),
        safe_cell(item.accepted_rule_feedback),
        safe_cell(item.rejected_rule_feedback),
    ]


def safe_cell(value: object | None) -> str:
    """给表格公式危险前缀加单引号, 空值导出为空单元格."""
    if value is None:
        return ""
    text = str(value)
    if text.startswith(("=", "+", "-", "@", "\t", "\r")):
        return f"'{text}"
    return text
