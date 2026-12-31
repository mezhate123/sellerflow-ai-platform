"""审核效率与质量指标单元测试: 验证耗时、编辑率和风险数量来自真实记录."""

import json

from sellerflow.listing.metrics import calculate_review_metrics


def test_review_metrics_calculates_cycle_edit_and_quality_rates() -> None:
    """关闭任务平均周期、人工编辑率、字段改动和风险/缺失数量计算准确."""
    rows = [
        {
            "status": "approved",
            "created_at": "2026-12-30T10:00:00+00:00",
            "reviewed_at": "2026-12-30T11:00:00+00:00",
            "human_versions": 2,
            "review_json": json.dumps(
                {"risk_findings": [{"term": "best"}], "missing_fields": ["package_contents"]}
            ),
        },
        {
            "status": "returned",
            "created_at": "2026-12-30T10:00:00+00:00",
            "reviewed_at": "2026-12-30T10:30:00+00:00",
            "human_versions": 0,
            "review_json": json.dumps({"risk_findings": [], "missing_fields": []}),
        },
        {
            "status": "needs_review",
            "created_at": "2026-12-30T12:00:00+00:00",
            "reviewed_at": None,
            "human_versions": 0,
            "review_json": json.dumps({"risk_findings": [], "missing_fields": []}),
        },
    ]
    edits = [
        json.dumps({"changed_fields": ["title", "key_points"]}),
        json.dumps({"changed_fields": ["description"]}),
    ]

    feedback = [
        {"classification": "confirmed"},
        {"classification": "false_positive"},
        {"classification": "false_positive"},
    ]
    missed = [{"task_id": "task-a"}, {"task_id": "task-a"}]

    metrics = calculate_review_metrics(rows, edits, feedback, missed)

    assert metrics.total_tasks == 3
    assert metrics.pending_tasks == 1
    assert metrics.approved_tasks == 1
    assert metrics.returned_tasks == 1
    assert metrics.average_cycle_seconds == 2700.0
    assert metrics.human_edited_tasks == 1
    assert metrics.human_edited_task_rate == 1 / 3
    assert metrics.human_versions == 2
    assert metrics.average_changed_fields_per_edit == 1.5
    assert metrics.tasks_with_risk_findings == 1
    assert metrics.tasks_with_missing_fields == 1
    assert metrics.issue_classifications == 3
    assert metrics.confirmed_issues == 1
    assert metrics.false_positive_issues == 2
    assert metrics.false_positive_rate == 2 / 3
    assert metrics.missed_issue_reports == 2
    assert metrics.tasks_with_missed_issues == 1


def test_empty_review_metrics_are_zero_not_fabricated() -> None:
    """没有任何任务时比率和平均值返回零/空值, 不伪造试用效果."""
    metrics = calculate_review_metrics([], [])
    assert metrics.total_tasks == 0
    assert metrics.average_cycle_seconds is None
    assert metrics.human_edited_task_rate == 0.0
    assert metrics.average_changed_fields_per_edit is None
    # 没有人工反馈时误报率保持未采集, 不能显示成看似完美的 0%。
    assert metrics.false_positive_rate is None
    assert metrics.confirmed_issues == 0
    assert metrics.missed_issue_reports == 0
