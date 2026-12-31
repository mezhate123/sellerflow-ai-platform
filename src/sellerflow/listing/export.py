"""把已批准的内部定稿整理为可交接的 JSON 或 CSV 文件."""

import csv
import io
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from sellerflow.listing.errors import InvalidTaskStateError
from sellerflow.listing.models import ListingDataSource, TargetMarketplace
from sellerflow.listing.task_models import ListingTaskDetail, ListingTaskStatus

ListingExportFormat = Literal["json", "csv"]


class ExportedAttribute(BaseModel):
    """交接文件中的一项结构化商品属性, 不包含内部事实引用."""

    model_config = ConfigDict(extra="forbid")

    name: str
    value: str


class ExportedListing(BaseModel):
    """运营可直接复制或交给其他工具使用的最终页面内容."""

    model_config = ConfigDict(extra="forbid")

    title: str
    key_points: list[str]
    description: str
    search_terms: list[str]
    attributes: list[ExportedAttribute]


class ListingExportPayload(BaseModel):
    """JSON 交接格式的第一版稳定结构, 只包含定稿内容和必要审核元数据."""

    model_config = ConfigDict(extra="forbid")

    export_schema_version: Literal[1] = 1
    exported_at: datetime
    task_id: str
    sku: str
    product_name: str
    target_marketplace: TargetMarketplace
    data_source: ListingDataSource
    trial_cohort: str | None = None
    approved_version: int
    approved_by: str
    approved_at: datetime
    review_comment: str | None = None
    listing: ExportedListing


class BatchListingExportPayload(BaseModel):
    """JSON 批量交接格式, 保留每项完整的单任务白名单结构."""

    model_config = ConfigDict(extra="forbid")

    export_schema_version: Literal[1] = 1
    exported_at: datetime
    item_count: int
    items: list[ListingExportPayload]


class ListingBatchExportRequest(BaseModel):
    """一次导出最多 100 个定稿件; 重复任务编号在进入业务前拒绝."""

    model_config = ConfigDict(extra="forbid")

    task_ids: list[str] = Field(min_length=1, max_length=100)
    export_format: ListingExportFormat = "csv"

    @field_validator("task_ids")
    @classmethod
    def validate_unique_ids(cls, value: list[str]) -> list[str]:
        """拒绝空编号和重复选择, 避免同一商品在批量文件中出现多行."""
        if any(not item.strip() for item in value):
            raise ValueError("任务编号不能为空")
        if len(set(value)) != len(value):
            raise ValueError("批量导出不能包含重复任务")
        return value


@dataclass(frozen=True)
class ListingExportFile:
    """可直接作为 HTTP 附件返回的导出结果."""

    content: bytes
    media_type: str
    filename: str


_CSV_HEADERS = [
    "导出格式版本",
    "任务ID",
    "SKU",
    "商品名称",
    "目标站点",
    "资料真实来源",
    "真实试用批次",
    "定稿版本",
    "审核人",
    "审核时间(UTC)",
    "审核意见",
    "标题",
    "卖点",
    "商品描述",
    "搜索关键词",
    "结构化属性",
]

_SAFE_FILENAME = re.compile(r"[^A-Za-z0-9._-]+")


def build_listing_export(
    task: ListingTaskDetail,
    export_format: ListingExportFormat,
    *,
    exported_at: datetime | None = None,
) -> ListingExportFile:
    """校验任务已定稿并生成文件; 未批准或定稿元数据不完整时拒绝导出."""
    timestamp = exported_at or datetime.now(UTC)
    payload = _to_payload(task, timestamp)
    filename = _filename(task.sku, payload.approved_version, export_format)
    if export_format == "json":
        return ListingExportFile(
            content=(payload.model_dump_json(indent=2) + "\n").encode("utf-8"),
            media_type="application/json; charset=utf-8",
            filename=filename,
        )
    return ListingExportFile(
        content=_build_csv([payload]),
        media_type="text/csv; charset=utf-8",
        filename=filename,
    )


def build_listing_batch_export(
    tasks: Sequence[ListingTaskDetail],
    export_format: ListingExportFormat,
    *,
    exported_at: datetime | None = None,
) -> ListingExportFile:
    """把一组已批准定稿生成一个批量附件; 任一任务不合格时整体拒绝."""
    if not tasks:
        raise InvalidTaskStateError("至少选择一个已批准定稿才能批量导出")
    timestamp = exported_at or datetime.now(UTC)
    payloads = [_to_payload(task, timestamp) for task in tasks]
    stamp = timestamp.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
    filename = f"sellerflow-listings-{stamp}.{export_format}"
    if export_format == "json":
        bundle = BatchListingExportPayload(
            exported_at=timestamp,
            item_count=len(payloads),
            items=payloads,
        )
        return ListingExportFile(
            content=(bundle.model_dump_json(indent=2) + "\n").encode("utf-8"),
            media_type="application/json; charset=utf-8",
            filename=filename,
        )
    return ListingExportFile(
        content=_build_csv(payloads),
        media_type="text/csv; charset=utf-8",
        filename=filename,
    )


def _to_payload(task: ListingTaskDetail, exported_at: datetime) -> ListingExportPayload:
    """校验单个任务并构造白名单载荷, 单任务和批量导出共享同一内容边界."""
    _validate_exportable(task)
    approved_version = task.approved_version
    approved_by = task.reviewer_name
    approved_at = task.reviewed_at
    if approved_version is None or approved_by is None or approved_at is None:
        raise InvalidTaskStateError("审核定稿元数据不完整, 无法导出")
    return ListingExportPayload(
        exported_at=exported_at,
        task_id=task.id,
        sku=task.sku,
        product_name=task.product_name,
        target_marketplace=task.target_marketplace,
        data_source=task.data_source,
        trial_cohort=task.trial_cohort,
        approved_version=approved_version,
        approved_by=approved_by,
        approved_at=approved_at,
        review_comment=task.review_comment,
        listing=ExportedListing(
            title=task.draft.title.text,
            key_points=[point.text for point in task.draft.key_points],
            description=task.draft.description.text,
            search_terms=list(task.draft.search_terms),
            attributes=[
                ExportedAttribute(name=item.name, value=item.value)
                for item in task.draft.attributes
            ],
        ),
    )


def _validate_exportable(task: ListingTaskDetail) -> None:
    """只允许已批准且当前版本等于定稿版本的任务导出, 防止交接未审核内容."""
    if task.status is not ListingTaskStatus.APPROVED:
        raise InvalidTaskStateError("只有已批准的内部定稿可以导出")
    if task.approved_version is None or task.current_version != task.approved_version:
        raise InvalidTaskStateError("定稿版本与当前版本不一致, 无法安全导出")


def _build_csv(payloads: Sequence[ListingExportPayload]) -> bytes:
    """生成 Excel 兼容的 UTF-8 BOM CSV, 每项一行并转义公式单元格."""
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(_CSV_HEADERS)
    for payload in payloads:
        writer.writerow(_csv_row(payload))
    return ("\ufeff" + output.getvalue()).encode("utf-8")


def _csv_row(payload: ListingExportPayload) -> list[str]:
    """把单个定稿载荷转换为与固定表头一一对应的安全文本单元格."""
    listing = payload.listing
    return [
        _safe_cell(payload.export_schema_version),
        _safe_cell(payload.task_id),
        _safe_cell(payload.sku),
        _safe_cell(payload.product_name),
        _safe_cell(payload.target_marketplace),
        _safe_cell(payload.data_source.value),
        _safe_cell(payload.trial_cohort),
        _safe_cell(payload.approved_version),
        _safe_cell(payload.approved_by),
        _safe_cell(payload.approved_at.astimezone(UTC).isoformat()),
        _safe_cell(payload.review_comment),
        _safe_cell(listing.title),
        _safe_cell("\n".join(listing.key_points)),
        _safe_cell(listing.description),
        _safe_cell("\n".join(listing.search_terms)),
        _safe_cell("\n".join(f"{item.name}: {item.value}" for item in listing.attributes)),
    ]


def _safe_cell(value: object | None) -> str:
    """给表格公式起始字符加单引号, 避免商品文案在 Excel 中被当作公式执行."""
    if value is None:
        return ""
    text = str(value)
    if text.startswith(("=", "+", "-", "@", "\t", "\r")):
        return f"'{text}"
    return text


def _filename(sku: str, approved_version: int, export_format: ListingExportFormat) -> str:
    """把不可信 SKU 收敛为 ASCII 安全文件名, 不把路径字符带进下载头."""
    safe_sku = _SAFE_FILENAME.sub("_", sku).strip("._") or "listing"
    return f"sellerflow-listing-{safe_sku[:80]}-v{approved_version}.{export_format}"
