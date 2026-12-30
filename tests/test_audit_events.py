"""跨领域审计中心测试: 真实持久化事件统一检索, 筛选, 分页与安全导出."""

import csv
import io
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from sellerflow.audit.export import build_audit_csv
from sellerflow.audit.models import AuditDomain, AuditEvent
from sellerflow.execution.sandbox import SandboxPlatformAdapter
from sellerflow.execution.store import ExecutionStore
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

SOURCE = {
    "sku": "AUDIT-BTL-001",
    "product_name": "审计测试保温杯",
    "target_marketplace": "amazon_us",
    "source_text": "品牌: ExampleBrand\n材质: 304 stainless steel",
}


class FakeGenerator:
    """返回可通过依据核验的固定草稿, 让审计测试不访问真实模型."""

    @property
    def model_name(self) -> str:
        """返回稳定的模拟模型名称."""
        return "audit-fake-model"

    async def generate(self, source: ProductSource) -> GeneratedListingContent:
        """忽略输入并生成与商品原文一致的事实和英文草稿."""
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


def build_app(tmp_path: Path) -> Any:
    """构造共享同一临时 SQLite 文件的完整应用."""
    database = tmp_path / "audit-test.db"
    return create_app(
        generator=FakeGenerator(),
        task_store=ReviewTaskStore(database),
        execution_store=ExecutionStore(database),
        platform_adapter=SandboxPlatformAdapter(),
        auth_enabled=False,
    )


async def request(
    app: Any,
    method: str,
    path: str,
    json: dict[str, Any] | None = None,
    params: dict[str, str | int] | None = None,
) -> httpx.Response:
    """通过内存 ASGI 客户端发送请求并返回完整响应."""
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        return await client.request(method, path, json=json, params=params)


async def create_audit_trail(app: Any) -> str:
    """通过真实业务接口生成审核、执行、库存三类事件, 返回执行编号."""
    created = await request(app, "POST", "/api/v1/listing-drafts", SOURCE)
    assert created.status_code == 200
    task_id = str(created.json()["id"])
    draft = dict(created.json()["draft"])
    draft["title"] = {
        "text": "ExampleBrand Updated Stainless Steel Bottle",
        "source_fields": ["brand", "material"],
    }
    edited = await request(
        app,
        "PATCH",
        f"/api/v1/listing-drafts/{task_id}",
        {"editor_name": "运营小王", "draft": draft},
    )
    assert edited.status_code == 200
    approved = await request(
        app,
        "POST",
        f"/api/v1/listing-drafts/{task_id}/review",
        {"action": "approve", "reviewer_name": "审核主管", "comment": "资料完整, 同意定稿"},
    )
    assert approved.status_code == 200
    submitted = await request(
        app,
        "POST",
        "/api/v1/executions/listings",
        {
            "listing_task_id": task_id,
            "platform": "sandbox",
            "idempotency_key": "audit-submit",
            "actor": "运营小王",
        },
    )
    assert submitted.status_code == 200
    execution_id = str(submitted.json()["id"])
    depleted = await request(
        app,
        "POST",
        f"/api/v1/executions/{execution_id}/inventory",
        {"quantity": 0, "idempotency_key": "audit-stock-zero", "actor": "ERP同步"},
    )
    assert depleted.status_code == 200
    return execution_id


async def test_unified_audit_lists_real_events_without_duplicate_inventory_copy(
    tmp_path: Path,
) -> None:
    """统一接口按时间合并三类真实事件, 库存上报只进入库存域且分页总数正确."""
    app = build_app(tmp_path)
    await create_audit_trail(app)

    response = await request(app, "GET", "/api/v1/audit-events", params={"limit": 100})

    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 9
    counts = Counter(item["domain"] for item in payload["items"])
    assert counts == {"review": 3, "execution": 4, "inventory": 1, "rules": 1}
    assert not any(
        item["domain"] == "execution" and item["event_type"] == "inventory_reported"
        for item in payload["items"]
    )
    inventory = next(item for item in payload["items"] if item["domain"] == "inventory")
    assert inventory["summary"] == "上报库存"
    assert inventory["detail"] == "库存数量: 0"
    assert inventory["quantity"] == 0
    assert inventory["actor"] == "ERP同步"
    times = [datetime.fromisoformat(item["occurred_at"]) for item in payload["items"]]
    assert times == sorted(times, reverse=True)

    second_page = await request(
        app, "GET", "/api/v1/audit-events", params={"limit": 2, "offset": 2}
    )
    assert second_page.status_code == 200
    assert second_page.json()["total"] == 9
    assert len(second_page.json()["items"]) == 2
    assert second_page.json()["offset"] == 2


async def test_audit_filters_actor_event_type_keyword_and_time(tmp_path: Path) -> None:
    """领域、事件、操作人和关键词筛选只返回匹配记录, LIKE 通配符按普通字符处理."""
    app = build_app(tmp_path)
    await create_audit_trail(app)

    inventory = await request(app, "GET", "/api/v1/audit-events", params={"domain": "inventory"})
    paused = await request(
        app,
        "GET",
        "/api/v1/audit-events",
        params={"event_type": "pause_confirmed"},
    )
    actor = await request(app, "GET", "/api/v1/audit-events", params={"actor": "审核主管"})
    keyword = await request(app, "GET", "/api/v1/audit-events", params={"q": "商品标题"})
    wildcard = await request(app, "GET", "/api/v1/audit-events", params={"q": "%"})

    assert inventory.json()["total"] == 1
    assert paused.json()["total"] == 1
    assert paused.json()["items"][0]["summary"] == "商品暂停已确认"
    assert actor.json()["total"] == 1
    assert actor.json()["items"][0]["event_type"] == "approved"
    assert keyword.json()["total"] == 1
    assert keyword.json()["items"][0]["detail"] == "修改字段: 商品标题"
    assert wildcard.json()["total"] == 0

    all_events = await request(app, "GET", "/api/v1/audit-events", params={"limit": 100})
    newest = datetime.fromisoformat(all_events.json()["items"][0]["occurred_at"])
    since_newest = await request(
        app,
        "GET",
        "/api/v1/audit-events",
        params={"occurred_from": newest.isoformat(), "limit": 100},
    )
    assert since_newest.status_code == 200
    assert 1 <= since_newest.json()["total"] <= 9


async def test_audit_rejects_invalid_filter_and_exports_filtered_csv(tmp_path: Path) -> None:
    """无效时间范围返回中文 422; CSV 导出遵循当前筛选并携带 UTF-8 BOM."""
    app = build_app(tmp_path)
    await create_audit_trail(app)

    invalid = await request(
        app,
        "GET",
        "/api/v1/audit-events",
        params={
            "occurred_from": "2026-12-30T12:00:00+00:00",
            "occurred_to": "2026-12-30T11:00:00+00:00",
        },
    )
    exported = await request(
        app,
        "GET",
        "/api/v1/audit-events/export",
        params={"domain": "inventory"},
    )

    assert invalid.status_code == 422
    assert "开始时间不能晚于结束时间" in invalid.json()["detail"]
    assert exported.status_code == 200
    assert exported.headers["content-type"].startswith("text/csv")
    assert exported.headers["content-disposition"].startswith("attachment; filename=")
    assert exported.content.startswith(b"\xef\xbb\xbf")
    rows = list(csv.reader(io.StringIO(exported.content.decode("utf-8-sig"))))
    assert rows[0][1] == "领域代码"
    assert len(rows) == 2
    assert rows[1][1:5] == ["inventory", "库存", "inventory_reported", "上报库存"]
    assert rows[1][13] == "0"


async def test_empty_database_only_returns_initial_rule_baseline(tmp_path: Path) -> None:
    """全新数据库只显示明确初始化的规则基线, 不伪造审核、执行或库存业务事件."""
    app = build_app(tmp_path)

    response = await request(app, "GET", "/api/v1/audit-events")

    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 1
    assert payload["items"][0]["domain"] == "rules"
    assert payload["items"][0]["event_type"] == "rule_initialized"


def test_csv_export_neutralizes_spreadsheet_formulas() -> None:
    """操作人、详情和资源名以公式字符开头时, 导出单元格前加单引号防止表格执行."""
    event = AuditEvent(
        id="inventory:1",
        domain=AuditDomain.INVENTORY,
        event_type="inventory_reported",
        actor="=1+1",
        occurred_at=datetime(2026, 12, 30, 12, 0, tzinfo=UTC),
        resource_type="platform_execution",
        resource_id="execution-1",
        listing_task_id="task-1",
        resource_name="@SUM(A1:A2)",
        sku="SKU-1",
        quantity=8,
        summary="上报库存",
        detail="+cmd|' /C calc'!A0",
    )

    rows = list(csv.reader(io.StringIO(build_audit_csv([event]).decode("utf-8-sig"))))

    assert rows[1][5] == "'=1+1"
    assert rows[1][10] == "'@SUM(A1:A2)"
    assert rows[1][14] == "'+cmd|' /C calc'!A0"
