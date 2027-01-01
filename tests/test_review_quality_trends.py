"""审核质量趋势查询与 CSV 导出测试: 覆盖聚合口径、来源过滤、边界、安全与权限."""

import csv
import io
import json
import re
import sqlite3
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

import sellerflow.listing.task_store as task_store_module
from sellerflow.auth.models import ROLE_PERMISSIONS, Permission, Role
from sellerflow.auth.store import AuthStore
from sellerflow.listing.errors import ReviewQualityTrendExportTooLargeError
from sellerflow.listing.metrics import (
    MAX_REVIEW_TREND_EXPORT_BUCKETS,
    calculate_review_quality_trend_export,
    calculate_review_quality_trends,
)
from sellerflow.listing.metrics_export import build_review_quality_trend_csv, safe_cell
from sellerflow.listing.models import (
    DraftAttribute,
    GeneratedListingContent,
    GroundedText,
    ListingDraft,
    ListingFact,
    ProductSource,
)
from sellerflow.listing.task_store import ReviewTaskStore
from sellerflow.main import create_app

# 测试资料故意使用固定品牌和材质, 让模拟模型输出可以通过原文依据核对.
SOURCE_PAYLOAD: dict[str, Any] = {
    "sku": "TREND-BTL-001",
    "product_name": "Trend Bottle",
    "target_marketplace": "amazon_us",
    "source_text": "品牌: ExampleBrand\n材质: 304 stainless steel",
}

USER_PASSWORD = "correct-horse-battery-staple"
TREND_PATHS = (
    "/api/v1/review-metrics/trends",
    "/api/v1/review-metrics/trends/export",
)
CSV_HEADERS = [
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


class FakeGenerator:
    """返回可通过原文依据核对的固定草稿, 让趋势测试不访问真实模型."""

    @property
    def model_name(self) -> str:
        """返回固定模型名称."""
        return "trend-fake-model"

    async def generate(self, source: ProductSource) -> GeneratedListingContent:
        """忽略输入并返回包含品牌和材质依据的简单草稿."""
        del source
        return GeneratedListingContent(
            facts=[
                ListingFact(field="brand", value="ExampleBrand", evidence="品牌: ExampleBrand"),
                ListingFact(
                    field="material",
                    value="304 stainless steel",
                    evidence="材质: 304 stainless steel",
                ),
            ],
            draft=ListingDraft(
                title=GroundedText(
                    text="ExampleBrand Stainless Steel Bottle", source_fields=["brand"]
                ),
                key_points=[
                    GroundedText(text="Made with 304 stainless steel.", source_fields=["material"])
                ],
                description=GroundedText(
                    text="A stainless steel bottle.", source_fields=["material"]
                ),
                search_terms=["stainless steel bottle"],
                attributes=[
                    DraftAttribute(
                        name="material",
                        value="304 stainless steel",
                        source_fields=["material"],
                    )
                ],
            ),
        )


@pytest.fixture
def task_store(tmp_path: Path) -> ReviewTaskStore:
    """为每个测试创建独立 SQLite 文件, 避免趋势数据相互污染."""
    return ReviewTaskStore(tmp_path / "review-quality-trends.db")


@pytest.fixture
async def client(task_store: ReviewTaskStore) -> AsyncIterator[httpx.AsyncClient]:
    """提供关闭认证的内存应用客户端, 模型和数据库使用测试替身."""
    app = create_app(generator=FakeGenerator(), task_store=task_store, auth_enabled=False)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as http_client:
        yield http_client


def _trend_row(
    task_id: str,
    *,
    source: str = "real_trial",
    status: str = "needs_review",
    created_at: str = "2027-01-01T10:00:00+00:00",
    reviewed_at: str | None = None,
    human_versions: int = 0,
    risk_findings: list[dict[str, str]] | None = None,
    missing_fields: list[str] | None = None,
) -> dict[str, object]:
    """构造一条趋势聚合任务行, 默认只有最低限度的来源、状态和当前版本信息."""
    return {
        "id": task_id,
        "data_source": source,
        "status": status,
        "created_at": created_at,
        "reviewed_at": reviewed_at,
        "human_versions": human_versions,
        "review_json": json.dumps(
            {
                "risk_findings": risk_findings or [],
                "missing_fields": missing_fields or [],
            }
        ),
    }


def _edit_row(
    task_id: str,
    occurred_at: str,
    changed_fields: list[str] | None,
) -> dict[str, object]:
    """构造一条人工编辑事件行; changed_fields 为 None 时使用损坏的详情 JSON."""
    details = (
        json.dumps({"changed_fields": changed_fields}) if changed_fields is not None else "not-json"
    )
    return {"task_id": task_id, "occurred_at": occurred_at, "details_json": details}


async def _create_task(
    client: httpx.AsyncClient,
    *,
    data_source: str = "constructed_sample",
    trial_cohort: str | None = None,
    sku: str = "TREND-BTL-001",
    product_name: str = "Trend Bottle",
    source_text: str = "品牌: ExampleBrand\n材质: 304 stainless steel",
) -> dict[str, Any]:
    """通过审核任务接口创建任务, 按来源需要附带真实试用批次."""
    payload: dict[str, Any] = {
        **SOURCE_PAYLOAD,
        "sku": sku,
        "product_name": product_name,
        "source_text": source_text,
        "data_source": data_source,
    }
    if trial_cohort is not None:
        payload["trial_cohort"] = trial_cohort
    response = await client.post("/api/v1/listing-drafts", json=payload)
    assert response.status_code == 200
    result: dict[str, Any] = response.json()
    return result


async def _login(app: Any, username: str) -> httpx.AsyncClient:
    """登录指定本地账号并返回携带会话 Cookie 的客户端."""
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")
    response = await client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": USER_PASSWORD},
    )
    assert response.status_code == 200
    return client


def test_empty_trend_returns_explicit_no_sample_buckets() -> None:
    """空数据时逐桶返回无样本语义, 平均值和误报率保持空值而不是 0."""
    start = datetime(2027, 1, 1, tzinfo=UTC)
    end = datetime(2027, 1, 4, tzinfo=UTC)
    result = calculate_review_quality_trends(
        [],
        [],
        range_start=start,
        range_end=end,
        generated_at=datetime(2027, 1, 5, tzinfo=UTC),
    )

    assert result.scope == "real_trial"
    assert result.bucket == "day"
    assert result.total_buckets == 3
    assert result.limit == 30
    assert result.offset == 0
    assert result.has_samples is False
    assert result.sample_status == "no_samples"
    assert [item.bucket_start for item in result.items] == [
        datetime(2027, 1, 1, tzinfo=UTC),
        datetime(2027, 1, 2, tzinfo=UTC),
        datetime(2027, 1, 3, tzinfo=UTC),
    ]
    for item in result.items:
        assert item.has_samples is False
        assert item.sample_status == "no_samples"
        assert item.total_tasks == 0
        assert item.average_cycle_seconds is None
        assert item.average_changed_fields_per_edit is None
        assert item.false_positive_rate is None
        assert item.human_edited_task_rate == 0.0
        assert item.average_human_saves_per_task == 0.0

    paged = calculate_review_quality_trends(
        [],
        [],
        range_start=start,
        range_end=end,
        limit=1,
        offset=1,
    )
    assert paged.total_buckets == 3
    assert paged.has_samples is False
    assert [item.bucket_start for item in paged.items] == [datetime(2027, 1, 2, tzinfo=UTC)]


def test_day_buckets_aggregate_all_event_types_with_shared_metric_semantics() -> None:
    """日桶按任务创建时间和事件发生时间聚合, 周期、编辑率、误报率和漏报口径复用现有指标."""
    rows = [
        _trend_row(
            "task-a",
            status="approved",
            created_at="2027-01-01T10:00:00+00:00",
            reviewed_at="2027-01-01T11:00:00+00:00",
            human_versions=2,
            risk_findings=[{"term": "best"}],
            missing_fields=["package_contents"],
        ),
        _trend_row(
            "task-b",
            source="constructed_sample",
            status="returned",
            created_at="2027-01-01T12:00:00+00:00",
            reviewed_at="2027-01-01T12:30:00+00:00",
        ),
        _trend_row(
            "task-c",
            status="needs_review",
            created_at="2027-01-02T00:00:00+00:00",
        ),
        # 创建时间正好等于查询上界, 只能作为事件来源映射, 不能计入任务桶.
        _trend_row(
            "task-future",
            status="approved",
            created_at="2027-01-04T00:00:00+00:00",
            reviewed_at="2027-01-04T01:00:00+00:00",
        ),
        # 创建在查询区间之前, 但区间内的编辑、反馈和漏报仍应按来源归属到对应日期.
        _trend_row(
            "task-old",
            status="approved",
            created_at="2026-12-20T08:00:00+00:00",
            reviewed_at="2026-12-20T09:00:00+00:00",
        ),
    ]
    edits = [
        _edit_row("task-a", "2027-01-01T10:30:00+00:00", ["title", "key_points"]),
        _edit_row("task-a", "2027-01-01T10:45:00+00:00", None),
        _edit_row("task-old", "2027-01-01T09:00:00+00:00", ["description"]),
        _edit_row("task-b", "2027-01-02T00:00:00+00:00", ["description"]),
        _edit_row("task-future", "2027-01-03T12:00:00+00:00", ["title"]),
    ]
    feedback = [
        {
            "task_id": "task-a",
            "classification": "confirmed",
            "recorded_at": "2027-01-01T11:30:00+00:00",
        },
        {
            "task_id": "task-b",
            "classification": "false_positive",
            "recorded_at": "2027-01-02T00:30:00+00:00",
        },
        {
            "task_id": "task-future",
            "classification": "false_positive",
            "recorded_at": "2027-01-03T01:00:00+00:00",
        },
    ]
    missed = [
        {"task_id": "task-a", "reported_at": "2027-01-01T12:00:00+00:00"},
        {"task_id": "task-b", "reported_at": "2027-01-01T13:00:00+00:00"},
        {"task_id": "task-a", "reported_at": "2027-01-02T01:00:00+00:00"},
    ]
    dispositions = [
        {"task_id": "task-a", "decision": "accepted", "recorded_at": "2027-01-01T14:00:00+00:00"},
        {"task_id": "task-b", "decision": "rejected", "recorded_at": "2027-01-02T02:00:00+00:00"},
    ]

    result = calculate_review_quality_trends(
        rows,
        edits,
        feedback,
        missed,
        dispositions,
        range_start=datetime(2027, 1, 1, tzinfo=UTC),
        range_end=datetime(2027, 1, 4, tzinfo=UTC),
        scope="all",
        bucket="day",
        generated_at=datetime(2027, 1, 5, tzinfo=UTC),
    )

    assert result.total_buckets == 3
    assert result.has_samples is True
    assert result.sample_status == "has_samples"
    day_one, day_two, day_three = result.items

    assert day_one.bucket_start == datetime(2027, 1, 1, tzinfo=UTC)
    assert day_one.bucket_end == datetime(2027, 1, 2, tzinfo=UTC)
    assert day_one.total_tasks == 2
    assert day_one.approved_tasks == 1
    assert day_one.returned_tasks == 1
    assert day_one.closed_tasks == 2
    assert day_one.average_cycle_seconds == 2700.0
    assert day_one.human_edited_tasks == 1
    assert day_one.human_edited_task_rate == 0.5
    assert day_one.human_versions == 2
    assert day_one.average_human_saves_per_task == 1.0
    assert day_one.draft_edit_events == 2
    assert day_one.average_changed_fields_per_edit == 1.5
    assert day_one.tasks_with_risk_findings == 1
    assert day_one.tasks_with_missing_fields == 1
    assert day_one.issue_classifications == 1
    assert day_one.confirmed_issues == 1
    assert day_one.false_positive_issues == 0
    assert day_one.false_positive_rate == 0.0
    assert day_one.missed_issue_reports == 2
    assert day_one.tasks_with_missed_issues == 2
    assert day_one.rule_feedback_dispositions == 1
    assert day_one.accepted_rule_feedback == 1
    assert day_one.rejected_rule_feedback == 0

    assert day_two.bucket_start == datetime(2027, 1, 2, tzinfo=UTC)
    assert day_two.total_tasks == 1
    assert day_two.pending_tasks == 1
    assert day_two.closed_tasks == 0
    assert day_two.average_cycle_seconds is None
    assert day_two.human_edited_task_rate == 0.0
    assert day_two.draft_edit_events == 1
    assert day_two.average_changed_fields_per_edit == 1.0
    assert day_two.issue_classifications == 1
    assert day_two.false_positive_issues == 1
    assert day_two.false_positive_rate == 1.0
    assert day_two.missed_issue_reports == 1
    assert day_two.tasks_with_missed_issues == 1
    assert day_two.rule_feedback_dispositions == 1
    assert day_two.rejected_rule_feedback == 1

    # 第三天没有新建任务, 但仍有旧任务或区间末任务的编辑和反馈, 因此属于有样本桶.
    assert day_three.total_tasks == 0
    assert day_three.has_samples is True
    assert day_three.sample_status == "has_samples"
    assert day_three.draft_edit_events == 1
    assert day_three.average_changed_fields_per_edit == 1.0
    assert day_three.issue_classifications == 1
    assert day_three.false_positive_rate == 1.0


def test_source_scopes_filter_tasks_and_all_related_events() -> None:
    """三种来源范围先过滤任务再过滤编辑、反馈、漏报和处置, 历史未分类只进入 all."""
    sources = ("real_trial", "constructed_sample", "test", "legacy_unclassified")
    rows = [_trend_row(f"task-{source}", source=source, status="approved") for source in sources]
    edits = [
        _edit_row(f"task-{source}", "2027-01-01T10:30:00+00:00", ["title"]) for source in sources
    ]
    feedback = [
        {
            "task_id": f"task-{source}",
            "classification": "confirmed",
            "recorded_at": "2027-01-01T11:00:00+00:00",
        }
        for source in sources
    ]
    missed = [
        {"task_id": f"task-{source}", "reported_at": "2027-01-01T12:00:00+00:00"}
        for source in sources
    ]
    dispositions = [
        {
            "task_id": f"task-{source}",
            "decision": "accepted",
            "recorded_at": "2027-01-01T13:00:00+00:00",
        }
        for source in sources
    ]

    def compute(scope: str) -> Any:
        """按指定来源范围计算单个日桶, 便于逐个断言不同来源的聚合结果."""
        return calculate_review_quality_trends(
            rows,
            edits,
            feedback,
            missed,
            dispositions,
            range_start=datetime(2027, 1, 1, tzinfo=UTC),
            range_end=datetime(2027, 1, 2, tzinfo=UTC),
            scope=scope,  # type: ignore[arg-type]
            generated_at=datetime(2027, 1, 3, tzinfo=UTC),
        ).items[0]

    real = compute("real_trial")
    assert real.total_tasks == 1
    assert real.draft_edit_events == 1
    assert real.issue_classifications == 1
    assert real.missed_issue_reports == 1
    assert real.rule_feedback_dispositions == 1

    internal = compute("internal")
    assert internal.total_tasks == 2
    assert internal.draft_edit_events == 2
    assert internal.issue_classifications == 2
    assert internal.missed_issue_reports == 2
    assert internal.rule_feedback_dispositions == 2

    all_sources = compute("all")
    assert all_sources.total_tasks == 4
    assert all_sources.draft_edit_events == 4
    assert all_sources.issue_classifications == 4
    assert all_sources.missed_issue_reports == 4
    assert all_sources.rule_feedback_dispositions == 4


def test_day_and_week_buckets_align_to_utc_boundaries_and_exclude_range_end() -> None:
    """日桶对齐 UTC 00:00, 周桶对齐周一 00:00, 查询区间为含起点不含终点的半开区间."""
    day_rows = [
        _trend_row("before", created_at="2027-01-01T11:59:59+00:00"),
        _trend_row("start", created_at="2027-01-01T12:00:00+00:00"),
        _trend_row("day-two", created_at="2027-01-02T11:59:59+00:00"),
        _trend_row("end", created_at="2027-01-02T12:00:00+00:00"),
    ]
    day_result = calculate_review_quality_trends(
        day_rows,
        [],
        range_start=datetime(2027, 1, 1, 12, 0, tzinfo=UTC),
        range_end=datetime(2027, 1, 2, 12, 0, tzinfo=UTC),
        scope="all",
        bucket="day",
    )
    assert [item.bucket_start for item in day_result.items] == [
        datetime(2027, 1, 1, tzinfo=UTC),
        datetime(2027, 1, 2, tzinfo=UTC),
    ]
    assert [item.total_tasks for item in day_result.items] == [1, 1]

    # 2027-01-06 是周三, 周桶起点必须回退到 2027-01-04 周一 00:00 UTC.
    week_rows = [
        _trend_row("before-range", created_at="2027-01-06T14:59:59+00:00"),
        _trend_row("monday-week", created_at="2027-01-06T15:00:00+00:00"),
        _trend_row("sunday-end", created_at="2027-01-10T23:59:59+00:00"),
        _trend_row("next-monday", created_at="2027-01-11T00:00:00+00:00"),
        _trend_row("range-end", created_at="2027-01-18T00:00:00+00:00"),
    ]
    week_result = calculate_review_quality_trends(
        week_rows,
        [],
        range_start=datetime(2027, 1, 6, 15, 0, tzinfo=UTC),
        range_end=datetime(2027, 1, 18, tzinfo=UTC),
        scope="all",
        bucket="week",
    )
    assert [item.bucket_start for item in week_result.items] == [
        datetime(2027, 1, 4, tzinfo=UTC),
        datetime(2027, 1, 11, tzinfo=UTC),
    ]
    assert [item.bucket_end for item in week_result.items] == [
        datetime(2027, 1, 11, tzinfo=UTC),
        datetime(2027, 1, 18, tzinfo=UTC),
    ]
    assert [item.total_tasks for item in week_result.items] == [2, 1]


def test_export_rejects_more_than_max_buckets_without_truncating() -> None:
    """导出桶数超过上限时整体拒绝, 正好达到上限时完整返回而不截断."""
    start = datetime(2027, 1, 1, tzinfo=UTC)
    too_many_end = start + timedelta(days=MAX_REVIEW_TREND_EXPORT_BUCKETS + 1)
    with pytest.raises(ReviewQualityTrendExportTooLargeError) as error:
        calculate_review_quality_trend_export(
            [],
            [],
            range_start=start,
            range_end=too_many_end,
        )
    assert str(MAX_REVIEW_TREND_EXPORT_BUCKETS) in str(error.value)
    assert "请缩小时间范围" in str(error.value)

    exact_end = start + timedelta(days=MAX_REVIEW_TREND_EXPORT_BUCKETS)
    result = calculate_review_quality_trend_export([], [], range_start=start, range_end=exact_end)
    assert result.total_buckets == MAX_REVIEW_TREND_EXPORT_BUCKETS
    assert len(result.items) == MAX_REVIEW_TREND_EXPORT_BUCKETS
    assert result.limit == MAX_REVIEW_TREND_EXPORT_BUCKETS


def test_csv_export_has_bom_chinese_headers_empty_cells_and_formula_guard() -> None:
    """CSV 带 UTF-8 BOM 和中文表头, 空样本保留空单元格, 危险前缀被加单引号并正确转义."""
    result = calculate_review_quality_trends(
        [
            _trend_row(
                "task-a",
                status="approved",
                created_at="2027-01-01T10:00:00+00:00",
                reviewed_at="2027-01-01T11:00:00+00:00",
                human_versions=1,
                risk_findings=[{"term": "best"}],
            )
        ],
        [_edit_row("task-a", "2027-01-01T10:30:00+00:00", ["title", "description"])],
        [
            {
                "task_id": "task-a",
                "classification": "false_positive",
                "recorded_at": "2027-01-01T11:30:00+00:00",
            }
        ],
        [],
        [{"task_id": "task-a", "decision": "accepted", "recorded_at": "2027-01-01T12:00:00+00:00"}],
        range_start=datetime(2027, 1, 1, tzinfo=UTC),
        range_end=datetime(2027, 1, 3, tzinfo=UTC),
        generated_at=datetime(2027, 1, 5, 6, 7, 8, tzinfo=UTC),
    )

    content = build_review_quality_trend_csv(result)
    assert content.startswith(b"\xef\xbb\xbf")
    rows = list(csv.reader(io.StringIO(content.decode("utf-8-sig"))))
    assert rows[0] == CSV_HEADERS
    assert len(rows) == 3

    sampled = rows[1]
    assert sampled[0] == "2027-01-05T06:07:08+00:00"
    assert sampled[1] == "real_trial"
    assert sampled[2] == "day"
    assert sampled[3] == "2027-01-01T00:00:00+00:00"
    assert sampled[4] == "2027-01-03T00:00:00+00:00"
    assert sampled[5] == "2027-01-01T00:00:00+00:00"
    assert sampled[6] == "2027-01-02T00:00:00+00:00"
    assert sampled[7] == "has_samples"
    assert sampled[8] == "1"
    assert sampled[13] == "3600.0"
    assert sampled[19] == "2.0"
    assert sampled[25] == "1.0"

    empty = rows[2]
    assert empty[7] == "no_samples"
    assert empty[8] == "0"
    for index in (13, 19, 25):
        assert empty[index] == ""

    # 外部可控字符串如果带表格公式前缀必须先加单引号, 再交给 csv 模块处理逗号、引号和换行.
    dangerous = ["=1+1", "+SUM(A1)", "-1", "@cmd", "\tlead", "\rlead"]
    for raw in dangerous:
        assert safe_cell(raw) == f"'{raw}"
    assert safe_cell(None) == ""
    assert safe_cell("普通文本") == "普通文本"
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    samples = [*dangerous, "a,b", 'say "hi"', "line1\nline2"]
    writer.writerow([safe_cell(sample) for sample in samples])
    parsed = next(csv.reader(io.StringIO(output.getvalue())))
    assert parsed == [
        "'=1+1",
        "'+SUM(A1)",
        "'-1",
        "'@cmd",
        "'\tlead",
        "'\rlead",
        "a,b",
        'say "hi"',
        "line1\nline2",
    ]


async def test_empty_review_trends_api_and_export_return_no_sample_semantics(
    client: httpx.AsyncClient,
) -> None:
    """空库调用趋势和导出接口时, 返回空桶、无样本状态和空指标单元格."""
    params = {"from": "2027-01-01T00:00:00Z", "to": "2027-01-04T00:00:00Z"}
    response = await client.get("/api/v1/review-metrics/trends", params=params)
    assert response.status_code == 200
    body = response.json()
    assert body["scope"] == "real_trial"
    assert body["bucket"] == "day"
    assert body["total_buckets"] == 3
    assert body["has_samples"] is False
    assert body["sample_status"] == "no_samples"
    assert datetime.fromisoformat(body["range_start"]) == datetime(2027, 1, 1, tzinfo=UTC)
    assert datetime.fromisoformat(body["range_end"]) == datetime(2027, 1, 4, tzinfo=UTC)
    assert len(body["items"]) == 3
    for item in body["items"]:
        assert item["has_samples"] is False
        assert item["sample_status"] == "no_samples"
        assert item["average_cycle_seconds"] is None
        assert item["average_changed_fields_per_edit"] is None
        assert item["false_positive_rate"] is None

    export = await client.get("/api/v1/review-metrics/trends/export", params=params)
    assert export.status_code == 200
    assert export.headers["content-type"].startswith("text/csv")
    assert re.fullmatch(
        r'attachment; filename="sellerflow-review-quality-trends-\d{8}T\d{6}Z\.csv"',
        export.headers["content-disposition"],
    )
    assert export.content.startswith(b"\xef\xbb\xbf")
    rows = list(csv.reader(io.StringIO(export.content.decode("utf-8-sig"))))
    assert rows[0] == CSV_HEADERS
    assert len(rows) == 4
    for row in rows[1:]:
        assert row[7] == "no_samples"
        assert row[8] == "0"
        assert row[13] == ""
        assert row[19] == ""
        assert row[25] == ""


async def test_trend_api_filters_all_three_source_scopes(
    client: httpx.AsyncClient,
    task_store: ReviewTaskStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """接口默认只计真实试用, internal 只计内部来源, all 才包含历史未分类任务."""
    now = [datetime(2027, 1, 5, 10, 0, tzinfo=UTC)]
    monkeypatch.setattr(task_store_module, "_utc_now", lambda: now[0])

    real = await _create_task(
        client,
        data_source="real_trial",
        trial_cohort="2027-01-真实试用",
        sku="TREND-REAL",
    )
    sample = await _create_task(client, data_source="constructed_sample", sku="TREND-SAMPLE")
    await _create_task(client, data_source="test", sku="TREND-TEST")
    legacy = await _create_task(client, data_source="constructed_sample", sku="TREND-LEGACY")
    # 迁移前任务只能由数据库保留为 legacy_unclassified, 新接口不允许直接提交.
    with sqlite3.connect(task_store.database_path) as connection:
        connection.execute(
            "UPDATE listing_tasks SET data_source = 'legacy_unclassified' WHERE id = ?",
            (legacy["id"],),
        )

    for created in (real, sample):
        issue_id = created["review"]["issues"][0]["id"]
        feedback = await client.post(
            f"/api/v1/listing-drafts/{created['id']}/feedback/issues",
            json={
                "issue_id": issue_id,
                "classification": "false_positive",
                "note": "用于验证来源过滤的误报判断",
            },
        )
        assert feedback.status_code == 200

    params = {"from": "2027-01-05T00:00:00Z", "to": "2027-01-06T00:00:00Z"}
    default_body = (await client.get("/api/v1/review-metrics/trends", params=params)).json()
    assert default_body["scope"] == "real_trial"
    assert default_body["items"][0]["total_tasks"] == 1
    assert default_body["items"][0]["issue_classifications"] == 1

    internal = (
        await client.get("/api/v1/review-metrics/trends", params={**params, "scope": "internal"})
    ).json()
    assert internal["items"][0]["total_tasks"] == 2
    assert internal["items"][0]["issue_classifications"] == 1

    all_sources = (
        await client.get("/api/v1/review-metrics/trends", params={**params, "scope": "all"})
    ).json()
    assert all_sources["items"][0]["total_tasks"] == 4
    assert all_sources["items"][0]["issue_classifications"] == 2


async def test_week_trend_api_normalizes_offsets_and_uses_half_open_range(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """周桶以周一 00:00 UTC 起始, 无时区按 UTC, 带偏移时间转换 UTC, 终点不计入."""
    now = [datetime(2027, 1, 4, 0, 0, tzinfo=UTC)]
    monkeypatch.setattr(task_store_module, "_utc_now", lambda: now[0])
    await _create_task(
        client, data_source="real_trial", trial_cohort="周桶试点", sku="TREND-WEEK-1"
    )
    now[0] = datetime(2027, 1, 10, 23, 59, 59, tzinfo=UTC)
    await _create_task(
        client, data_source="real_trial", trial_cohort="周桶试点", sku="TREND-WEEK-2"
    )
    now[0] = datetime(2027, 1, 11, 0, 0, tzinfo=UTC)
    await _create_task(
        client, data_source="real_trial", trial_cohort="周桶试点", sku="TREND-WEEK-3"
    )
    now[0] = datetime(2027, 1, 18, 0, 0, tzinfo=UTC)
    await _create_task(
        client, data_source="real_trial", trial_cohort="周桶试点", sku="TREND-WEEK-4"
    )

    weekly = await client.get(
        "/api/v1/review-metrics/trends",
        params={
            "from": "2027-01-04T00:00:00",
            "to": "2027-01-18T08:00:00+08:00",
            "bucket": "week",
            "scope": "real_trial",
        },
    )
    assert weekly.status_code == 200
    weekly_body = weekly.json()
    assert datetime.fromisoformat(weekly_body["range_start"]) == datetime(
        2027, 1, 4, 0, 0, tzinfo=UTC
    )
    assert datetime.fromisoformat(weekly_body["range_end"]) == datetime(
        2027, 1, 18, 0, 0, tzinfo=UTC
    )
    assert weekly_body["total_buckets"] == 2
    week_one, week_two = weekly_body["items"]
    assert datetime.fromisoformat(week_one["bucket_start"]) == datetime(2027, 1, 4, tzinfo=UTC)
    assert datetime.fromisoformat(week_one["bucket_end"]) == datetime(2027, 1, 11, tzinfo=UTC)
    assert week_one["total_tasks"] == 2
    assert datetime.fromisoformat(week_two["bucket_start"]) == datetime(2027, 1, 11, tzinfo=UTC)
    assert datetime.fromisoformat(week_two["bucket_end"]) == datetime(2027, 1, 18, tzinfo=UTC)
    assert week_two["total_tasks"] == 1

    daily = await client.get(
        "/api/v1/review-metrics/trends",
        params={
            "from": "2027-01-03T19:00:00-05:00",
            "to": "2027-01-18T00:00:00Z",
            "bucket": "day",
            "scope": "real_trial",
            "limit": "100",
        },
    )
    assert daily.status_code == 200
    daily_body = daily.json()
    assert datetime.fromisoformat(daily_body["range_start"]) == datetime(
        2027, 1, 4, 0, 0, tzinfo=UTC
    )
    assert daily_body["total_buckets"] == 14
    assert sum(item["total_tasks"] for item in daily_body["items"]) == 3


async def test_trend_pagination_keeps_range_level_sample_flags(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """分页只截取桶序列, 顶层 has_samples 和 total_buckets 始终基于完整查询范围."""
    now = [datetime(2027, 1, 2, 12, 0, tzinfo=UTC)]
    monkeypatch.setattr(task_store_module, "_utc_now", lambda: now[0])
    await _create_task(
        client, data_source="real_trial", trial_cohort="分页试点", sku="TREND-PAGE-1"
    )
    base_params = {
        "from": "2027-01-01T00:00:00Z",
        "to": "2027-01-04T00:00:00Z",
        "scope": "real_trial",
    }

    first_page = (
        await client.get(
            "/api/v1/review-metrics/trends", params={**base_params, "limit": "1", "offset": "0"}
        )
    ).json()
    assert first_page["total_buckets"] == 3
    assert first_page["has_samples"] is True
    assert first_page["sample_status"] == "has_samples"
    assert first_page["limit"] == 1
    assert first_page["offset"] == 0
    assert len(first_page["items"]) == 1
    assert first_page["items"][0]["sample_status"] == "no_samples"
    assert first_page["items"][0]["total_tasks"] == 0

    middle_page = (
        await client.get(
            "/api/v1/review-metrics/trends", params={**base_params, "limit": "2", "offset": "1"}
        )
    ).json()
    assert middle_page["has_samples"] is True
    assert [item["total_tasks"] for item in middle_page["items"]] == [1, 0]

    beyond = (
        await client.get(
            "/api/v1/review-metrics/trends", params={**base_params, "limit": "1", "offset": "5"}
        )
    ).json()
    assert beyond["items"] == []
    assert beyond["total_buckets"] == 3
    assert beyond["has_samples"] is True
    assert beyond["sample_status"] == "has_samples"


async def test_trend_validation_errors_are_fixed_chinese_422(
    client: httpx.AsyncClient,
) -> None:
    """非法范围、来源、分桶和分页统一返回固定中文 422, 不回显外部输入."""
    base = {"from": "2027-01-01T00:00:00Z", "to": "2027-01-02T00:00:00Z"}
    common_cases: list[tuple[dict[str, str], str]] = [
        ({"to": "2027-01-02T00:00:00Z"}, "缺少 from 参数"),
        ({"from": "2027-01-01T00:00:00Z"}, "缺少 to 参数"),
        (
            {"from": "not-a-time", "to": "2027-01-02T00:00:00Z"},
            "from 必须为有效的 ISO 8601 日期时间",
        ),
        ({"from": "2027-01-01T00:00:00Z", "to": "bad"}, "to 必须为有效的 ISO 8601 日期时间"),
        (
            {"from": "2027-01-03T00:00:00Z", "to": "2027-01-02T00:00:00Z"},
            "开始时间必须早于结束时间",
        ),
        (
            {"from": "2027-01-01T00:00:00Z", "to": "2027-01-01T00:00:00Z"},
            "开始时间必须早于结束时间",
        ),
        (
            {"from": "2027-01-01T00:00:00Z", "to": "2029-01-02T00:00:00Z"},
            "查询时间范围不能超过 730 天",
        ),
        ({**base, "scope": "secret-scope-marker"}, "scope 只能是 real_trial、internal 或 all"),
        ({**base, "bucket": "month"}, "bucket 只能是 day 或 week"),
    ]
    for path in TREND_PATHS:
        for params, expected in common_cases:
            response = await client.get(path, params=params)
            assert response.status_code == 422
            assert response.json() == {"detail": f"趋势查询条件无效: {expected}"}
            assert "secret-scope-marker" not in response.text

    pagination_cases = [
        ("limit", "0", "limit 必须在 1 至 100 之间"),
        ("limit", "101", "limit 必须在 1 至 100 之间"),
        ("limit", "abc", "limit 必须为整数"),
        ("offset", "-1", "offset 必须在 0 至 10000 之间"),
        ("offset", "10001", "offset 必须在 0 至 10000 之间"),
        ("offset", "1.5", "offset 必须为整数"),
    ]
    for name, value, expected in pagination_cases:
        response = await client.get("/api/v1/review-metrics/trends", params={**base, name: value})
        assert response.status_code == 422
        assert response.json() == {"detail": f"趋势查询条件无效: {expected}"}

    # 恰好 730 天的查询允许分页查看, 但整段导出会因为桶数超过 366 被拒绝.
    allowed_range = {"from": "2027-01-01T00:00:00Z", "to": "2028-12-31T00:00:00Z"}
    query = await client.get(
        "/api/v1/review-metrics/trends", params={**allowed_range, "limit": "1"}
    )
    assert query.status_code == 200
    assert query.json()["total_buckets"] == 730
    oversized = await client.get("/api/v1/review-metrics/trends/export", params=allowed_range)
    assert oversized.status_code == 422
    assert oversized.json() == {
        "detail": "当前范围包含 730 个趋势桶, 单次最多导出 366 个, 请缩小时间范围"
    }

    # 刚好 366 个日桶允许导出, 367 个则整单拒绝.
    export_max = {"from": "2027-01-01T00:00:00Z", "to": "2028-01-02T00:00:00Z"}
    export_ok = await client.get("/api/v1/review-metrics/trends/export", params=export_max)
    assert export_ok.status_code == 200
    rows = list(csv.reader(io.StringIO(export_ok.content.decode("utf-8-sig"))))
    assert len(rows) == 1 + 366
    export_too_many = {"from": "2027-01-01T00:00:00Z", "to": "2028-01-03T00:00:00Z"}
    export_rejected = await client.get(
        "/api/v1/review-metrics/trends/export", params=export_too_many
    )
    assert export_rejected.status_code == 422
    assert export_rejected.json() == {
        "detail": "当前范围包含 367 个趋势桶, 单次最多导出 366 个, 请缩小时间范围"
    }


async def test_trends_use_latest_feedback_and_disposition_result_only(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """同一问题多次反馈和同一线索多次处置只计最新结果, 并按最新记录时间入桶."""
    now = [datetime(2027, 2, 1, 10, 0, tzinfo=UTC)]
    monkeypatch.setattr(task_store_module, "_utc_now", lambda: now[0])
    task = await _create_task(client, data_source="constructed_sample", sku="TREND-DEDUP")
    task_id = task["id"]
    issue_id = task["review"]["issues"][0]["id"]

    now[0] = datetime(2027, 2, 1, 11, 0, tzinfo=UTC)
    first_feedback = await client.post(
        f"/api/v1/listing-drafts/{task_id}/feedback/issues",
        json={"issue_id": issue_id, "classification": "false_positive", "note": "首次判断为误报"},
    )
    assert first_feedback.status_code == 200
    now[0] = datetime(2027, 2, 1, 12, 0, tzinfo=UTC)
    missed = await client.post(
        f"/api/v1/listing-drafts/{task_id}/feedback/missed",
        json={
            "category": "risk_claim",
            "section": "description",
            "note": "记录一条待评估的漏报线索",
        },
    )
    assert missed.status_code == 200

    # 次日改判为有效问题; 旧误报记录保留, 但趋势只应在 2 月 2 日计入有效问题.
    now[0] = datetime(2027, 2, 2, 9, 0, tzinfo=UTC)
    second_feedback = await client.post(
        f"/api/v1/listing-drafts/{task_id}/feedback/issues",
        json={"issue_id": issue_id, "classification": "confirmed", "note": "复核后确认是有效问题"},
    )
    assert second_feedback.status_code == 200
    queue = (await client.get("/api/v1/rule-feedback", params={"status": "all"})).json()
    by_kind = {item["feedback_kind"]: item for item in queue["items"]}
    issue_item = by_kind["issue_accuracy"]
    missed_item = by_kind["missed_issue"]

    now[0] = datetime(2027, 2, 2, 10, 0, tzinfo=UTC)
    first_disposition = await client.post(
        f"/api/v1/rule-feedback/issue_accuracy/{issue_item['feedback_id']}/dispositions",
        json={"decision": "accepted", "note": "首次处置纳入评估"},
    )
    assert first_disposition.status_code == 200
    now[0] = datetime(2027, 2, 2, 11, 0, tzinfo=UTC)
    missed_disposition = await client.post(
        f"/api/v1/rule-feedback/missed_issue/{missed_item['feedback_id']}/dispositions",
        json={"decision": "accepted", "note": "漏报线索纳入评估"},
    )
    assert missed_disposition.status_code == 200
    # 再次改判问题反馈处置, 新结论应落在 2 月 3 日, 且取代 2 月 2 日的接受结果.
    now[0] = datetime(2027, 2, 3, 10, 0, tzinfo=UTC)
    second_disposition = await client.post(
        f"/api/v1/rule-feedback/issue_accuracy/{issue_item['feedback_id']}/dispositions",
        json={"decision": "rejected", "note": "补充证据后不纳入调整"},
    )
    assert second_disposition.status_code == 200

    response = await client.get(
        "/api/v1/review-metrics/trends",
        params={
            "from": "2027-02-01T00:00:00Z",
            "to": "2027-02-04T00:00:00Z",
            "scope": "internal",
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["total_buckets"] == 3
    day_one, day_two, day_three = body["items"]

    assert day_one["total_tasks"] == 1
    assert day_one["issue_classifications"] == 0
    assert day_one["false_positive_rate"] is None
    assert day_one["missed_issue_reports"] == 1
    assert day_one["rule_feedback_dispositions"] == 0

    assert day_two["total_tasks"] == 0
    assert day_two["issue_classifications"] == 1
    assert day_two["confirmed_issues"] == 1
    assert day_two["false_positive_issues"] == 0
    assert day_two["false_positive_rate"] == 0.0
    assert day_two["rule_feedback_dispositions"] == 1
    assert day_two["accepted_rule_feedback"] == 1
    assert day_two["rejected_rule_feedback"] == 0

    assert day_three["rule_feedback_dispositions"] == 1
    assert day_three["accepted_rule_feedback"] == 0
    assert day_three["rejected_rule_feedback"] == 1


async def test_trend_response_and_export_do_not_leak_sensitive_content_or_write_audit(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """趋势响应和 CSV 不含商品原文、反馈理由等敏感内容, 查询和导出也不写统一审计."""
    now = [datetime(2027, 3, 1, 10, 0, tzinfo=UTC)]
    monkeypatch.setattr(task_store_module, "_utc_now", lambda: now[0])
    markers = [
        "SECRET_PRODUCT_NAME_9F3A",
        "SECRET_SOURCE_TEXT_7B2C",
        "SECRET_COHORT_6D4E",
        "SECRET_FEEDBACK_NOTE_1A2B",
        "SECRET_MISSED_EXCERPT_3C4D",
        "SECRET_MISSED_NOTE_5E6F",
        "SECRET_DISPOSITION_NOTE_7A8B",
        "SECRET_DISPOSITION_NOTE_9C0D",
    ]
    task = await _create_task(
        client,
        data_source="real_trial",
        trial_cohort="SECRET_COHORT_6D4E",
        sku="TREND-SECRET",
        product_name="SECRET_PRODUCT_NAME_9F3A 趋势测试保温杯",
        source_text=(
            "品牌: ExampleBrand\n材质: 304 stainless steel\nSECRET_SOURCE_TEXT_7B2C 供应商内部备注"
        ),
    )
    task_id = task["id"]
    issue_id = task["review"]["issues"][0]["id"]
    feedback = await client.post(
        f"/api/v1/listing-drafts/{task_id}/feedback/issues",
        json={
            "issue_id": issue_id,
            "classification": "false_positive",
            "note": "SECRET_FEEDBACK_NOTE_1A2B 完整反馈理由",
        },
    )
    assert feedback.status_code == 200
    missed = await client.post(
        f"/api/v1/listing-drafts/{task_id}/feedback/missed",
        json={
            "category": "risk_claim",
            "section": "description",
            "excerpt": "SECRET_MISSED_EXCERPT_3C4D",
            "note": "SECRET_MISSED_NOTE_5E6F 漏报说明",
        },
    )
    assert missed.status_code == 200
    queue = (await client.get("/api/v1/rule-feedback", params={"status": "all"})).json()
    by_kind = {item["feedback_kind"]: item for item in queue["items"]}
    for kind, note in (
        ("issue_accuracy", "SECRET_DISPOSITION_NOTE_7A8B 首次处置理由"),
        ("missed_issue", "SECRET_DISPOSITION_NOTE_9C0D 漏报处置理由"),
    ):
        disposition = await client.post(
            f"/api/v1/rule-feedback/{kind}/{by_kind[kind]['feedback_id']}/dispositions",
            json={"decision": "accepted", "note": note},
        )
        assert disposition.status_code == 200

    audit_before = await client.get("/api/v1/audit-events", params={"limit": "100"})
    assert audit_before.status_code == 200
    audit_total_before = audit_before.json()["total"]
    params = {
        "from": "2027-03-01T00:00:00Z",
        "to": "2027-03-02T00:00:00Z",
        "scope": "real_trial",
    }

    trend = await client.get("/api/v1/review-metrics/trends", params=params)
    assert trend.status_code == 200
    body = trend.json()
    assert body["items"][0]["total_tasks"] == 1
    assert body["items"][0]["false_positive_issues"] == 1
    assert body["items"][0]["rule_feedback_dispositions"] == 2
    forbidden_keys = {
        "product_name",
        "source_text",
        "prompt",
        "note",
        "excerpt",
        "actor",
        "trial_cohort",
        "authorization",
        "cookie",
    }
    assert forbidden_keys.isdisjoint(body["items"][0].keys())
    assert forbidden_keys.isdisjoint(body.keys())

    export = await client.get("/api/v1/review-metrics/trends/export", params=params)
    assert export.status_code == 200
    csv_text = export.content.decode("utf-8-sig")
    for marker in markers:
        assert marker not in trend.text
        assert marker not in csv_text

    # 统一审计是既有业务表的只读 UNION; 趋势查询和导出不应制造任何影子日志.
    audit_after = await client.get("/api/v1/audit-events", params={"limit": "100"})
    assert audit_after.status_code == 200
    assert audit_after.json()["total"] == audit_total_before
    assert all(
        "trend" not in item["event_type"] and "export" not in item["event_type"]
        for item in audit_after.json()["items"]
    )

    # 固定错误语义也不能把非法来源参数原样回显到响应里.
    invalid = await client.get(
        "/api/v1/review-metrics/trends",
        params={**params, "scope": "SECRET_SCOPE_MARKER"},
    )
    assert invalid.status_code == 422
    assert invalid.json() == {
        "detail": "趋势查询条件无效: scope 只能是 real_trial、internal 或 all"
    }
    assert "SECRET_SCOPE_MARKER" not in invalid.text


async def test_trend_endpoints_require_login_and_listing_read_permission(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """未登录返回固定 401, 缺少审核读取权限返回固定 403, 只读审计角色仍可访问."""
    database = tmp_path / "secure-trends.db"
    app = create_app(
        generator=FakeGenerator(),
        task_store=ReviewTaskStore(database),
        auth_enabled=True,
    )
    auth_store = AuthStore(database)
    auth_store.create_user("operator", "库存运营", USER_PASSWORD, Role.OPERATOR)
    auth_store.create_user("auditor", "只读审计", USER_PASSWORD, Role.AUDITOR)
    params = {"from": "2027-01-01T00:00:00Z", "to": "2027-01-02T00:00:00Z"}

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as anonymous:
        for path in TREND_PATHS:
            response = await anonymous.get(path, params=params)
            assert response.status_code == 401
            assert response.json() == {"detail": "请先登录"}

    operator = await _login(app, "operator")
    auditor = await _login(app, "auditor")
    try:
        # 临时移除运营角色的审核读取权限, 确认两个接口都依赖同一权限矩阵而非前端隐藏.
        restricted = ROLE_PERMISSIONS[Role.OPERATOR] - {Permission.LISTING_READ}
        monkeypatch.setitem(ROLE_PERMISSIONS, Role.OPERATOR, restricted)
        for path in TREND_PATHS:
            forbidden = await operator.get(path, params=params)
            assert forbidden.status_code == 403
            assert forbidden.json() == {"detail": "当前角色 operator 无权执行此操作"}

        trend = await auditor.get("/api/v1/review-metrics/trends", params=params)
        assert trend.status_code == 200
        export = await auditor.get("/api/v1/review-metrics/trends/export", params=params)
        assert export.status_code == 200
        assert re.fullmatch(
            r'attachment; filename="sellerflow-review-quality-trends-\d{8}T\d{6}Z\.csv"',
            export.headers["content-disposition"],
        )
    finally:
        await operator.aclose()
        await auditor.aclose()
