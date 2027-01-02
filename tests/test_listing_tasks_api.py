"""人工审核任务保存、修改、通过、退回和留痕接口的自动化测试."""

import csv
import io
import json
import sqlite3
from collections.abc import AsyncIterator
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

import sellerflow.listing.task_store as task_store_module
from sellerflow.listing.errors import AIProviderRequestError
from sellerflow.listing.models import (
    DraftAttribute,
    GeneratedListingContent,
    GroundedText,
    ListingDraft,
    ListingFact,
    ProductSource,
)
from sellerflow.listing.task_models import BatchReopenRequest, BatchTaskAssignmentRequest
from sellerflow.listing.task_store import ReviewTaskStore
from sellerflow.main import create_app

# 测试提交的商品资料, 资料中故意没有包装清单以验证缺失提示.
SOURCE_PAYLOAD: dict[str, Any] = {
    "sku": "BTL-500-BLK",
    "product_name": "Insulated Bottle",
    "target_marketplace": "amazon_us",
    "source_text": (
        "品牌: ExampleBrand\n材质: 304 stainless steel\n颜色: Matte Black\n容量: 500ml"
    ),
}


def make_content() -> GeneratedListingContent:
    """构造固定且可通过原文依据核对的模拟模型输出."""
    return GeneratedListingContent(
        facts=[
            ListingFact(field="brand", value="ExampleBrand", evidence="品牌: ExampleBrand"),
            ListingFact(
                field="material",
                value="304 stainless steel",
                evidence="材质: 304 stainless steel",
            ),
            ListingFact(field="color", value="Matte Black", evidence="颜色: Matte Black"),
            ListingFact(field="capacity", value="500ml", evidence="容量: 500ml"),
        ],
        draft=ListingDraft(
            title=GroundedText(
                text="ExampleBrand 500ml Insulated Bottle, Matte Black",
                source_fields=["brand", "capacity", "color"],
            ),
            key_points=[
                GroundedText(text="Made with 304 stainless steel.", source_fields=["material"])
            ],
            description=GroundedText(
                text="An insulated bottle from ExampleBrand in Matte Black.",
                source_fields=["brand", "color"],
            ),
            search_terms=["insulated bottle", "500ml water bottle"],
            attributes=[
                DraftAttribute(
                    name="material",
                    value="304 stainless steel",
                    source_fields=["material"],
                )
            ],
        ),
    )


class FakeGenerator:
    """每次返回相同固定结果的模拟模型, 不调用外部网络."""

    @property
    def model_name(self) -> str:
        """返回用于创建事件和响应展示的固定模型名."""
        return "fake-model"

    async def generate(self, source: ProductSource) -> GeneratedListingContent:
        """忽略输入内容并返回可预测的模拟草稿."""
        del source
        return make_content()


@pytest.fixture
def task_store(tmp_path: Path) -> ReviewTaskStore:
    """为每个测试创建独立 SQLite 文件, 保证用例之间不共享任务."""
    return ReviewTaskStore(tmp_path / "review-tasks-test.db")


@pytest.fixture
async def client(task_store: ReviewTaskStore) -> AsyncIterator[httpx.AsyncClient]:
    """提供连接内存应用的异步客户端, 模型和数据库都使用测试替身."""
    app = create_app(generator=FakeGenerator(), task_store=task_store, auth_enabled=False)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as http_client:
        yield http_client


async def create_task(client: httpx.AsyncClient) -> dict[str, Any]:
    """提交样例商品并返回保存后的审核任务详情."""
    response = await client.post("/api/v1/listing-drafts", json=SOURCE_PAYLOAD)
    assert response.status_code == 200
    result: dict[str, Any] = response.json()
    return result


async def create_returned_task(
    client: httpx.AsyncClient, sku: str, comment: str = "请补充商品资料后修订"
) -> dict[str, Any]:
    """创建并退回一个审核任务, 供批量重开成功与失败路径复用."""
    created = await client.post(
        "/api/v1/listing-drafts",
        json={**SOURCE_PAYLOAD, "sku": sku},
    )
    assert created.status_code == 200
    task_id = created.json()["id"]
    returned = await client.post(
        f"/api/v1/listing-drafts/{task_id}/review",
        json={"action": "return", "reviewer_name": "退回审核员", "comment": comment},
    )
    assert returned.status_code == 200
    result: dict[str, Any] = returned.json()
    return result


def task_reopen_snapshot(detail: dict[str, Any]) -> dict[str, Any]:
    """提取批量重开失败时不得改变的业务字段和历史快照."""
    return {
        key: deepcopy(detail[key])
        for key in (
            "status",
            "current_version",
            "approved_version",
            "reviewer_name",
            "reviewed_at",
            "review_comment",
            "updated_at",
            "draft",
            "history",
        )
    }


async def test_batch_create_keeps_successes_when_one_model_call_fails(tmp_path: Path) -> None:
    """批量导入逐条返回成功/失败, 部分失败不撤销已经生成并保存的任务."""

    class MixedBatchGenerator:
        """按 SKU 模拟正常与失败的模型调用."""

        @property
        def model_name(self) -> str:
            return "batch-fake-model"

        async def generate(self, source: ProductSource) -> GeneratedListingContent:
            if source.sku.startswith("FAIL"):
                raise AIProviderRequestError("模型暂时不可用")
            return make_content()

    store = ReviewTaskStore(tmp_path / "batch-import.db")
    app = create_app(generator=MixedBatchGenerator(), task_store=store, auth_enabled=False)
    items = [
        {**SOURCE_PAYLOAD, "sku": "BATCH-OK-1", "data_source": "test"},
        {**SOURCE_PAYLOAD, "sku": "FAIL-2", "data_source": "test"},
        {**SOURCE_PAYLOAD, "sku": "BATCH-OK-3", "data_source": "test"},
    ]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        response = await client.post("/api/v1/listing-drafts/batch", json={"items": items})
        assert response.status_code == 200
        body = response.json()
        assert (body["total"], body["created_count"], body["failed_count"]) == (3, 2, 1)
        assert [item["status"] for item in body["results"]] == ["created", "failed", "created"]
        assert body["results"][1]["error"] == "模型暂时不可用"
        saved = await client.get("/api/v1/listing-drafts", params={"data_source": "test"})
        assert saved.json()["total"] == 2
        duplicate = await client.post(
            "/api/v1/listing-drafts/batch", json={"items": [items[0], items[0]]}
        )
        assert duplicate.status_code == 422
        empty = await client.post("/api/v1/listing-drafts/batch", json={"items": []})
        assert empty.status_code == 422


async def test_approved_task_exports_safe_json_and_csv_handoff_files(
    client: httpx.AsyncClient,
) -> None:
    """已批准定稿可导出两种格式, 只含交接所需内容且不带原始资料或内部历史."""
    created = await create_task(client)
    task_id = created["id"]
    approved = await client.post(
        f"/api/v1/listing-drafts/{task_id}/review",
        json={"action": "approve", "reviewer_name": "主管李", "comment": "核对完成"},
    )
    assert approved.status_code == 200

    json_response = await client.get(
        f"/api/v1/listing-drafts/{task_id}/export", params={"format": "json"}
    )
    assert json_response.status_code == 200
    assert json_response.headers["content-type"].startswith("application/json")
    assert "sellerflow-listing-BTL-500-BLK-v1.json" in json_response.headers["content-disposition"]
    payload = json.loads(json_response.content)
    assert payload["export_schema_version"] == 1
    assert payload["task_id"] == task_id
    assert payload["approved_version"] == 1
    assert payload["approved_by"] == "主管李"
    assert payload["data_source"] == "constructed_sample"
    assert payload["listing"]["title"] == "ExampleBrand 500ml Insulated Bottle, Matte Black"
    assert payload["listing"]["key_points"] == ["Made with 304 stainless steel."]
    assert payload["listing"]["attributes"] == [
        {"name": "material", "value": "304 stainless steel"}
    ]
    # 原始供应商资料、事实核对和审核历史不进入运营交接文件.
    assert {"source", "facts", "history", "issue_accuracy_feedback"}.isdisjoint(payload)
    assert "source_fields" not in payload["listing"]["title"]

    csv_response = await client.get(
        f"/api/v1/listing-drafts/{task_id}/export", params={"format": "csv"}
    )
    assert csv_response.status_code == 200
    assert csv_response.headers["content-type"].startswith("text/csv")
    assert "sellerflow-listing-BTL-500-BLK-v1.csv" in csv_response.headers["content-disposition"]
    assert csv_response.content.startswith(b"\xef\xbb\xbf")
    rows = list(csv.reader(io.StringIO(csv_response.content.decode("utf-8-sig"))))
    assert len(rows) == 2
    assert rows[0][-5:] == ["标题", "卖点", "商品描述", "搜索关键词", "结构化属性"]
    exported = dict(zip(rows[0], rows[1], strict=True))
    assert exported["审核人"] == "主管李"
    assert exported["标题"] == "ExampleBrand 500ml Insulated Bottle, Matte Black"
    assert exported["卖点"] == "Made with 304 stainless steel."
    assert exported["结构化属性"] == "material: 304 stainless steel"


async def test_export_rejects_unapproved_tasks_and_escapes_spreadsheet_formulas(
    client: httpx.AsyncClient,
) -> None:
    """未定稿任务不能导出; CSV 对以公式字符开头的商品文案加单引号."""
    pending = await create_task(client)
    blocked_pending = await client.get(
        f"/api/v1/listing-drafts/{pending['id']}/export", params={"format": "json"}
    )
    assert blocked_pending.status_code == 409
    assert "只有已批准" in blocked_pending.json()["detail"]

    returned = await create_task(client)
    await client.post(
        f"/api/v1/listing-drafts/{returned['id']}/review",
        json={"action": "return", "reviewer_name": "主管李", "comment": "需要修订"},
    )
    blocked_returned = await client.get(
        f"/api/v1/listing-drafts/{returned['id']}/export", params={"format": "csv"}
    )
    assert blocked_returned.status_code == 409

    formula_task = await create_task(client)
    edited = deepcopy(formula_task["draft"])
    edited["title"]["text"] = "=SUM(1,1) ExampleBrand Bottle"
    saved = await client.patch(
        f"/api/v1/listing-drafts/{formula_task['id']}",
        json={"editor_name": "运营小王", "draft": edited},
    )
    assert saved.status_code == 200
    approved = await client.post(
        f"/api/v1/listing-drafts/{formula_task['id']}/review",
        json={"action": "approve", "reviewer_name": "主管李"},
    )
    assert approved.status_code == 200
    exported = await client.get(
        f"/api/v1/listing-drafts/{formula_task['id']}/export", params={"format": "csv"}
    )
    rows = list(csv.reader(io.StringIO(exported.content.decode("utf-8-sig"))))
    row = dict(zip(rows[0], rows[1], strict=True))
    assert row["标题"] == "'=SUM(1,1) ExampleBrand Bottle"

    missing = await client.get("/api/v1/listing-drafts/not-found/export")
    assert missing.status_code == 404
    invalid = await client.get(
        f"/api/v1/listing-drafts/{pending['id']}/export", params={"format": "xlsx"}
    )
    assert invalid.status_code == 422


async def test_batch_export_preserves_requested_order_and_rejects_partial_batches(
    client: httpx.AsyncClient,
) -> None:
    """多个已批准定稿可生成一个 JSON/CSV; 混入未批准或重复任务时整批拒绝."""
    first = await create_task(client)
    second = await create_task(client)
    pending = await create_task(client)
    for task in (first, second):
        approved = await client.post(
            f"/api/v1/listing-drafts/{task['id']}/review",
            json={"action": "approve", "reviewer_name": "主管李"},
        )
        assert approved.status_code == 200

    requested_ids = [second["id"], first["id"]]
    json_response = await client.post(
        "/api/v1/listing-drafts/batch-export",
        json={"task_ids": requested_ids, "export_format": "json"},
    )
    assert json_response.status_code == 200
    assert "sellerflow-listings-" in json_response.headers["content-disposition"]
    bundle = json.loads(json_response.content)
    assert bundle["export_schema_version"] == 1
    assert bundle["item_count"] == 2
    assert [item["task_id"] for item in bundle["items"]] == requested_ids
    assert all(item["approved_version"] == 1 for item in bundle["items"])
    assert all("source" not in item and "history" not in item for item in bundle["items"])

    csv_response = await client.post(
        "/api/v1/listing-drafts/batch-export",
        json={"task_ids": requested_ids, "export_format": "csv"},
    )
    assert csv_response.status_code == 200
    assert csv_response.content.startswith(b"\xef\xbb\xbf")
    rows = list(csv.reader(io.StringIO(csv_response.content.decode("utf-8-sig"))))
    assert len(rows) == 3
    task_id_column = rows[0].index("任务ID")
    assert [rows[1][task_id_column], rows[2][task_id_column]] == requested_ids

    # 批量文件要么完整成功, 要么整批拒绝, 不能悄悄漏掉未批准任务.
    includes_pending = await client.post(
        "/api/v1/listing-drafts/batch-export",
        json={"task_ids": [first["id"], pending["id"]], "export_format": "csv"},
    )
    assert includes_pending.status_code == 409
    missing = await client.post(
        "/api/v1/listing-drafts/batch-export",
        json={"task_ids": [first["id"], "not-found"], "export_format": "json"},
    )
    assert missing.status_code == 404
    duplicate = await client.post(
        "/api/v1/listing-drafts/batch-export",
        json={"task_ids": [first["id"], first["id"]], "export_format": "json"},
    )
    assert duplicate.status_code == 422
    empty = await client.post(
        "/api/v1/listing-drafts/batch-export",
        json={"task_ids": [], "export_format": "json"},
    )
    assert empty.status_code == 422
    invalid_format = await client.post(
        "/api/v1/listing-drafts/batch-export",
        json={"task_ids": [first["id"]], "export_format": "xlsx"},
    )
    assert invalid_format.status_code == 422


async def test_batch_assignment_rolls_back_first_update_when_second_event_insert_fails(
    task_store: ReviewTaskStore,
    client: httpx.AsyncClient,
) -> None:
    """第二项审计写入故障时必须回滚整批, 第一项负责人和事件也不能残留."""
    first_response = await client.post(
        "/api/v1/listing-drafts",
        json={**SOURCE_PAYLOAD, "sku": "ROLLBACK-FIRST"},
    )
    second_response = await client.post(
        "/api/v1/listing-drafts",
        json={**SOURCE_PAYLOAD, "sku": "ROLLBACK-SECOND"},
    )
    assert first_response.status_code == 200
    assert second_response.status_code == 200
    first_id = first_response.json()["id"]
    second_id = second_response.json()["id"]
    first_before = task_store.get_task(first_id)
    second_before = task_store.get_task(second_id)

    # 只拦截第二项写入 assigned 事件, 模拟事务执行到一半时数据库故障.
    connection = sqlite3.connect(task_store.database_path)
    connection.execute(
        """
        CREATE TRIGGER fail_second_batch_assignment
        BEFORE INSERT ON listing_task_events
        WHEN NEW.task_id = (
            SELECT id FROM listing_tasks WHERE sku = 'ROLLBACK-SECOND'
        ) AND NEW.event_type = 'assigned'
        BEGIN
            SELECT RAISE(ABORT, 'simulated batch audit failure');
        END
        """
    )
    connection.commit()
    connection.close()

    request = BatchTaskAssignmentRequest(
        task_ids=[first_id, second_id],
        assignee_user_id="reviewer-rollback",
        reason="事务回滚故障注入",
    )
    with pytest.raises(sqlite3.IntegrityError, match="simulated batch audit failure"):
        task_store.assign_tasks(
            request,
            "审核员回滚测试",
            "管理员 (admin)",
            actor_user_id="admin-id",
            actor_is_admin=True,
        )

    first_after = task_store.get_task(first_id)
    second_after = task_store.get_task(second_id)
    for before, after in ((first_before, first_after), (second_before, second_after)):
        assert after.assigned_reviewer_id is None
        assert after.assigned_reviewer_name is None
        assert after.assigned_at is None
        assert after.assigned_by is None
        assert after.updated_at == before.updated_at
        assert after.history == before.history
        assert after.draft == before.draft
        assert after.current_version == before.current_version
        assert after.priority == before.priority
        assert after.status == before.status


async def test_batch_reopen_restores_returned_tasks_in_requested_order(
    client: httpx.AsyncClient,
) -> None:
    """多个退回任务可整批重开, 保持请求顺序、版本和历史并写入可信操作人."""
    first = await create_returned_task(client, "BATCH-REOPEN-FIRST", "首项退回原因")
    second = await create_returned_task(client, "BATCH-REOPEN-SECOND", "次项退回原因")
    reason = "供应商已补齐资料, 统一重新修订"

    response = await client.post(
        "/api/v1/listing-drafts/batch-reopen",
        json={
            "task_ids": [f"  {second['id']}  ", first["id"]],
            "reason": f"  {reason}  ",
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["updated_count"] == 2
    assert [item["id"] for item in body["items"]] == [second["id"], first["id"]]
    for item, before in zip(body["items"], (second, first), strict=True):
        assert item["status"] == "needs_review"
        assert item["current_version"] == before["current_version"]
        assert item["approved_version"] is None
        assert item["reviewer_name"] is None
        assert item["reviewed_at"] is None
        assert item["review_comment"] is None
        assert item["draft"] == before["draft"]
        assert len(item["history"]) == len(before["history"]) + 1
        assert [event["event_type"] for event in item["history"][-2:]] == [
            "returned",
            "reopened",
        ]
        event = item["history"][-1]
        assert event["actor"] == "当前审核人"
        assert event["version"] == before["current_version"]
        assert event["comment"] == reason

    audit = await client.get("/api/v1/audit-events", params={"event_type": "reopened"})
    assert audit.status_code == 200
    assert audit.json()["total"] == 2


async def test_batch_reopen_validates_payload_and_rejects_all_or_nothing(
    client: httpx.AsyncClient,
) -> None:
    """空值、重复、超量、未知字段返回 422, 缺失与状态冲突整批拒绝且不部分更新."""
    returned = await create_returned_task(client, "BATCH-REOPEN-VALID")
    returned_second = await create_returned_task(client, "BATCH-REOPEN-VALID-2")
    pending = await create_task(client)
    approved = await create_task(client)
    approved_response = await client.post(
        f"/api/v1/listing-drafts/{approved['id']}/review",
        json={"action": "approve", "reviewer_name": "批准审核员"},
    )
    assert approved_response.status_code == 200
    approved_detail = approved_response.json()

    invalid_payloads: list[dict[str, Any]] = [
        {"task_ids": [], "reason": "缺少任务"},
        {"task_ids": ["missing"] * 51, "reason": "超过上限"},
        {"task_ids": [returned["id"], returned["id"]], "reason": "重复任务"},
        {"task_ids": ["   "], "reason": "空白任务"},
        {"task_ids": "not-a-list", "reason": "错误类型"},
        {"task_ids": [returned["id"]], "reason": " "},
        {"task_ids": [returned["id"]], "reason": "超长原因" * 501},
        {
            "task_ids": [returned["id"]],
            "reason": "伪造操作人",
            "actor": "伪造管理员",
        },
    ]
    returned_before = task_reopen_snapshot(returned)
    for payload in invalid_payloads:
        response = await client.post("/api/v1/listing-drafts/batch-reopen", json=payload)
        assert response.status_code == 422, payload

    after_invalid = await client.get(f"/api/v1/listing-drafts/{returned['id']}")
    assert task_reopen_snapshot(after_invalid.json()) == returned_before

    first_before = task_reopen_snapshot(returned)
    missing = await client.post(
        "/api/v1/listing-drafts/batch-reopen",
        json={
            "task_ids": [returned["id"], "missing-batch-reopen-task"],
            "reason": "混入不存在任务",
        },
    )
    assert missing.status_code == 404
    first_after_missing = await client.get(f"/api/v1/listing-drafts/{returned['id']}")
    assert task_reopen_snapshot(first_after_missing.json()) == first_before

    second_before = task_reopen_snapshot(returned_second)
    pending_before = task_reopen_snapshot(pending)
    approved_before = task_reopen_snapshot(approved_detail)
    mixed_pending = await client.post(
        "/api/v1/listing-drafts/batch-reopen",
        json={
            "task_ids": [returned_second["id"], pending["id"]],
            "reason": "混入待审核任务",
        },
    )
    mixed_approved = await client.post(
        "/api/v1/listing-drafts/batch-reopen",
        json={
            "task_ids": [returned_second["id"], approved["id"]],
            "reason": "混入已批准任务",
        },
    )
    assert mixed_pending.status_code == 409
    assert mixed_approved.status_code == 409

    for task_id, expected in (
        (returned_second["id"], second_before),
        (pending["id"], pending_before),
        (approved["id"], approved_before),
    ):
        current = await client.get(f"/api/v1/listing-drafts/{task_id}")
        assert task_reopen_snapshot(current.json()) == expected


async def test_batch_reopen_rolls_back_when_second_event_insert_fails(
    task_store: ReviewTaskStore,
    client: httpx.AsyncClient,
) -> None:
    """第二项事件写入故障时必须回滚整批, 第一项状态和事件也不能残留."""
    first = await create_returned_task(client, "REOPEN-ROLLBACK-FIRST")
    second = await create_returned_task(client, "REOPEN-ROLLBACK-SECOND")
    first_before = task_store.get_task(first["id"])
    second_before = task_store.get_task(second["id"])

    connection = sqlite3.connect(task_store.database_path)
    connection.execute(
        """
        CREATE TRIGGER fail_second_batch_reopen
        BEFORE INSERT ON listing_task_events
        WHEN NEW.task_id = (
            SELECT id FROM listing_tasks WHERE sku = 'REOPEN-ROLLBACK-SECOND'
        ) AND NEW.event_type = 'reopened'
        BEGIN
            SELECT RAISE(ABORT, 'simulated batch reopen failure');
        END
        """
    )
    connection.commit()
    connection.close()

    request = BatchReopenRequest(
        task_ids=[first["id"], second["id"]],
        reason="事务回滚故障注入",
    )
    with pytest.raises(sqlite3.IntegrityError, match="simulated batch reopen failure"):
        task_store.reopen_returned_tasks(request, "审核员回滚测试")

    for task_id, before in ((first["id"], first_before), (second["id"], second_before)):
        after = task_store.get_task(task_id)
        assert after.status == before.status
        assert after.current_version == before.current_version
        assert after.approved_version == before.approved_version
        assert after.reviewer_name == before.reviewer_name
        assert after.reviewed_at == before.reviewed_at
        assert after.review_comment == before.review_comment
        assert after.updated_at == before.updated_at
        assert after.history == before.history
        assert after.draft == before.draft


async def test_batch_reopen_accepts_fifty_returned_tasks(
    client: httpx.AsyncClient,
) -> None:
    """50 项恰好达到批量上限, 响应按请求顺序返回全部重开后的任务."""
    task_ids: list[str] = []
    for index in range(50):
        returned = await create_returned_task(client, f"BATCH-REOPEN-LIMIT-{index:02d}")
        task_ids.append(returned["id"])
    requested_order = list(reversed(task_ids))

    response = await client.post(
        "/api/v1/listing-drafts/batch-reopen",
        json={"task_ids": requested_order, "reason": "批量上限边界验证"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["updated_count"] == 50
    assert [item["id"] for item in body["items"]] == requested_order
    assert all(item["status"] == "needs_review" for item in body["items"])


async def test_approved_final_can_start_a_new_linked_revision_task(
    client: httpx.AsyncClient,
) -> None:
    """已批准定稿可复制成新的待审核任务, 原任务不变并记录来源版本/原因."""
    created = await create_task(client)
    task_id = created["id"]
    pending_revision = await client.post(
        f"/api/v1/listing-drafts/{task_id}/revisions", json={"reason": "尚未批准不能修订"}
    )
    assert pending_revision.status_code == 409
    approved = await client.post(
        f"/api/v1/listing-drafts/{task_id}/review",
        json={"action": "approve", "reviewer_name": "主管李"},
    )
    assert approved.status_code == 200
    revision = await client.post(
        f"/api/v1/listing-drafts/{task_id}/revisions",
        json={"reason": "包装升级后发起下一版审核", "new_sku": "BTL-500-BLK-V2"},
    )
    assert revision.status_code == 200
    new_task = revision.json()
    assert new_task["id"] != task_id
    assert new_task["sku"] == "BTL-500-BLK-V2"
    assert new_task["status"] == "needs_review"
    assert new_task["current_version"] == 1
    assert new_task["draft"] == created["draft"]
    created_event = new_task["history"][0]
    assert created_event["event_type"] == "created"
    assert created_event["actor"] == "当前编辑人"
    assert created_event["revision_of_task_id"] == task_id
    assert created_event["revision_of_version"] == 1
    assert created_event["revision_kind"] == "approved_final"
    assert created_event["comment"] == "包装升级后发起下一版审核"
    original = await client.get(f"/api/v1/listing-drafts/{task_id}")
    assert original.json()["status"] == "approved"
    assert original.json()["current_version"] == 1
    too_short = await client.post(
        f"/api/v1/listing-drafts/{task_id}/revisions", json={"reason": " "}
    )
    assert too_short.status_code == 422


async def test_source_update_derives_linked_task_and_keeps_source_unchanged(
    client: httpx.AsyncClient,
) -> None:
    """修正商品资料会重新生成待审核任务, 继承来源属性且原任务完全不被修改."""
    created = (
        await client.post(
            "/api/v1/listing-drafts",
            json={
                **SOURCE_PAYLOAD,
                "data_source": "real_trial",
                "trial_cohort": "2026-12-资料更新试点",
            },
        )
    ).json()
    task_id = created["id"]
    before = (await client.get(f"/api/v1/listing-drafts/{task_id}")).json()
    updated_text = SOURCE_PAYLOAD["source_text"] + "\n容量: 750ml\n包装清单: 1 个保温杯"

    response = await client.post(
        f"/api/v1/listing-drafts/{task_id}/source-revisions",
        json={
            "reason": "供应商补充容量和包装信息",
            "product_name": "Insulated Bottle Pro",
            "source_text": updated_text,
            "new_sku": "BTL-750-BLK",
        },
    )

    assert response.status_code == 200
    derived = response.json()
    assert derived["id"] != task_id
    assert derived["sku"] == "BTL-750-BLK"
    assert derived["product_name"] == "Insulated Bottle Pro"
    assert derived["status"] == "needs_review"
    assert derived["current_version"] == 1
    assert derived["target_marketplace"] == "amazon_us"
    assert derived["data_source"] == "real_trial"
    assert derived["trial_cohort"] == "2026-12-资料更新试点"
    assert derived["source"] == {
        "sku": "BTL-750-BLK",
        "product_name": "Insulated Bottle Pro",
        "source_text": updated_text,
        "target_marketplace": "amazon_us",
        "data_source": "real_trial",
        "trial_cohort": "2026-12-资料更新试点",
    }
    created_event = derived["history"][0]
    assert created_event["event_type"] == "created"
    assert created_event["actor"] == "当前编辑人"
    assert created_event["revision_of_task_id"] == task_id
    assert created_event["revision_of_version"] == 1
    assert created_event["revision_kind"] == "source_update"
    assert created_event["changed_fields"] == ["product_name", "source_text", "sku"]
    assert created_event["comment"] == "供应商补充容量和包装信息"

    original = (await client.get(f"/api/v1/listing-drafts/{task_id}")).json()
    assert original == before


async def test_source_update_is_allowed_from_returned_and_approved_tasks(
    client: httpx.AsyncClient,
) -> None:
    """已退回和已批准任务都允许派生新任务, 来源任务状态和版本保持不变."""
    returned = await create_task(client)
    returned_id = returned["id"]
    returned_response = await client.post(
        f"/api/v1/listing-drafts/{returned_id}/review",
        json={"action": "return", "reviewer_name": "主管李", "comment": "资料需补充"},
    )
    assert returned_response.status_code == 200
    derived_returned = await client.post(
        f"/api/v1/listing-drafts/{returned_id}/source-revisions",
        json={
            "reason": "补充包装清单后重新生成",
            "product_name": returned["product_name"],
            "source_text": SOURCE_PAYLOAD["source_text"] + "\n包装清单: 1 个杯体",
        },
    )
    assert derived_returned.status_code == 200
    assert derived_returned.json()["sku"] == returned["sku"]
    original_returned = (await client.get(f"/api/v1/listing-drafts/{returned_id}")).json()
    assert original_returned["status"] == "returned"
    assert original_returned["current_version"] == 1

    approved = await create_task(client)
    approved_id = approved["id"]
    approved_response = await client.post(
        f"/api/v1/listing-drafts/{approved_id}/review",
        json={"action": "approve", "reviewer_name": "主管李", "comment": "核对完成"},
    )
    assert approved_response.status_code == 200
    derived_approved = await client.post(
        f"/api/v1/listing-drafts/{approved_id}/source-revisions",
        json={
            "reason": "商品名称更正后重新生成",
            "product_name": "Insulated Bottle 500ml",
            "source_text": SOURCE_PAYLOAD["source_text"],
        },
    )
    assert derived_approved.status_code == 200
    assert derived_approved.json()["product_name"] == "Insulated Bottle 500ml"
    original_approved = (await client.get(f"/api/v1/listing-drafts/{approved_id}")).json()
    assert original_approved["status"] == "approved"
    assert original_approved["approved_version"] == 1


async def test_source_update_rejects_unchanged_invalid_or_missing_task(
    client: httpx.AsyncClient,
) -> None:
    """名称和原文都未变化、字段越界或任务不存在时必须拒绝, 不创建任何任务."""
    created = await create_task(client)
    task_id = created["id"]
    unchanged = await client.post(
        f"/api/v1/listing-drafts/{task_id}/source-revisions",
        json={
            "reason": "原样复制",
            "product_name": created["product_name"],
            "source_text": SOURCE_PAYLOAD["source_text"],
            "new_sku": "ONLY-SKU-CHANGED",
        },
    )
    assert unchanged.status_code == 422
    assert "至少修改一项" in unchanged.json()["detail"]
    too_long = await client.post(
        f"/api/v1/listing-drafts/{task_id}/source-revisions",
        json={
            "reason": "原文超长",
            "product_name": "Insulated Bottle",
            "source_text": "x" * 20_001,
        },
    )
    assert too_long.status_code == 422
    blank_name = await client.post(
        f"/api/v1/listing-drafts/{task_id}/source-revisions",
        json={"reason": "空白名称", "product_name": "   ", "source_text": "新原文"},
    )
    assert blank_name.status_code == 422
    missing = await client.post(
        "/api/v1/listing-drafts/not-found/source-revisions",
        json={
            "reason": "来源任务不存在",
            "product_name": "Insulated Bottle Pro",
            "source_text": "新原文",
        },
    )
    assert missing.status_code == 404
    listed = (await client.get("/api/v1/listing-drafts")).json()
    assert listed["total"] == 1


async def test_source_update_generator_failure_leaves_no_partial_task(tmp_path: Path) -> None:
    """模型生成失败时返回 502, 不写入派生任务, 并确认传入的是更新后的资料."""

    class RecordingFailSecondGenerator(FakeGenerator):
        """记录收到的资料并在第二次生成请求时模拟模型故障."""

        def __init__(self) -> None:
            self.sources: list[ProductSource] = []

        async def generate(self, source: ProductSource) -> GeneratedListingContent:
            self.sources.append(source)
            if len(self.sources) > 1:
                raise AIProviderRequestError("模型暂时不可用")
            return await super().generate(source)

    generator = RecordingFailSecondGenerator()
    store = ReviewTaskStore(tmp_path / "source-revision-failure.db")
    app = create_app(generator=generator, task_store=store, auth_enabled=False)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as local_client:
        created = await create_task(local_client)
        failed = await local_client.post(
            f"/api/v1/listing-drafts/{created['id']}/source-revisions",
            json={
                "reason": "补充容量后重新生成",
                "product_name": "Insulated Bottle",
                "source_text": SOURCE_PAYLOAD["source_text"] + "\n容量: 750ml",
            },
        )
        assert failed.status_code == 502
        assert failed.json()["detail"] == "模型暂时不可用"
        listed = (await local_client.get("/api/v1/listing-drafts")).json()
        assert listed["total"] == 1
    assert len(generator.sources) == 2
    derived_source = generator.sources[1]
    assert derived_source.product_name == "Insulated Bottle"
    assert derived_source.source_text.endswith("容量: 750ml")
    assert derived_source.target_marketplace == "amazon_us"
    assert derived_source.data_source.value == "constructed_sample"


async def test_task_provenance_is_saved_and_real_trial_requires_explicit_cohort(
    client: httpx.AsyncClient,
) -> None:
    """真实试用必须显式批次, 内部来源不能冒充真实或夹带批次."""
    real_payload = {
        **SOURCE_PAYLOAD,
        "data_source": "real_trial",
        "trial_cohort": "2026-12-授权样品试点",
    }
    created = await client.post("/api/v1/listing-drafts", json=real_payload)
    assert created.status_code == 200
    detail = created.json()
    assert detail["data_source"] == "real_trial"
    assert detail["trial_cohort"] == "2026-12-授权样品试点"
    assert detail["source"]["data_source"] == "real_trial"

    listed = (await client.get("/api/v1/listing-drafts")).json()["items"]
    assert listed[0]["data_source"] == "real_trial"
    assert listed[0]["trial_cohort"] == "2026-12-授权样品试点"

    metrics = (await client.get("/api/v1/review-metrics/summary")).json()
    assert metrics["total_tasks"] == 1
    assert metrics["recorded_tasks_by_source"]["real_trial"] == 1

    missing_cohort = await client.post(
        "/api/v1/listing-drafts",
        json={**SOURCE_PAYLOAD, "data_source": "real_trial"},
    )
    assert missing_cohort.status_code == 422
    sample_with_cohort = await client.post(
        "/api/v1/listing-drafts",
        json={
            **SOURCE_PAYLOAD,
            "data_source": "constructed_sample",
            "trial_cohort": "伪造批次",
        },
    )
    assert sample_with_cohort.status_code == 422
    legacy = await client.post(
        "/api/v1/listing-drafts",
        json={**SOURCE_PAYLOAD, "data_source": "legacy_unclassified"},
    )
    assert legacy.status_code == 422


async def test_version_history_groups_events_and_reads_any_immutable_draft(
    client: httpx.AsyncClient,
) -> None:
    """多轮退回重开和修改后, 时间线能关联各版本并按版本读取原稿与修订稿."""
    created = await create_task(client)
    task_id = created["id"]
    edited = deepcopy(created["draft"])
    edited["title"]["text"] = "Revised ExampleBrand Bottle"
    saved_v2 = await client.patch(
        f"/api/v1/listing-drafts/{task_id}",
        json={"editor_name": "运营小王", "draft": edited},
    )
    assert saved_v2.status_code == 200
    returned = await client.post(
        f"/api/v1/listing-drafts/{task_id}/review",
        json={"action": "return", "reviewer_name": "主管李", "comment": "补充描述"},
    )
    assert returned.status_code == 200
    reopened = await client.post(
        f"/api/v1/listing-drafts/{task_id}/reopen", json={"reason": "供应商补充信息"}
    )
    assert reopened.status_code == 200
    edited_v3 = deepcopy(reopened.json()["draft"])
    edited_v3["description"]["text"] = "Final approved description after revision."
    saved_v3 = await client.patch(
        f"/api/v1/listing-drafts/{task_id}",
        json={"editor_name": "运营小李", "draft": edited_v3},
    )
    assert saved_v3.status_code == 200
    approved = await client.post(
        f"/api/v1/listing-drafts/{task_id}/review",
        json={"action": "approve", "reviewer_name": "主管李", "comment": "定稿"},
    )
    assert approved.status_code == 200

    history = await client.get(f"/api/v1/listing-drafts/{task_id}/versions")
    assert history.status_code == 200
    result = history.json()
    assert result["current_version"] == 3
    assert result["approved_version"] == 3
    assert [(item["version"], item["author_type"]) for item in result["versions"]] == [
        (1, "ai"),
        (2, "human"),
        (3, "human"),
    ]
    assert [event["event_type"] for event in result["versions"][0]["events"]] == ["created"]
    assert [event["event_type"] for event in result["versions"][1]["events"]] == [
        "draft_edited",
        "returned",
        "reopened",
    ]
    assert result["versions"][1]["events"][0]["changed_fields"] == ["title"]
    assert [event["event_type"] for event in result["versions"][2]["events"]] == [
        "draft_edited",
        "approved",
    ]

    original = await client.get(f"/api/v1/listing-drafts/{task_id}/versions/1")
    version_two = await client.get(f"/api/v1/listing-drafts/{task_id}/versions/2")
    version_three = await client.get(f"/api/v1/listing-drafts/{task_id}/versions/3")
    assert original.json()["draft"]["title"]["text"] == created["draft"]["title"]["text"]
    assert version_two.json()["draft"]["title"]["text"] == "Revised ExampleBrand Bottle"
    assert (
        version_two.json()["draft"]["description"]["text"]
        == created["draft"]["description"]["text"]
    )
    assert version_three.json()["draft"]["description"]["text"] == (
        "Final approved description after revision."
    )
    assert version_three.json()["review"]["missing_fields"] == [
        "dimensions",
        "weight",
        "package_contents",
    ]

    missing_version = await client.get(f"/api/v1/listing-drafts/{task_id}/versions/99")
    assert missing_version.status_code == 404
    invalid_version = await client.get(f"/api/v1/listing-drafts/{task_id}/versions/0")
    assert invalid_version.status_code == 422
    missing_task = await client.get("/api/v1/listing-drafts/not-found/versions")
    assert missing_task.status_code == 404


async def test_historical_version_restores_as_new_audited_draft(
    client: httpx.AsyncClient,
) -> None:
    """恢复历史文案追加新版本并重算检查, 不覆盖旧稿, 仅待审核任务可恢复."""
    created = await create_task(client)
    task_id = created["id"]
    same_version = await client.post(
        f"/api/v1/listing-drafts/{task_id}/versions/1/restore",
        json={"reason": "重复恢复当前稿"},
    )
    assert same_version.status_code == 409

    edited_v2 = deepcopy(created["draft"])
    edited_v2["title"]["text"] = "Human Revised Title"
    saved_v2 = await client.patch(
        f"/api/v1/listing-drafts/{task_id}",
        json={"editor_name": "运营小王", "draft": edited_v2},
    )
    assert saved_v2.status_code == 200
    edited_v3 = deepcopy(saved_v2.json()["draft"])
    edited_v3["description"]["text"] = "Human revised description."
    saved_v3 = await client.patch(
        f"/api/v1/listing-drafts/{task_id}",
        json={"editor_name": "运营小李", "draft": edited_v3},
    )
    assert saved_v3.status_code == 200

    too_short = await client.post(
        f"/api/v1/listing-drafts/{task_id}/versions/1/restore", json={"reason": " "}
    )
    assert too_short.status_code == 422
    restored = await client.post(
        f"/api/v1/listing-drafts/{task_id}/versions/1/restore",
        json={"reason": "恢复到未改写前的 AI 原稿重新评估"},
    )
    assert restored.status_code == 200
    detail = restored.json()
    assert detail["status"] == "needs_review"
    assert detail["current_version"] == 4
    assert detail["draft"]["title"]["text"] == created["draft"]["title"]["text"]
    assert detail["draft"]["description"]["text"] == created["draft"]["description"]["text"]
    event = detail["history"][-1]
    assert event["event_type"] == "draft_edited"
    assert event["actor"] == "当前编辑人"
    assert event["version"] == 4
    assert event["restored_from_version"] == 1
    assert event["comment"] == "恢复到未改写前的 AI 原稿重新评估"
    assert event["changed_fields"] == ["title", "description"]
    assert detail["review"]["missing_fields"] == [
        "dimensions",
        "weight",
        "package_contents",
    ]

    # 恢复只追加新版本, v2/v3 的人工内容仍按原样可读.
    old_v2 = await client.get(f"/api/v1/listing-drafts/{task_id}/versions/2")
    old_v3 = await client.get(f"/api/v1/listing-drafts/{task_id}/versions/3")
    assert old_v2.json()["draft"]["title"]["text"] == "Human Revised Title"
    assert old_v3.json()["draft"]["description"]["text"] == "Human revised description."
    versions = await client.get(f"/api/v1/listing-drafts/{task_id}/versions")
    restored_event = versions.json()["versions"][-1]["events"][0]
    assert restored_event["restored_from_version"] == 1
    audit = await client.get(
        "/api/v1/audit-events",
        params={"event_type": "draft_edited", "actor": "当前编辑人"},
    )
    assert audit.json()["items"][0]["detail"].startswith("从版本 v1 恢复")

    missing_version = await client.post(
        f"/api/v1/listing-drafts/{task_id}/versions/99/restore", json={"reason": "不存在版本"}
    )
    assert missing_version.status_code == 404
    approved = await client.post(
        f"/api/v1/listing-drafts/{task_id}/review",
        json={"action": "approve", "reviewer_name": "主管李", "comment": "恢复稿定稿"},
    )
    assert approved.status_code == 200
    after_approval = await client.post(
        f"/api/v1/listing-drafts/{task_id}/versions/1/restore", json={"reason": "定稿后恢复"}
    )
    assert after_approval.status_code == 409


async def test_created_task_can_be_listed_filtered_and_loaded(
    client: httpx.AsyncClient,
) -> None:
    """新任务应保存为待审核版本 1, 并支持列表、状态筛选和详情查询."""
    created = await create_task(client)

    assert created["status"] == "needs_review"
    assert created["current_version"] == 1
    assert created["approved_version"] is None
    assert created["original_draft"] == created["draft"]
    assert created["original_review"] == created["review"]
    assert created["history"][0]["event_type"] == "created"
    assert created["history"][0]["actor"] == "fake-model"
    assert created["review"]["missing_fields"] == ["dimensions", "weight", "package_contents"]

    list_response = await client.get("/api/v1/listing-drafts")

    assert list_response.status_code == 200
    listing = list_response.json()
    assert listing["total"] == 1
    assert listing["items"][0]["id"] == created["id"]
    assert listing["items"][0]["status"] == "needs_review"
    assert listing["items"][0]["missing_fields"] == [
        "dimensions",
        "weight",
        "package_contents",
    ]
    assert listing["items"][0]["risk_finding_count"] == 0

    filtered = await client.get("/api/v1/listing-drafts", params={"status": "approved"})
    assert filtered.status_code == 200
    assert filtered.json()["total"] == 0

    detail_response = await client.get(f"/api/v1/listing-drafts/{created['id']}")
    assert detail_response.status_code == 200
    assert detail_response.json() == created


async def test_unknown_task_returns_not_found(client: httpx.AsyncClient) -> None:
    """查询不存在的任务应返回 404 和中文错误说明."""
    response = await client.get("/api/v1/listing-drafts/not-exists")

    assert response.status_code == 404
    assert "不存在" in response.json()["detail"]


async def test_edit_creates_human_version_and_rechecks_risky_copy(
    client: httpx.AsyncClient,
) -> None:
    """人工修改应追加新版本、保留 AI 原稿, 并重新检查新出现的风险文案."""
    created = await create_task(client)
    edited_draft = deepcopy(created["draft"])
    original_title = edited_draft["title"]["text"]
    edited_draft["title"]["text"] = "Best Bottle, 100% Guaranteed"

    response = await client.patch(
        f"/api/v1/listing-drafts/{created['id']}",
        json={"editor_name": "运营小王", "draft": edited_draft},
    )

    assert response.status_code == 200
    updated = response.json()
    assert updated["current_version"] == 2
    assert updated["status"] == "needs_review"
    assert updated["draft"]["title"]["text"] == "Best Bottle, 100% Guaranteed"
    assert updated["original_draft"]["title"]["text"] == original_title
    risk_codes = {finding["code"] for finding in updated["review"]["risk_findings"]}
    assert {"absolute_superlative", "unconditional_guarantee"} <= risk_codes
    assert updated["history"][-1]["event_type"] == "draft_edited"
    assert updated["history"][-1]["actor"] == "运营小王"
    assert updated["history"][-1]["version"] == 2
    assert updated["history"][-1]["changed_fields"] == ["title"]

    detail = await client.get(f"/api/v1/listing-drafts/{created['id']}")
    assert detail.status_code == 200
    assert detail.json()["draft"]["title"]["text"] == "Best Bottle, 100% Guaranteed"


async def test_edit_rejects_unknown_fact_reference_without_new_version(
    client: httpx.AsyncClient,
) -> None:
    """人工修改稿引用不存在的 warranty 字段时, 应返回 422 且不保存新版本."""
    created = await create_task(client)
    edited_draft = deepcopy(created["draft"])
    edited_draft["description"]["source_fields"] = ["brand", "warranty"]

    response = await client.patch(
        f"/api/v1/listing-drafts/{created['id']}",
        json={"editor_name": "运营小王", "draft": edited_draft},
    )

    assert response.status_code == 422
    assert "warranty" in response.json()["detail"]
    detail = await client.get(f"/api/v1/listing-drafts/{created['id']}")
    assert detail.json()["current_version"] == 1
    assert len(detail.json()["history"]) == 1


async def test_approve_records_reviewer_final_version_and_closes_task(
    client: httpx.AsyncClient,
) -> None:
    """通过后应记录审核人、意见和定稿版本, 之后禁止继续修改或重复审核."""
    created = await create_task(client)
    edited_draft = deepcopy(created["draft"])
    edited_draft["description"]["text"] = (
        "An insulated bottle from ExampleBrand in a matte black finish."
    )
    await client.patch(
        f"/api/v1/listing-drafts/{created['id']}",
        json={"editor_name": "运营小王", "draft": edited_draft},
    )

    response = await client.post(
        f"/api/v1/listing-drafts/{created['id']}/review",
        json={
            "action": "approve",
            "reviewer_name": "主管李",
            "comment": "标题和卖点已核对无误",
        },
    )

    assert response.status_code == 200
    approved = response.json()
    assert approved["status"] == "approved"
    assert approved["approved_version"] == 2
    assert approved["current_version"] == 2
    assert approved["reviewer_name"] == "主管李"
    assert approved["review_comment"] == "标题和卖点已核对无误"
    assert approved["reviewed_at"] is not None
    assert approved["history"][-1]["event_type"] == "approved"
    assert approved["history"][-1]["actor"] == "主管李"
    assert approved["history"][-1]["version"] == 2
    assert approved["history"][-2]["changed_fields"] == ["description"]

    second_edit = await client.patch(
        f"/api/v1/listing-drafts/{created['id']}",
        json={"editor_name": "运营小王", "draft": edited_draft},
    )
    assert second_edit.status_code == 409

    second_review = await client.post(
        f"/api/v1/listing-drafts/{created['id']}/review",
        json={"action": "approve", "reviewer_name": "主管李"},
    )
    assert second_review.status_code == 409


async def test_return_requires_reason_and_records_decision(client: httpx.AsyncClient) -> None:
    """退回必须填写原因; 成功后任务关闭并保留操作记录."""
    created = await create_task(client)

    missing_reason = await client.post(
        f"/api/v1/listing-drafts/{created['id']}/review",
        json={"action": "return", "reviewer_name": "主管李", "comment": "   "},
    )
    assert missing_reason.status_code == 422

    response = await client.post(
        f"/api/v1/listing-drafts/{created['id']}/review",
        json={
            "action": "return",
            "reviewer_name": "主管李",
            "comment": "缺少包装清单, 请供应商补充后重写",
        },
    )

    assert response.status_code == 200
    returned = response.json()
    assert returned["status"] == "returned"
    assert returned["approved_version"] is None
    assert returned["reviewer_name"] == "主管李"
    assert returned["review_comment"] == "缺少包装清单, 请供应商补充后重写"
    assert returned["history"][-1]["event_type"] == "returned"
    assert returned["history"][-1]["comment"] == "缺少包装清单, 请供应商补充后重写"

    second_review = await client.post(
        f"/api/v1/listing-drafts/{created['id']}/review",
        json={"action": "approve", "reviewer_name": "主管李"},
    )
    assert second_review.status_code == 409


async def test_returned_task_can_be_reopened_revised_and_reviewed_again(
    client: httpx.AsyncClient,
) -> None:
    """退回任务可填写原因重开, 保留原退回记录, 修改后再由审核人处理."""
    created = await create_task(client)
    task_id = created["id"]
    returned = await client.post(
        f"/api/v1/listing-drafts/{task_id}/review",
        json={
            "action": "return",
            "reviewer_name": "主管李",
            "comment": "卖点需要补充包装信息",
        },
    )
    assert returned.status_code == 200

    too_short = await client.post(f"/api/v1/listing-drafts/{task_id}/reopen", json={"reason": " "})
    assert too_short.status_code == 422

    reopened = await client.post(
        f"/api/v1/listing-drafts/{task_id}/reopen",
        json={"reason": "供应商已补充包装资料, 重新修订卖点"},
    )
    assert reopened.status_code == 200
    detail = reopened.json()
    assert detail["status"] == "needs_review"
    assert detail["current_version"] == 1
    assert detail["reviewer_name"] is None
    assert detail["reviewed_at"] is None
    assert detail["review_comment"] is None
    assert [item["event_type"] for item in detail["history"]][-2:] == ["returned", "reopened"]
    assert detail["history"][-1]["comment"] == "供应商已补充包装资料, 重新修订卖点"
    assert detail["history"][-1]["actor"] == "当前审核人"

    # 已进入待审核后重复重开必须返回冲突, 防止重复事件和并发状态覆盖.
    duplicate = await client.post(
        f"/api/v1/listing-drafts/{task_id}/reopen", json={"reason": "重复重开"}
    )
    assert duplicate.status_code == 409

    edited = deepcopy(detail["draft"])
    edited["description"]["text"] = "Revised description for another review round."
    saved = await client.patch(
        f"/api/v1/listing-drafts/{task_id}",
        json={"editor_name": "运营小王", "draft": edited},
    )
    assert saved.status_code == 200
    assert saved.json()["current_version"] == 2

    approved = await client.post(
        f"/api/v1/listing-drafts/{task_id}/review",
        json={"action": "approve", "reviewer_name": "主管李", "comment": "修订完成"},
    )
    assert approved.status_code == 200
    assert approved.json()["status"] == "approved"
    assert approved.json()["approved_version"] == 2
    assert [item["event_type"] for item in approved.json()["history"]][-3:] == [
        "reopened",
        "draft_edited",
        "approved",
    ]
    audit = await client.get("/api/v1/audit-events", params={"event_type": "reopened"})
    assert audit.status_code == 200
    assert audit.json()["total"] == 1
    assert audit.json()["items"][0]["summary"] == "重新打开修订"

    approved_reopen = await client.post(
        f"/api/v1/listing-drafts/{task_id}/reopen", json={"reason": "定稿后不能重开"}
    )
    assert approved_reopen.status_code == 409


async def test_task_plan_updates_priority_due_and_writes_audit_history(
    client: httpx.AsyncClient,
) -> None:
    """新任务默认普通且无截止; 计划可修改/取消, 并记录可信操作人、旧值和新值."""
    created = await create_task(client)
    task_id = created["id"]
    assert created["priority"] == "normal"
    assert created["due_at"] is None
    assert created["is_overdue"] is False

    future = (datetime.now(UTC) + timedelta(days=30)).replace(microsecond=0)
    planned = await client.patch(
        f"/api/v1/listing-drafts/{task_id}/plan",
        json={"priority": "urgent", "due_at": future.isoformat()},
    )
    assert planned.status_code == 200
    detail = planned.json()
    assert detail["status"] == "needs_review"
    assert detail["current_version"] == 1
    assert detail["priority"] == "urgent"
    assert datetime.fromisoformat(detail["due_at"]) == future
    assert detail["is_overdue"] is False
    event = detail["history"][-1]
    assert event["event_type"] == "plan_updated"
    assert event["actor"] == "本地审核员"
    assert event["old_priority"] == "normal"
    assert event["new_priority"] == "urgent"
    assert event["old_due_at"] is None
    assert datetime.fromisoformat(event["new_due_at"]) == future
    assert "优先级: 普通 → 紧急" in event["comment"]

    moved = await client.patch(
        f"/api/v1/listing-drafts/{task_id}/plan",
        json={"due_at": (future + timedelta(hours=2)).isoformat()},
    )
    assert moved.status_code == 200
    assert moved.json()["priority"] == "urgent"
    assert datetime.fromisoformat(moved.json()["due_at"]) == future + timedelta(hours=2)

    cleared = await client.patch(f"/api/v1/listing-drafts/{task_id}/plan", json={"due_at": None})
    assert cleared.status_code == 200
    assert cleared.json()["priority"] == "urgent"
    assert cleared.json()["due_at"] is None
    assert cleared.json()["history"][-1]["new_due_at"] is None

    audit = await client.get(
        "/api/v1/audit-events", params={"event_type": "plan_updated", "limit": 100}
    )
    assert audit.status_code == 200
    plan_audits = audit.json()["items"]
    assert len(plan_audits) == 3
    assert plan_audits[0]["summary"] == "调整任务优先级与截止时间"
    assert "未设置" in plan_audits[0]["detail"]


async def test_task_plan_rejects_invalid_values_noop_and_closed_tasks(
    client: httpx.AsyncClient,
) -> None:
    """非法优先级、空计划、无时区/过去截止和已批准任务必须失败且不改变计划."""
    pending = await create_task(client)
    task_id = pending["id"]
    future = (datetime.now(UTC) + timedelta(days=2)).replace(microsecond=0)

    invalid_priority = await client.patch(
        f"/api/v1/listing-drafts/{task_id}/plan", json={"priority": "critical"}
    )
    assert invalid_priority.status_code == 422
    past = await client.patch(
        f"/api/v1/listing-drafts/{task_id}/plan",
        json={"due_at": "2000-01-01T00:00:00+00:00"},
    )
    assert past.status_code == 422
    assert "晚于当前时间" in past.json()["detail"]
    naive = await client.patch(
        f"/api/v1/listing-drafts/{task_id}/plan",
        json={"due_at": "2030-01-01T00:00:00"},
    )
    assert naive.status_code == 422
    empty = await client.patch(f"/api/v1/listing-drafts/{task_id}/plan", json={})
    assert empty.status_code == 422
    null_priority = await client.patch(
        f"/api/v1/listing-drafts/{task_id}/plan", json={"priority": None}
    )
    assert null_priority.status_code == 422
    unchanged = await client.patch(
        f"/api/v1/listing-drafts/{task_id}/plan", json={"priority": "normal"}
    )
    assert unchanged.status_code == 409
    still_default = await client.get(f"/api/v1/listing-drafts/{task_id}")
    assert still_default.json()["priority"] == "normal"
    assert still_default.json()["due_at"] is None
    assert [item["event_type"] for item in still_default.json()["history"]] == ["created"]

    returned = await client.post(
        f"/api/v1/listing-drafts/{task_id}/review",
        json={"action": "return", "reviewer_name": "主管李", "comment": "补充资料"},
    )
    assert returned.status_code == 200
    returned_plan = await client.patch(
        f"/api/v1/listing-drafts/{task_id}/plan",
        json={"priority": "high", "due_at": future.isoformat()},
    )
    assert returned_plan.status_code == 200
    assert returned_plan.json()["status"] == "returned"
    assert returned_plan.json()["priority"] == "high"

    approved_task = await create_task(client)
    approved = await client.post(
        f"/api/v1/listing-drafts/{approved_task['id']}/review",
        json={"action": "approve", "reviewer_name": "主管李"},
    )
    assert approved.status_code == 200
    rejected = await client.patch(
        f"/api/v1/listing-drafts/{approved_task['id']}/plan",
        json={"priority": "urgent"},
    )
    assert rejected.status_code == 409
    assert "待审核或已退回" in rejected.json()["detail"]


async def test_queue_filters_and_sorts_server_calculated_sla(
    client: httpx.AsyncClient,
    task_store: ReviewTaskStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """逾期由服务端 UTC 时间计算, 队列支持优先级/逾期筛选及截止时间优先排序."""
    now = [datetime(2030, 1, 1, 9, 0, tzinfo=UTC)]
    monkeypatch.setattr(task_store_module, "_utc_now", lambda: now[0])

    tasks: dict[str, dict[str, Any]] = {}
    for key, sku in (
        ("a", "SLA-URGENT"),
        ("b", "SLA-HIGH"),
        ("c", "SLA-NORMAL"),
        ("d", "SLA-LOW"),
        ("e", "SLA-UNDATED"),
    ):
        created_response = await client.post(
            "/api/v1/listing-drafts", json={**SOURCE_PAYLOAD, "sku": sku}
        )
        assert created_response.status_code == 200
        tasks[key] = created_response.json()

    plans = {
        "a": ("urgent", datetime(2030, 1, 1, 9, 20, tzinfo=UTC)),
        "b": ("high", datetime(2030, 1, 1, 9, 10, tzinfo=UTC)),
        "c": ("normal", datetime(2030, 1, 1, 11, 0, tzinfo=UTC)),
        "d": ("low", datetime(2030, 1, 1, 9, 15, tzinfo=UTC)),
        "e": ("urgent", None),
    }
    for key, (priority, due_at) in plans.items():
        payload: dict[str, object] = {"priority": priority}
        if due_at is not None:
            payload["due_at"] = due_at.isoformat()
        response = await client.patch(
            f"/api/v1/listing-drafts/{tasks[key]['id']}/plan", json=payload
        )
        assert response.status_code == 200

    before_due = await client.get(f"/api/v1/listing-drafts/{tasks['a']['id']}")
    assert before_due.json()["is_overdue"] is False
    now[0] = datetime(2030, 1, 1, 10, 30, tzinfo=UTC)

    overdue = await client.get(
        "/api/v1/listing-drafts", params={"status": "needs_review", "overdue": "true"}
    )
    assert overdue.status_code == 200
    assert {item["sku"] for item in overdue.json()["items"]} == {
        "SLA-URGENT",
        "SLA-HIGH",
        "SLA-LOW",
    }
    assert all(item["is_overdue"] is True for item in overdue.json()["items"])
    not_overdue = await client.get(
        "/api/v1/listing-drafts", params={"status": "needs_review", "overdue": "false"}
    )
    assert {item["sku"] for item in not_overdue.json()["items"]} == {
        "SLA-NORMAL",
        "SLA-UNDATED",
    }
    urgent = await client.get(
        "/api/v1/listing-drafts", params={"status": "needs_review", "priority": "urgent"}
    )
    assert {item["sku"] for item in urgent.json()["items"]} == {
        "SLA-URGENT",
        "SLA-UNDATED",
    }

    by_due = await client.get(
        "/api/v1/listing-drafts", params={"status": "needs_review", "sort": "due_asc"}
    )
    assert [item["sku"] for item in by_due.json()["items"]] == [
        "SLA-HIGH",
        "SLA-LOW",
        "SLA-URGENT",
        "SLA-NORMAL",
        "SLA-UNDATED",
    ]
    by_priority = await client.get(
        "/api/v1/listing-drafts",
        params={"status": "needs_review", "sort": "priority_desc"},
    )
    priorities = [item["priority"] for item in by_priority.json()["items"]]
    assert priorities == ["urgent", "urgent", "high", "normal", "low"]

    detail = await client.get(f"/api/v1/listing-drafts/{tasks['a']['id']}")
    assert detail.json()["status"] == "needs_review"
    assert detail.json()["is_overdue"] is True

    returned = await client.post(
        f"/api/v1/listing-drafts/{tasks['c']['id']}/review",
        json={"action": "return", "reviewer_name": "主管李", "comment": "资料待补充"},
    )
    assert returned.status_code == 200
    now[0] = datetime(2030, 1, 1, 12, 0, tzinfo=UTC)
    returned_detail = await client.get(f"/api/v1/listing-drafts/{tasks['c']['id']}")
    assert returned_detail.json()["status"] == "returned"
    assert returned_detail.json()["is_overdue"] is True

    approved = await client.post(
        f"/api/v1/listing-drafts/{tasks['a']['id']}/review",
        json={"action": "approve", "reviewer_name": "主管李"},
    )
    assert approved.status_code == 200
    assert approved.json()["is_overdue"] is False


async def test_personal_work_counts_and_prioritizes_overdue_and_urgent_tasks(
    client: httpx.AsyncClient,
    task_store: ReviewTaskStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """个人待办返回优先级、截止时间与逾期待办数, 并先显示逾期再显示紧急任务."""
    now = [datetime(2030, 1, 1, 9, 0, tzinfo=UTC)]
    monkeypatch.setattr(task_store_module, "_utc_now", lambda: now[0])
    urgent = (await create_task(client))["id"]
    overdue_low = (await create_task(client))["id"]
    urgent_undated = (await create_task(client))["id"]
    for task_id, payload in (
        (
            urgent,
            {"priority": "urgent", "due_at": "2030-01-01T09:20:00+00:00"},
        ),
        (
            overdue_low,
            {"priority": "low", "due_at": "2030-01-01T09:10:00+00:00"},
        ),
        (urgent_undated, {"priority": "urgent", "due_at": None}),
    ):
        assert (
            await client.patch(f"/api/v1/listing-drafts/{task_id}/plan", json=payload)
        ).status_code == 200
        task_store.assign_task(task_id, "user-reviewer", "审核员", "管理员")

    now[0] = datetime(2030, 1, 1, 9, 30, tzinfo=UTC)
    work = task_store.get_personal_work("user-reviewer")

    assert work.overdue_tasks == 2
    assert work.urgent_tasks == 2
    # 两个逾期任务在前; 逾期且紧急的任务优先级最高, 其后才是未逾期的 urgent.
    assert [item.task_id for item in work.assigned_tasks] == [
        urgent,
        overdue_low,
        urgent_undated,
    ]
    assert work.assigned_tasks[0].is_overdue is True
    assert work.assigned_tasks[0].priority.value == "urgent"
    assert work.assigned_tasks[0].due_at == datetime(2030, 1, 1, 9, 20, tzinfo=UTC)


async def test_list_supports_status_filter_and_pagination(client: httpx.AsyncClient) -> None:
    """审核列表应按状态筛选、按分页参数返回, 并统计真实总数."""
    first = await create_task(client)
    second = await create_task(client)
    third = await create_task(client)
    await client.post(
        f"/api/v1/listing-drafts/{first['id']}/review",
        json={"action": "approve", "reviewer_name": "主管李"},
    )
    await client.post(
        f"/api/v1/listing-drafts/{second['id']}/review",
        json={"action": "return", "reviewer_name": "主管李", "comment": "资料不完整"},
    )

    approved = await client.get("/api/v1/listing-drafts", params={"status": "approved"})
    returned = await client.get("/api/v1/listing-drafts", params={"status": "returned"})
    pending = await client.get("/api/v1/listing-drafts", params={"status": "needs_review"})
    paged = await client.get("/api/v1/listing-drafts", params={"limit": 1, "offset": 1})

    assert approved.status_code == 200
    assert approved.json()["total"] == 1
    assert approved.json()["items"][0]["id"] == first["id"]
    assert returned.json()["total"] == 1
    assert returned.json()["items"][0]["id"] == second["id"]
    assert pending.json()["total"] == 1
    assert pending.json()["items"][0]["id"] == third["id"]
    assert paged.json()["total"] == 3
    assert paged.json()["limit"] == 1
    assert paged.json()["offset"] == 1
    assert len(paged.json()["items"]) == 1


async def test_list_supports_combined_queue_search_filters_sort_and_pagination(
    tmp_path: Path,
) -> None:
    """队列可组合搜索、来源、风险、缺失和排序, 分页总数使用过滤后的结果."""

    class QueueGenerator:
        """按 SKU 返回完整或缺失事实, 并给目标任务添加一个风险文案."""

        @property
        def model_name(self) -> str:
            """返回队列测试使用的固定模型名."""
            return "queue-model"

        async def generate(self, source: ProductSource) -> GeneratedListingContent:
            """为不同测试任务生成可区分的检查结果."""
            content = make_content()
            if not source.sku.startswith("MISSING"):
                content.facts.extend(
                    [
                        ListingFact(field="dimensions", value="10x5cm", evidence="尺寸: 10x5cm"),
                        ListingFact(field="weight", value="300g", evidence="重量: 300g"),
                        ListingFact(
                            field="package_contents",
                            value="bottle and manual",
                            evidence="包装清单: bottle and manual",
                        ),
                    ]
                )
            if source.sku == "ALPHA-RISK":
                content.draft.title.text = "Best Alpha Bottle"
            return content

    full_source = {
        **SOURCE_PAYLOAD,
        "source_text": (
            SOURCE_PAYLOAD["source_text"]
            + "\n尺寸: 10x5cm\n重量: 300g\n包装清单: bottle and manual"
        ),
    }
    app = create_app(
        generator=QueueGenerator(),
        task_store=ReviewTaskStore(tmp_path / "queue-search.db"),
        auth_enabled=False,
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as queue_client:
        for sku, name, source, extra in (
            ("ALPHA-RISK", "Alpha Travel Bottle", "test", {}),
            ("ALPHA-SAFE", "alpha safe bottle", "constructed_sample", {}),
            (
                "BETA-COLD",
                "Beta Backpack",
                "real_trial",
                {"trial_cohort": "2026-12-队列试点"},
            ),
            ("MISSING-GAMMA", "Gamma Partial Bottle", "constructed_sample", {}),
        ):
            created = await queue_client.post(
                "/api/v1/listing-drafts",
                json={
                    **full_source,
                    "sku": sku,
                    "product_name": name,
                    "data_source": source,
                    **extra,
                },
            )
            assert created.status_code == 200

        combined = await queue_client.get(
            "/api/v1/listing-drafts",
            params={
                "q": "ALPHA",
                "data_source": "test",
                "has_risk": "true",
                "has_missing_fields": "false",
            },
        )
        assert combined.status_code == 200
        assert combined.json()["total"] == 1
        assert combined.json()["items"][0]["sku"] == "ALPHA-RISK"

        safe_only = await queue_client.get(
            "/api/v1/listing-drafts", params={"q": "alpha", "has_risk": "false"}
        )
        assert [item["sku"] for item in safe_only.json()["items"]] == ["ALPHA-SAFE"]

        missing = await queue_client.get(
            "/api/v1/listing-drafts", params={"has_missing_fields": "true"}
        )
        assert missing.json()["total"] == 1
        assert missing.json()["items"][0]["sku"] == "MISSING-GAMMA"

        no_missing = await queue_client.get(
            "/api/v1/listing-drafts", params={"has_missing_fields": "false"}
        )
        assert no_missing.json()["total"] == 3

        risk_first = await queue_client.get("/api/v1/listing-drafts", params={"sort": "risk_desc"})
        assert risk_first.json()["items"][0]["sku"] == "ALPHA-RISK"
        missing_first = await queue_client.get(
            "/api/v1/listing-drafts", params={"sort": "missing_desc"}
        )
        assert missing_first.json()["items"][0]["sku"] == "MISSING-GAMMA"

        page = await queue_client.get(
            "/api/v1/listing-drafts",
            params={"has_missing_fields": "false", "limit": 1, "offset": 1},
        )
        assert page.json()["total"] == 3
        assert len(page.json()["items"]) == 1

        invalid_source = await queue_client.get(
            "/api/v1/listing-drafts", params={"data_source": "unknown"}
        )
        assert invalid_source.status_code == 422
        query_too_long = await queue_client.get("/api/v1/listing-drafts", params={"q": "x" * 201})
        assert query_too_long.status_code == 422


async def test_saved_task_survives_new_store_instance(
    client: httpx.AsyncClient, task_store: ReviewTaskStore
) -> None:
    """任务写入文件数据库后, 新建存储实例仍能读取同一份草稿和操作历史."""
    created = await create_task(client)

    reloaded = ReviewTaskStore(task_store.database_path).get_task(created["id"])

    assert reloaded.id == created["id"]
    assert reloaded.current_version == 1
    assert reloaded.draft.title.text == created["draft"]["title"]["text"]
    assert len(reloaded.history) == 1


async def test_blocking_rule_requires_recorded_resolution_before_approval(tmp_path: Path) -> None:
    """健康宣称阻断通过, 记录理由后才解除; 警告级缺失字段不阻断正常审核."""
    base = make_content()
    risky_draft = base.draft.model_copy(
        update={
            "title": GroundedText(
                text="FDA approved ExampleBrand Bottle",
                source_fields=["brand"],
            )
        }
    )

    class BlockingGenerator:
        """返回含医疗宣称的固定草稿, 用于验证阻断门禁."""

        @property
        def model_name(self) -> str:
            """返回固定模型名."""
            return "blocking-model"

        async def generate(self, source: ProductSource) -> GeneratedListingContent:
            """忽略资料并返回带风险标题的草稿."""
            del source
            return GeneratedListingContent(facts=base.facts, draft=risky_draft)

    app = create_app(
        generator=BlockingGenerator(),
        task_store=ReviewTaskStore(tmp_path / "rules.db"),
        auth_enabled=False,
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        created = (await client.post("/api/v1/listing-drafts", json=SOURCE_PAYLOAD)).json()
        issue = next(item for item in created["review"]["issues"] if item["severity"] == "blocking")

        blocked = await client.post(
            f"/api/v1/listing-drafts/{created['id']}/review",
            json={"action": "approve", "reviewer_name": "主管"},
        )
        assert blocked.status_code == 409
        assert "阻断问题" in blocked.json()["detail"]

        bad_issue = await client.put(
            f"/api/v1/listing-drafts/{created['id']}/issues/missing%3Anot-present",
            json={"decision": "accepted_risk", "reason": "测试不存在问题"},
        )
        assert bad_issue.status_code == 409

        resolved = await client.put(
            f"/api/v1/listing-drafts/{created['id']}/issues/{issue['id']}",
            json={"decision": "accepted_risk", "reason": "已取得合规团队书面确认"},
        )
        assert resolved.status_code == 200
        assert resolved.json()["issue_resolutions"][0]["actor"] == "当前审核人"
        approved = await client.post(
            f"/api/v1/listing-drafts/{created['id']}/review",
            json={"action": "approve", "reviewer_name": "主管"},
        )
        assert approved.status_code == 200


async def test_closed_task_keeps_rule_accuracy_feedback_and_missed_issue_reports(
    client: httpx.AsyncClient,
) -> None:
    """已通过任务仍可补充误报、有效问题和漏报, 指标只采用每条问题的最新判断."""
    created = await create_task(client)
    task_id = created["id"]
    issue_id = created["review"]["issues"][0]["id"]
    approved = await client.post(
        f"/api/v1/listing-drafts/{task_id}/review",
        json={"action": "approve", "reviewer_name": "主管", "comment": "试用通过"},
    )
    assert approved.status_code == 200

    first = await client.post(
        f"/api/v1/listing-drafts/{task_id}/feedback/issues",
        json={
            "issue_id": issue_id,
            "classification": "false_positive",
            "note": "复核后认为该警告不适用于当前商品",
        },
    )
    assert first.status_code == 200
    assert first.json()["issue_accuracy_feedback"][0]["actor"] == "当前审核人"
    first_metrics = (
        await client.get("/api/v1/review-metrics/summary", params={"scope": "internal"})
    ).json()
    assert first_metrics["false_positive_issues"] == 1
    assert first_metrics["false_positive_rate"] == 1.0

    second = await client.post(
        f"/api/v1/listing-drafts/{task_id}/feedback/issues",
        json={
            "issue_id": issue_id,
            "classification": "confirmed",
            "note": "回看原始资料后确认包装清单确实缺失",
        },
    )
    assert second.status_code == 200
    # 新判断不覆盖旧记录, 但指标只计算最后一条, 避免同一条问题被重复计数.
    assert len(second.json()["issue_accuracy_feedback"]) == 2

    missed = await client.post(
        f"/api/v1/listing-drafts/{task_id}/feedback/missed",
        json={
            "category": "risk_claim",
            "section": "attributes",
            "excerpt": "food-grade material",
            "note": "供应商只有口头声明, 缺少书面检测材料却写入属性",
        },
    )
    assert missed.status_code == 200
    report = missed.json()["missed_issue_reports"][0]
    assert report["version"] == 1
    assert report["actor"] == "当前审核人"

    bad_issue = await client.post(
        f"/api/v1/listing-drafts/{task_id}/feedback/issues",
        json={
            "issue_id": "missing:not-present",
            "classification": "confirmed",
            "note": "不存在的当前问题",
        },
    )
    assert bad_issue.status_code == 409

    metrics = (
        await client.get("/api/v1/review-metrics/summary", params={"scope": "internal"})
    ).json()
    assert metrics["issue_classifications"] == 1
    assert metrics["confirmed_issues"] == 1
    assert metrics["false_positive_issues"] == 0
    assert metrics["false_positive_rate"] == 0.0
    assert metrics["missed_issue_reports"] == 1
    assert metrics["tasks_with_missed_issues"] == 1

    # 未显式声明的任务按构造样例保存, 默认真实试用指标必须保持零样本.
    real_metrics = (await client.get("/api/v1/review-metrics/summary")).json()
    assert real_metrics["scope"] == "real_trial"
    assert real_metrics["total_tasks"] == 0
    assert real_metrics["missed_issue_reports"] == 0
    assert real_metrics["recorded_tasks_by_source"]["constructed_sample"] == 1


async def test_rule_feedback_queue_triages_without_rewriting_original_feedback(
    client: httpx.AsyncClient,
) -> None:
    """跨任务队列可处置有效/误报判断和漏报, 原反馈与较早处置都保持不可变."""
    created = await create_task(client)
    task_id = created["id"]
    issue_id = created["review"]["issues"][0]["id"]
    issue_feedback = await client.post(
        f"/api/v1/listing-drafts/{task_id}/feedback/issues",
        json={
            "issue_id": issue_id,
            "classification": "false_positive",
            "note": "该措辞在当前商品语境中只是普通规格说明",
        },
    )
    assert issue_feedback.status_code == 200
    missed = await client.post(
        f"/api/v1/listing-drafts/{task_id}/feedback/missed",
        json={
            "category": "risk_claim",
            "section": "description",
            "excerpt": "waterproof forever",
            "note": "绝对化防水承诺没有被现有规则发现",
        },
    )
    assert missed.status_code == 200

    opened = await client.get("/api/v1/rule-feedback")
    assert opened.status_code == 200
    opened_body = opened.json()
    assert opened_body["total"] == 2
    assert opened_body["open_count"] == 2
    assert opened_body["triaged_count"] == 0
    assert {item["feedback_kind"] for item in opened_body["items"]} == {
        "issue_accuracy",
        "missed_issue",
    }
    by_kind = {item["feedback_kind"]: item for item in opened_body["items"]}

    issue_item = by_kind["issue_accuracy"]
    accepted = await client.post(
        f"/api/v1/rule-feedback/issue_accuracy/{issue_item['feedback_id']}/dispositions",
        json={"decision": "accepted", "note": "纳入误报规则复核并补充上下文样例"},
    )
    assert accepted.status_code == 200
    assert accepted.json()["latest_disposition"]["decision"] == "accepted"
    assert accepted.json()["latest_disposition"]["actor"] == "当前管理员"
    missed_item = by_kind["missed_issue"]
    rejected = await client.post(
        f"/api/v1/rule-feedback/missed_issue/{missed_item['feedback_id']}/dispositions",
        json={"decision": "rejected", "note": "当前证据不足, 暂不形成通用规则"},
    )
    assert rejected.status_code == 200

    still_open = (await client.get("/api/v1/rule-feedback")).json()
    assert still_open["total"] == 0
    assert still_open["open_count"] == 0
    assert still_open["triaged_count"] == 2
    triaged = (await client.get("/api/v1/rule-feedback", params={"status": "triaged"})).json()
    assert triaged["total"] == 2
    assert all(item["latest_disposition"] is not None for item in triaged["items"])

    # 任务详情同步显示处置结果, 原始反馈内容没有被更新或覆盖.
    detail = (await client.get(f"/api/v1/listing-drafts/{task_id}")).json()
    assert detail["issue_accuracy_feedback"][0]["note"] == "该措辞在当前商品语境中只是普通规格说明"
    assert detail["issue_accuracy_feedback"][0]["latest_disposition"]["decision"] == "accepted"
    assert detail["missed_issue_reports"][0]["latest_disposition"]["decision"] == "rejected"

    # 改判追加新记录, 队列仍只有同一线索, 统一审计保留两次管理员决定.
    changed = await client.post(
        f"/api/v1/rule-feedback/issue_accuracy/{issue_item['feedback_id']}/dispositions",
        json={"decision": "rejected", "note": "补充资料后确认该措辞属于真实风险"},
    )
    assert changed.status_code == 200
    assert changed.json()["latest_disposition"]["decision"] == "rejected"
    all_items = (await client.get("/api/v1/rule-feedback", params={"status": "all"})).json()
    assert all_items["total"] == 2
    audit = (
        await client.get("/api/v1/audit-events", params={"event_type": "rule_feedback_triaged"})
    ).json()
    assert audit["total"] == 3
    assert {event["summary"] for event in audit["items"]} == {
        "规则反馈纳入评估",
        "规则反馈不纳入调整",
    }
    assert all(event["listing_task_id"] == task_id for event in audit["items"])

    missing = await client.post(
        "/api/v1/rule-feedback/missed_issue/999999/dispositions",
        json={"decision": "accepted", "note": "不存在的反馈不能处置"},
    )
    assert missing.status_code == 404
    too_short = await client.post(
        f"/api/v1/rule-feedback/issue_accuracy/{issue_item['feedback_id']}/dispositions",
        json={"decision": "accepted", "note": "短"},
    )
    assert too_short.status_code == 422
