"""库存同步适配器边界、运行闭环、权限、幂等和统一审计测试."""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import httpx
import pytest

from sellerflow.auth.models import Role
from sellerflow.auth.store import AuthStore
from sellerflow.execution.models import (
    InventoryBatchRequest,
    InventoryBatchResponse,
)
from sellerflow.execution.sandbox import SandboxPlatformAdapter
from sellerflow.execution.service import PlatformExecutionService
from sellerflow.execution.store import ExecutionStore
from sellerflow.inventory_sync.models import InventorySourceItem, InventorySyncRunStatus
from sellerflow.inventory_sync.source import InventorySourceAdapter
from sellerflow.inventory_sync.store import InventorySyncStore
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

SOURCE: dict[str, Any] = {
    "sku": "M3-SYNC-001",
    "product_name": "库存同步测试保温杯",
    "target_marketplace": "amazon_us",
    "source_text": "品牌: ExampleBrand\n材质: 304 stainless steel",
}


class FakeGenerator:
    """返回固定且可核验的英文草稿, 让库存同步测试不访问真实模型."""

    @property
    def model_name(self) -> str:
        """返回稳定的模拟模型名称."""
        return "inventory-sync-fake-model"

    async def generate(self, source: ProductSource) -> GeneratedListingContent:
        """忽略来源细节并生成与测试原文一致的事实和草稿."""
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
                    text="ExampleBrand Stainless Steel Bottle",
                    source_fields=["brand"],
                ),
                key_points=[
                    GroundedText(
                        text="Made with 304 stainless steel.",
                        source_fields=["material"],
                    )
                ],
                description=GroundedText(
                    text="A stainless steel bottle.",
                    source_fields=["material"],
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


class StaticInventoryAdapter:
    """每次返回同一库存快照并记录调用次数, 用于验证幂等与异常路径."""

    def __init__(
        self,
        snapshot: Sequence[InventorySourceItem],
        *,
        calls: list[str] | None = None,
    ) -> None:
        self._snapshot = list(snapshot)
        self.calls = calls if calls is not None else []

    async def fetch_inventory(self, *, sync_run_id: str) -> list[InventorySourceItem]:
        """记录本次运行编号并返回快照副本, 不保留任何外部凭据."""
        self.calls.append(sync_run_id)
        return list(self._snapshot)


class SequenceInventoryAdapter:
    """按运行顺序返回不同快照, 用于验证库存归零与补货的连续闭环."""

    def __init__(self, snapshots: Sequence[Sequence[InventorySourceItem]]) -> None:
        self._snapshots = [list(snapshot) for snapshot in snapshots]
        self.calls: list[str] = []

    async def fetch_inventory(self, *, sync_run_id: str) -> list[InventorySourceItem]:
        """取出当前快照; 多余调用继续使用最后一个快照以便定位意外重放."""
        index = min(len(self.calls), len(self._snapshots) - 1)
        self.calls.append(sync_run_id)
        if not self._snapshots:
            return []
        return list(self._snapshots[index])


class RaisingInventoryAdapter:
    """模拟包含数据库地址和授权令牌的外部适配器异常."""

    def __init__(self, error: Exception) -> None:
        self._error = error
        self.calls: list[str] = []

    async def fetch_inventory(self, *, sync_run_id: str) -> list[InventorySourceItem]:
        """记录调用后抛出原始异常, 让服务层负责阻断敏感内容扩散."""
        self.calls.append(sync_run_id)
        raise self._error


class InvalidReturnInventoryAdapter:
    """返回不符合快照协议的对象, 验证适配器边界会安全失败而不是抛出 500."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    async def fetch_inventory(self, *, sync_run_id: str) -> Any:
        """记录调用并返回字符串, 字符串虽然是序列但不能作为库存条目集合."""
        self.calls.append(sync_run_id)
        return "not-a-snapshot"


def build_app(
    database: Path,
    inventory_adapter: InventorySourceAdapter | None = None,
    *,
    auth_enabled: bool = False,
    platform_adapter: SandboxPlatformAdapter | None = None,
) -> Any:
    """构造共享临时数据库的完整后端, 可显式注入库存源和平台适配器."""
    return create_app(
        generator=FakeGenerator(),
        task_store=ReviewTaskStore(database),
        execution_store=ExecutionStore(database),
        platform_adapter=platform_adapter or SandboxPlatformAdapter(),
        auth_enabled=auth_enabled,
        inventory_source_adapter=inventory_adapter,
    )


async def request(
    app: Any,
    method: str,
    path: str,
    json: dict[str, Any] | None = None,
    params: dict[str, str | int] | None = None,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    """通过内存 ASGI 客户端发送单次请求并返回完整响应."""
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        return await client.request(
            method,
            path,
            json=json,
            params=params,
            headers=headers,
        )


def sync_payload(
    idempotency_key: str,
    *,
    source: str = "erp-main",
    actor: str = "库存运营",
) -> dict[str, str]:
    """构造合法的同步请求, 测试可按需覆盖单个字段验证边界."""
    return {
        "idempotency_key": idempotency_key,
        "source": source,
        "actor": actor,
    }


def retry_payload(
    idempotency_key: str,
    *,
    actor: str = "库存运营",
    reason: str = "库存快照源数据已修复",
) -> dict[str, str]:
    """构造合法的受控重试请求, 测试可按需覆盖单字段验证输入边界."""
    return {
        "idempotency_key": idempotency_key,
        "actor": actor,
        "reason": reason,
    }


async def create_active_execution(
    app: Any,
    *,
    sku: str,
    suffix: str,
) -> str:
    """生成、批准并提交一条 sandbox 执行任务, 返回可被库存规则挑选的执行编号."""
    source = {
        **SOURCE,
        "sku": sku,
        "product_name": f"库存测试商品 {suffix}",
    }
    created = await request(app, "POST", "/api/v1/listing-drafts", source)
    assert created.status_code == 200
    task_id = str(created.json()["id"])
    approved = await request(
        app,
        "POST",
        f"/api/v1/listing-drafts/{task_id}/review",
        {"action": "approve", "reviewer_name": "库存测试审核员"},
    )
    assert approved.status_code == 200
    submitted = await request(
        app,
        "POST",
        "/api/v1/executions/listings",
        {
            "listing_task_id": task_id,
            "platform": "sandbox",
            "idempotency_key": f"submit-{suffix}",
            "actor": "库存测试运营",
        },
    )
    assert submitted.status_code == 200
    assert submitted.json()["status"] == "active"
    return str(submitted.json()["id"])


async def test_zero_inventory_auto_pauses_and_restock_only_resumes_rule_pause(
    tmp_path: Path,
) -> None:
    """库存归零自动暂停, 补货后仅恢复由库存规则暂停的商品."""
    platform = SandboxPlatformAdapter()
    inventory = SequenceInventoryAdapter(
        [
            [InventorySourceItem(sku="M3-RULE-001", quantity=0)],
            [InventorySourceItem(sku="M3-RULE-001", quantity=20)],
        ]
    )
    app = build_app(
        tmp_path / "rule-flow.db",
        inventory,
        platform_adapter=platform,
    )
    execution_id = await create_active_execution(
        app,
        sku="M3-RULE-001",
        suffix="rule-flow",
    )

    depleted = await request(
        app,
        "POST",
        "/api/v1/inventory-sync/runs",
        sync_payload("sync-zero"),
    )
    assert depleted.status_code == 200
    assert depleted.json()["status"] == "completed"
    assert depleted.json()["applied_count"] == 1
    depleted_item = depleted.json()["items"][0]
    assert depleted_item["decision"] == "auto_paused"
    assert depleted_item["status"] == "applied"
    assert depleted_item["execution_id"] == execution_id
    assert depleted_item["execution_status"] == "paused"

    paused = await request(app, "GET", f"/api/v1/executions/{execution_id}")
    assert paused.json()["status"] == "paused"
    assert paused.json()["paused_by_inventory"] is True

    restocked = await request(
        app,
        "POST",
        "/api/v1/inventory-sync/runs",
        sync_payload("sync-restock"),
    )
    assert restocked.status_code == 200
    assert restocked.json()["status"] == "completed"
    assert restocked.json()["items"][0]["decision"] == "auto_resumed"
    active = await request(app, "GET", f"/api/v1/executions/{execution_id}")
    assert active.json()["status"] == "active"
    assert active.json()["paused_by_inventory"] is False
    assert len(inventory.calls) == 2
    assert platform.effect_count == 3


async def test_restock_keeps_manually_paused_execution_paused(tmp_path: Path) -> None:
    """人工暂停的商品即使补货也必须保持暂停, 自动化不能覆盖人的决定."""
    platform = SandboxPlatformAdapter()
    inventory = StaticInventoryAdapter([InventorySourceItem(sku="M3-MANUAL-001", quantity=50)])
    app = build_app(
        tmp_path / "manual-pause.db",
        inventory,
        platform_adapter=platform,
    )
    execution_id = await create_active_execution(
        app,
        sku="M3-MANUAL-001",
        suffix="manual-pause",
    )
    manual = await request(
        app,
        "POST",
        f"/api/v1/executions/{execution_id}/pause",
        {"idempotency_key": "manual-pause-key", "actor": "运营"},
    )
    assert manual.status_code == 200
    assert manual.json()["paused_by_inventory"] is False

    synced = await request(
        app,
        "POST",
        "/api/v1/inventory-sync/runs",
        sync_payload("sync-after-manual-pause"),
    )
    assert synced.status_code == 200
    item = synced.json()["items"][0]
    assert item["status"] == "unchanged"
    assert item["decision"] == "unchanged"
    assert "人工暂停" in item["message"]
    unchanged = await request(app, "GET", f"/api/v1/executions/{execution_id}")
    assert unchanged.json()["status"] == "paused"
    assert unchanged.json()["paused_by_inventory"] is False
    assert platform.effect_count == 2


async def test_valid_external_idempotency_key_replays_without_adapter_call(
    tmp_path: Path,
) -> None:
    """含点、下划线和冒号的合法外部幂等键重放时返回原运行且只拉取一次."""
    inventory = StaticInventoryAdapter([])
    app = build_app(tmp_path / "idempotent.db", inventory)
    payload = sync_payload(
        "sync_erp_2026.01:01",
        source="erp.main-01",
    )

    first = await request(app, "POST", "/api/v1/inventory-sync/runs", payload)
    second = await request(app, "POST", "/api/v1/inventory-sync/runs", payload)

    assert first.status_code == 200
    assert second.status_code == 200
    assert second.json()["id"] == first.json()["id"]
    assert len(inventory.calls) == 1
    assert len(inventory.calls[0]) > 0
    listed = await request(app, "GET", "/api/v1/inventory-sync/runs")
    assert listed.json()["total"] == 1
    detail = await request(
        app,
        "GET",
        f"/api/v1/inventory-sync/runs/{first.json()['id']}",
    )
    assert [item["status"] for item in detail.json()["items"]] == []
    assert detail.json()["result_message"] == "库存快照为空, 未应用任何库存规则"


async def test_same_key_with_different_source_or_actor_returns_conflict(
    tmp_path: Path,
) -> None:
    """幂等键绑定来源和可信操作人, 任一变化都返回 409 且不访问适配器."""
    inventory = StaticInventoryAdapter([])
    app = build_app(tmp_path / "conflict.db", inventory)
    original = sync_payload("sync-conflict", source="erp-a", actor="运营甲")
    created = await request(app, "POST", "/api/v1/inventory-sync/runs", original)
    assert created.status_code == 200

    source_conflict = await request(
        app,
        "POST",
        "/api/v1/inventory-sync/runs",
        {**original, "source": "erp-b"},
    )
    actor_conflict = await request(
        app,
        "POST",
        "/api/v1/inventory-sync/runs",
        {**original, "actor": "运营乙"},
    )

    assert source_conflict.status_code == 409
    assert "其他库存同步请求、来源或操作人" in source_conflict.json()["detail"]
    assert actor_conflict.status_code == 409
    assert len(inventory.calls) == 1


@pytest.mark.parametrize(
    "overrides",
    [
        {"idempotency_key": ""},
        {"idempotency_key": " valid-key"},
        {"idempotency_key": "valid-key "},
        {"idempotency_key": "bad key"},
        {"idempotency_key": "a" * 129},
        {"source": " erp-main"},
        {"source": "erp-main "},
        {"source": "erp:bad"},
        {"source": "erp/bad"},
        {"source": "s" * 65},
        {"actor": "bad\nactor"},
        {"actor": "\nactor"},
        {"actor": "   "},
    ],
)
async def test_invalid_request_identifiers_are_rejected_before_run_creation(
    tmp_path: Path,
    overrides: dict[str, str],
) -> None:
    """空值、非法字符、控制字符和超长标识返回 422, 不创建运行也不调用适配器."""
    inventory = StaticInventoryAdapter([])
    app = build_app(tmp_path / "invalid.db", inventory)

    response = await request(
        app,
        "POST",
        "/api/v1/inventory-sync/runs",
        {**sync_payload("valid-sync-key"), **overrides},
    )
    listed = await request(app, "GET", "/api/v1/inventory-sync/runs")

    assert response.status_code == 422
    assert listed.status_code == 200
    assert listed.json()["total"] == 0
    assert inventory.calls == []


async def test_invalid_adapter_return_is_recorded_as_failed_run(tmp_path: Path) -> None:
    """适配器返回不符合快照协议时返回失败运行, 不向调用方泄露原始对象."""
    database = tmp_path / "invalid-return.db"
    inventory = InvalidReturnInventoryAdapter()
    app = build_app(database, inventory)

    response = await request(
        app,
        "POST",
        "/api/v1/inventory-sync/runs",
        sync_payload("invalid-adapter-return"),
    )

    assert response.status_code == 200
    assert response.json()["status"] == "failed"
    assert response.json()["result_message"] == "库存源读取失败, 未应用任何库存规则"
    assert response.json()["items"] == []
    assert "not-a-snapshot" not in response.text
    assert len(inventory.calls) == 1


async def test_unconfigured_adapter_returns_503_without_consuming_idempotency_key(
    tmp_path: Path,
) -> None:
    """默认未配置真实库存源时返回中文 503, 后续注入适配器仍可复用同一编号."""
    database = tmp_path / "unconfigured.db"
    payload = sync_payload("reusable-after-config")
    app_without_adapter = build_app(database)

    unavailable = await request(
        app_without_adapter,
        "POST",
        "/api/v1/inventory-sync/runs",
        payload,
    )
    listed = await request(
        app_without_adapter,
        "GET",
        "/api/v1/inventory-sync/runs",
    )

    assert unavailable.status_code == 503
    assert "尚未配置库存源适配器" in unavailable.json()["detail"]
    assert listed.json()["total"] == 0

    inventory = StaticInventoryAdapter([])
    configured = build_app(database, inventory)
    created = await request(
        configured,
        "POST",
        "/api/v1/inventory-sync/runs",
        payload,
    )
    assert created.status_code == 200
    assert created.json()["status"] == "completed"
    assert len(inventory.calls) == 1


async def test_adapter_failure_is_recorded_without_leaking_sensitive_details(
    tmp_path: Path,
) -> None:
    """外部异常中的数据库 URL、授权头和密钥不得进入响应、数据库或统一审计."""
    database = tmp_path / "adapter-secret.db"
    secrets = (
        "postgresql://sellerflow:SECRET_DB_PASSWORD@127.0.0.1/sellerflow",
        "Authorization: Bearer SECRET_AUTHORIZATION_TOKEN",
        "DEEPSEEK_API_KEY=SECRET_DEEPSEEK_KEY",
    )
    inventory = RaisingInventoryAdapter(RuntimeError("上游失败: " + " | ".join(secrets)))
    app = build_app(database, inventory)

    response = await request(
        app,
        "POST",
        "/api/v1/inventory-sync/runs",
        sync_payload("adapter-failure"),
    )
    run_id = str(response.json()["id"])
    detail = await request(app, "GET", f"/api/v1/inventory-sync/runs/{run_id}")
    audit = await request(
        app,
        "GET",
        "/api/v1/audit-events",
        params={"domain": "inventory", "event_type": "inventory_sync_failed"},
    )

    assert response.status_code == 200
    assert response.json()["status"] == "failed"
    assert response.json()["result_message"] == "库存源读取失败, 未应用任何库存规则"
    assert detail.json()["result_message"] == response.json()["result_message"]
    assert audit.json()["total"] == 1
    assert audit.json()["items"][0]["resource_type"] == "inventory_sync_run"
    combined = response.text + detail.text + audit.text
    raw_database = database.read_bytes()
    for secret in secrets:
        assert secret not in combined
        assert secret.encode() not in raw_database
    assert inventory.calls == [run_id]


async def test_invalid_and_ambiguous_snapshot_items_are_isolated_per_sku(
    tmp_path: Path,
) -> None:
    """非法、重复和归属不唯一的条目分别记录, 合法 SKU 仍继续执行规则."""
    platform = SandboxPlatformAdapter()
    snapshot = [
        InventorySourceItem(sku="M3-GOOD-001", quantity=0),
        InventorySourceItem(sku="M3-UNKNOWN", quantity=1),
        InventorySourceItem(sku="M3-AMBIGUOUS", quantity=5),
        InventorySourceItem(sku="M3-DUPLICATE", quantity=1),
        InventorySourceItem(sku="M3-DUPLICATE", quantity=2),
        InventorySourceItem(sku="", quantity=1),
        InventorySourceItem(sku="M" * 101, quantity=1),
        InventorySourceItem(sku="M3-BAD\nSKU", quantity=1),
        InventorySourceItem(sku="M3-NEGATIVE", quantity=-1),
        InventorySourceItem(sku="M3-TOO-LARGE", quantity=10_000_001),
    ]
    inventory = StaticInventoryAdapter(snapshot)
    app = build_app(
        tmp_path / "item-isolation.db",
        inventory,
        platform_adapter=platform,
    )
    good_execution = await create_active_execution(
        app,
        sku="M3-GOOD-001",
        suffix="good",
    )
    await create_active_execution(app, sku="M3-AMBIGUOUS", suffix="ambiguous-1")
    await create_active_execution(app, sku="M3-AMBIGUOUS", suffix="ambiguous-2")

    response = await request(
        app,
        "POST",
        "/api/v1/inventory-sync/runs",
        sync_payload("mixed-snapshot"),
    )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "partial_failed"
    assert body["total_items"] == 10
    assert body["applied_count"] == 1
    assert body["unchanged_count"] == 0
    assert body["skipped_count"] == 2
    assert body["failed_count"] == 7
    items = body["items"]
    assert items[0]["status"] == "applied"
    assert items[0]["execution_id"] == good_execution
    assert items[1]["status"] == "skipped"
    assert "没有找到" in items[1]["message"]
    assert items[2]["status"] == "skipped"
    assert "归属不唯一" in items[2]["message"]
    assert items[3]["status"] == "failed"
    assert items[4]["status"] == "failed"
    assert "重复出现" in items[3]["message"]
    assert items[5]["status"] == "failed"
    assert "SKU 不能为空" in items[5]["message"]
    assert items[6]["status"] == "failed"
    assert "长度不能超过 100" in items[6]["message"]
    assert items[7]["sku"] == "M3-BAD SKU"
    assert items[7]["status"] == "failed"
    assert "控制字符" in items[7]["message"]
    assert items[8]["status"] == "failed"
    assert "0 到 10000000" in items[8]["message"]
    assert items[9]["status"] == "failed"
    assert "0 到 10000000" in items[9]["message"]

    execution = await request(app, "GET", f"/api/v1/executions/{good_execution}")
    assert execution.json()["status"] == "paused"


async def test_snapshot_over_limit_fails_without_processing_items(tmp_path: Path) -> None:
    """超过单次 500 条的快照整次失败, 不把超量内容交给规则层."""
    snapshot = [
        InventorySourceItem(sku=f"M3-LIMIT-{index:04d}", quantity=1) for index in range(501)
    ]
    inventory = StaticInventoryAdapter(snapshot)
    app = build_app(tmp_path / "limit.db", inventory)

    response = await request(
        app,
        "POST",
        "/api/v1/inventory-sync/runs",
        sync_payload("over-limit"),
    )

    assert response.status_code == 200
    assert response.json()["status"] == "failed"
    assert response.json()["total_items"] == 0
    assert "超过单次 500 条上限" in response.json()["result_message"]
    assert len(inventory.calls) == 1


async def test_list_detail_pagination_and_not_found(tmp_path: Path) -> None:
    """运行列表按总数分页, 详情保留逐项结果, 不存在编号返回中文 404."""
    inventory = StaticInventoryAdapter([])
    app = build_app(tmp_path / "pagination.db", inventory)
    created_ids: list[str] = []
    for index in range(3):
        created = await request(
            app,
            "POST",
            "/api/v1/inventory-sync/runs",
            sync_payload(f"page-{index}"),
        )
        assert created.status_code == 200
        created_ids.append(str(created.json()["id"]))

    listed = await request(
        app,
        "GET",
        "/api/v1/inventory-sync/runs",
        params={"limit": 1, "offset": 1},
    )
    detail = await request(
        app,
        "GET",
        f"/api/v1/inventory-sync/runs/{created_ids[0]}",
    )
    missing = await request(
        app,
        "GET",
        "/api/v1/inventory-sync/runs/missing-run-id",
    )

    assert listed.status_code == 200
    assert listed.json()["total"] == 3
    assert listed.json()["limit"] == 1
    assert listed.json()["offset"] == 1
    assert len(listed.json()["items"]) == 1
    assert "items" not in listed.json()["items"][0]
    assert detail.json()["id"] == created_ids[0]
    assert detail.json()["items"] == []
    assert detail.json()["status"] == "completed"
    assert missing.status_code == 404
    assert "不存在" in missing.json()["detail"]


async def test_list_runs_empty_and_filters_all_supported_dimensions(tmp_path: Path) -> None:
    """空表返回明确空列表, 来源、状态和重试谱系可单独或组合筛选."""
    app = build_app(
        tmp_path / "filters.db",
        SequenceInventoryAdapter(
            [
                [InventorySourceItem(sku="", quantity=1)],
                [],
                [],
                [
                    InventorySourceItem(sku="", quantity=1),
                    InventorySourceItem(sku="M3-UNKNOWN-FOR-PARTIAL", quantity=1),
                ],
            ]
        ),
    )

    empty = await request(app, "GET", "/api/v1/inventory-sync/runs")
    assert empty.status_code == 200
    assert empty.json() == {
        "items": [],
        "total": 0,
        "limit": 20,
        "offset": 0,
    }

    failed = await request(
        app,
        "POST",
        "/api/v1/inventory-sync/runs",
        sync_payload("filter-failed", source="erp-main"),
    )
    failed_id = str(failed.json()["id"])
    retried = await request(
        app,
        "POST",
        f"/api/v1/inventory-sync/runs/{failed_id}/retry",
        retry_payload("filter-retry"),
    )
    retried_id = str(retried.json()["id"])
    other = await request(
        app,
        "POST",
        "/api/v1/inventory-sync/runs",
        sync_payload("filter-other", source="erp-east"),
    )
    other_id = str(other.json()["id"])
    partial = await request(
        app,
        "POST",
        "/api/v1/inventory-sync/runs",
        sync_payload("filter-partial", source="erp-west"),
    )
    partial_id = str(partial.json()["id"])

    assert failed.json()["status"] == "failed"
    assert retried.json()["status"] == "completed"
    assert retried.json()["retry_of_run_id"] == failed_id
    assert other.json()["status"] == "completed"
    assert partial.json()["status"] == "partial_failed"

    by_source = await request(
        app,
        "GET",
        "/api/v1/inventory-sync/runs",
        params={"source": "erp-main"},
    )
    by_status = await request(
        app,
        "GET",
        "/api/v1/inventory-sync/runs",
        params={"status": "completed"},
    )
    retries_only = await request(
        app,
        "GET",
        "/api/v1/inventory-sync/runs",
        params={"retry_only": "true"},
    )
    non_retries = await request(
        app,
        "GET",
        "/api/v1/inventory-sync/runs",
        params={"retry_only": "false"},
    )
    combined = await request(
        app,
        "GET",
        "/api/v1/inventory-sync/runs",
        params={"source": "erp-main", "status": "completed", "retry_only": "true"},
    )
    no_match = await request(
        app,
        "GET",
        "/api/v1/inventory-sync/runs",
        params={"source": "erp-west", "status": "completed"},
    )

    assert by_source.status_code == 200
    assert by_source.json()["total"] == 2
    assert {item["id"] for item in by_source.json()["items"]} == {failed_id, retried_id}
    assert by_status.json()["total"] == 2
    assert {item["id"] for item in by_status.json()["items"]} == {retried_id, other_id}
    assert retries_only.json()["total"] == 1
    assert [item["id"] for item in retries_only.json()["items"]] == [retried_id]
    assert non_retries.json()["total"] == 3
    assert {item["id"] for item in non_retries.json()["items"]} == {
        failed_id,
        other_id,
        partial_id,
    }
    assert combined.json()["total"] == 1
    assert [item["id"] for item in combined.json()["items"]] == [retried_id]
    assert no_match.json()["items"] == []
    assert no_match.json()["total"] == 0


async def test_filtered_run_pagination_is_stable_when_updated_at_ties(tmp_path: Path) -> None:
    """筛选后的总数独立计算, 更新时间相同时按运行编号倒序稳定翻页."""
    database = tmp_path / "filtered-pages.db"
    app = build_app(database, StaticInventoryAdapter([]))
    main_ids: list[str] = []
    other_ids: list[str] = []
    for index in range(5):
        created = await request(
            app,
            "POST",
            "/api/v1/inventory-sync/runs",
            sync_payload(f"filter-page-main-{index}", source="erp-main"),
        )
        main_ids.append(str(created.json()["id"]))
    for index in range(2):
        created = await request(
            app,
            "POST",
            "/api/v1/inventory-sync/runs",
            sync_payload(f"filter-page-other-{index}", source="erp-other"),
        )
        other_ids.append(str(created.json()["id"]))

    with sqlite3.connect(database) as connection:
        connection.execute(
            "UPDATE inventory_sync_runs SET updated_at = ? WHERE source = ?",
            ("2027-01-01T00:00:00+00:00", "erp-main"),
        )

    pages = [
        await request(
            app,
            "GET",
            "/api/v1/inventory-sync/runs",
            params={"source": "erp-main", "limit": 2, "offset": offset},
        )
        for offset in (0, 2, 4)
    ]
    beyond = await request(
        app,
        "GET",
        "/api/v1/inventory-sync/runs",
        params={"source": "erp-main", "limit": 2, "offset": 5},
    )

    assert all(page.status_code == 200 for page in pages)
    assert all(page.json()["total"] == 5 for page in pages)
    ordered_ids = [item["id"] for page in pages for item in page.json()["items"]]
    assert ordered_ids == sorted(main_ids, reverse=True)
    assert len(set(ordered_ids)) == 5
    assert set(ordered_ids).isdisjoint(other_ids)
    assert beyond.json()["items"] == []
    assert beyond.json()["total"] == 5


@pytest.mark.parametrize(
    ("params", "secret"),
    [
        ({"source": ""}, None),
        ({"source": "erp/bad"}, None),
        ({"source": "s" * 65}, None),
        (
            {"source": "postgresql://user:SECRET_FILTER_SOURCE@db/sellerflow"},
            "SECRET_FILTER_SOURCE",
        ),
        ({"status": "unknown"}, None),
        ({"status": "SECRET_FILTER_STATUS"}, "SECRET_FILTER_STATUS"),
        ({"retry_only": "SECRET_FILTER_BOOLEAN"}, "SECRET_FILTER_BOOLEAN"),
        ({"limit": 0}, None),
        ({"limit": 101}, None),
        ({"limit": "SECRET_INTEGER_LIMIT"}, "SECRET_INTEGER_LIMIT"),
        ({"offset": -1}, None),
        ({"offset": "SECRET_INTEGER_OFFSET"}, "SECRET_INTEGER_OFFSET"),
    ],
)
async def test_invalid_run_filters_return_fixed_sanitized_422(
    tmp_path: Path,
    params: dict[str, str | int],
    secret: str | None,
) -> None:
    """非法来源、状态、重试布尔值和分页返回固定 422, 不回显也不落库查询值."""
    database = tmp_path / "invalid-filters.db"
    app = build_app(database)
    initial = await request(app, "GET", "/api/v1/inventory-sync/runs")

    response = await request(
        app,
        "GET",
        "/api/v1/inventory-sync/runs",
        params=params,
    )

    assert initial.status_code == 200
    assert response.status_code == 422
    assert response.json() == {"detail": "库存同步筛选或分页参数无效"}
    if secret is not None:
        assert secret not in response.text
        assert secret.encode() not in database.read_bytes()
    with sqlite3.connect(database) as connection:
        total = connection.execute("SELECT COUNT(*) FROM inventory_sync_runs").fetchone()
    assert total == (0,)


async def test_permissions_trusted_actor_and_csrf_for_sync_routes(tmp_path: Path) -> None:
    """审计员不能写, 运营写请求必须带 CSRF, 认证模式用可信身份覆盖伪造操作人."""
    database = tmp_path / "permissions.db"
    auth = AuthStore(database)
    auth.ensure_schema()
    auth.create_user(
        "sync_operator",
        "库存运营员",
        "correct-horse-battery",
        Role.OPERATOR,
    )
    auth.create_user(
        "sync_auditor",
        "库存审计员",
        "correct-horse-battery",
        Role.AUDITOR,
    )
    inventory = StaticInventoryAdapter([])
    app = build_app(database, inventory, auth_enabled=True)

    async with (
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as auditor,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as operator,
    ):
        anonymous = await auditor.get(
            "/api/v1/inventory-sync/runs",
            params={"source": "erp-main"},
        )
        auditor_login = await auditor.post(
            "/api/v1/auth/login",
            json={"username": "sync_auditor", "password": "correct-horse-battery"},
        )
        operator_login = await operator.post(
            "/api/v1/auth/login",
            json={"username": "sync_operator", "password": "correct-horse-battery"},
        )
        assert auditor_login.status_code == 200
        assert operator_login.status_code == 200
        auditor_csrf = str(auditor_login.json()["csrf_token"])
        operator_csrf = str(operator_login.json()["csrf_token"])
        payload = sync_payload("auth-sync", actor="伪造管理员")

        forbidden_role = await auditor.post(
            "/api/v1/inventory-sync/runs",
            json=payload,
            headers={"X-CSRF-Token": auditor_csrf},
        )
        missing_csrf = await operator.post(
            "/api/v1/inventory-sync/runs",
            json=payload,
        )
        created = await operator.post(
            "/api/v1/inventory-sync/runs",
            json=payload,
            headers={"X-CSRF-Token": operator_csrf},
        )
        readable = await auditor.get(
            "/api/v1/inventory-sync/runs",
            params={
                "source": "erp-main",
                "status": "completed",
                "retry_only": "false",
            },
        )

    assert anonymous.status_code == 401
    assert anonymous.json() == {"detail": "请先登录"}
    assert forbidden_role.status_code == 403
    assert missing_csrf.status_code == 403
    assert created.status_code == 200
    assert created.json()["actor"] == "库存运营员 (sync_operator)"
    assert created.json()["actor"] != payload["actor"]
    assert readable.status_code == 200
    assert readable.json()["total"] == 1
    assert len(inventory.calls) == 1


async def test_batch_rule_exception_is_redacted_and_marks_run_failed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """规则层未预期异常不得泄露底层信息, 运行和条目仍写入安全失败结果."""
    database = tmp_path / "batch-exception.db"
    inventory = StaticInventoryAdapter([InventorySourceItem(sku="M3-RULE-ERROR", quantity=10)])
    app = build_app(database, inventory)
    await create_active_execution(
        app,
        sku="M3-RULE-ERROR",
        suffix="rule-error",
    )
    secret = "postgresql://user:SECRET_BATCH_DB_PASSWORD@db/sellerflow"

    async def explode(
        self: PlatformExecutionService,
        request: InventoryBatchRequest,
    ) -> InventoryBatchResponse:
        """模拟规则服务抛出携带数据库地址的未预期异常."""
        del self, request
        raise RuntimeError(secret)

    monkeypatch.setattr(PlatformExecutionService, "batch_update_inventory", explode)
    response = await request(
        app,
        "POST",
        "/api/v1/inventory-sync/runs",
        sync_payload("rule-exception"),
    )
    audit = await request(
        app,
        "GET",
        "/api/v1/audit-events",
        params={"domain": "inventory", "event_type": "inventory_sync_failed"},
    )

    assert response.status_code == 200
    assert response.json()["status"] == "failed"
    assert response.json()["items"][0]["status"] == "failed"
    assert "库存规则执行失败" in response.json()["items"][0]["message"]
    assert response.json()["result_message"] == "库存同步失败, 请查看逐项结果"
    assert secret not in response.text
    assert audit.json()["total"] == 1
    assert secret not in audit.text
    assert secret.encode() not in database.read_bytes()


async def test_unified_audit_filters_sync_events_without_source_or_key(
    tmp_path: Path,
) -> None:
    """统一审计以固定摘要展示同步事件, 不暴露来源标识、幂等键或原始快照."""
    inventory = StaticInventoryAdapter([])
    app = build_app(tmp_path / "audit.db", inventory)
    created = await request(
        app,
        "POST",
        "/api/v1/inventory-sync/runs",
        sync_payload(
            "audit-private-idempotency-key",
            source="erp-private-source",
        ),
    )
    run_id = str(created.json()["id"])
    completed = await request(
        app,
        "GET",
        "/api/v1/audit-events",
        params={"domain": "inventory", "event_type": "inventory_sync_completed"},
    )
    search_source = await request(
        app,
        "GET",
        "/api/v1/audit-events",
        params={"domain": "inventory", "q": "erp-private-source"},
    )
    search_key = await request(
        app,
        "GET",
        "/api/v1/audit-events",
        params={"domain": "inventory", "q": "audit-private-idempotency-key"},
    )
    exported = await request(
        app,
        "GET",
        "/api/v1/audit-events/export",
        params={"domain": "inventory", "event_type": "inventory_sync_completed"},
    )

    assert completed.status_code == 200
    assert completed.json()["total"] == 1
    event = completed.json()["items"][0]
    assert event["resource_type"] == "inventory_sync_run"
    assert event["resource_id"] == run_id
    assert event["resource_name"] == "库存同步运行"
    assert event["summary"] == "库存同步完成"
    assert "库存快照为空" in event["detail"]
    assert "erp-private-source" not in completed.text
    assert "audit-private-idempotency-key" not in completed.text
    assert search_source.json()["total"] == 0
    assert search_key.json()["total"] == 0
    assert exported.status_code == 200
    assert "库存同步运行" in exported.content.decode("utf-8-sig")


async def test_failed_run_retry_creates_linked_run_and_replays_without_second_call(
    tmp_path: Path,
) -> None:
    """失败运行重试会新建谱系运行, 原记录不变, 同键重放不重复访问适配器."""
    database = tmp_path / "retry-success.db"
    inventory = SequenceInventoryAdapter(
        [
            [InventorySourceItem(sku="", quantity=1)],
            [],
        ]
    )
    app = build_app(database, inventory)

    original = await request(
        app,
        "POST",
        "/api/v1/inventory-sync/runs",
        sync_payload("retry-original-failed", actor="库存运营"),
    )
    original_id = str(original.json()["id"])
    retried = await request(
        app,
        "POST",
        f"/api/v1/inventory-sync/runs/{original_id}/retry",
        retry_payload("retry-success-key", actor="库存运营"),
    )
    replayed = await request(
        app,
        "POST",
        f"/api/v1/inventory-sync/runs/{original_id}/retry",
        retry_payload("retry-success-key", actor="库存运营"),
    )
    original_after = await request(
        app,
        "GET",
        f"/api/v1/inventory-sync/runs/{original_id}",
    )
    listed = await request(app, "GET", "/api/v1/inventory-sync/runs")

    assert original.status_code == 200
    assert original.json()["status"] == "failed"
    assert original.json()["retry_of_run_id"] is None
    assert retried.status_code == 200
    assert retried.json()["status"] == "completed"
    assert retried.json()["id"] != original_id
    assert retried.json()["retry_of_run_id"] == original_id
    assert replayed.status_code == 200
    assert replayed.json()["id"] == retried.json()["id"]
    assert len(inventory.calls) == 2
    assert inventory.calls[0] == original_id
    assert inventory.calls[1] == retried.json()["id"]
    assert original_after.json()["status"] == "failed"
    assert original_after.json()["retry_of_run_id"] is None
    assert original_after.json()["failed_count"] == 1
    assert listed.json()["total"] == 2
    assert {item["retry_of_run_id"] for item in listed.json()["items"]} == {
        None,
        original_id,
    }


async def test_partial_failed_run_is_retryable(tmp_path: Path) -> None:
    """部分失败属于终态失败, 允许创建新运行并重新拉取完整快照."""
    inventory = SequenceInventoryAdapter(
        [
            [
                InventorySourceItem(sku="M3-RETRY-UNKNOWN", quantity=1),
                InventorySourceItem(sku="", quantity=2),
            ],
            [InventorySourceItem(sku="M3-RETRY-UNKNOWN", quantity=3)],
        ]
    )
    app = build_app(tmp_path / "retry-partial.db", inventory)

    original = await request(
        app,
        "POST",
        "/api/v1/inventory-sync/runs",
        sync_payload("partial-failed-original"),
    )
    original_id = str(original.json()["id"])
    retried = await request(
        app,
        "POST",
        f"/api/v1/inventory-sync/runs/{original_id}/retry",
        retry_payload("partial-failed-retry"),
    )

    assert original.status_code == 200
    assert original.json()["status"] == "partial_failed"
    assert retried.status_code == 200
    assert retried.json()["status"] == "completed"
    assert retried.json()["retry_of_run_id"] == original_id
    assert len(inventory.calls) == 2


async def test_completed_pending_and_running_runs_cannot_be_retried(
    tmp_path: Path,
) -> None:
    """成功、待处理和运行中的记录都返回 409, 且不会增加运行或调用适配器."""
    database = tmp_path / "not-retryable.db"
    inventory = StaticInventoryAdapter([])
    app = build_app(database, inventory)
    completed = await request(
        app,
        "POST",
        "/api/v1/inventory-sync/runs",
        sync_payload("not-retryable-completed"),
    )
    store = InventorySyncStore(database)
    pending, _ = store.create_run(
        source="erp-main",
        actor="库存运营",
        idempotency_key="not-retryable-pending",
    )
    running, _ = store.create_run(
        source="erp-main",
        actor="库存运营",
        idempotency_key="not-retryable-running",
    )
    store.mark_running(running.id)

    rejected: list[httpx.Response] = []
    for index, run_id in enumerate([str(completed.json()["id"]), pending.id, running.id]):
        rejected.append(
            await request(
                app,
                "POST",
                f"/api/v1/inventory-sync/runs/{run_id}/retry",
                retry_payload(f"not-retryable-attempt-{index}"),
            )
        )
    listed = await request(app, "GET", "/api/v1/inventory-sync/runs")

    assert all(response.status_code == 409 for response in rejected)
    assert all("只有失败或部分失败" in response.text for response in rejected)
    assert listed.json()["total"] == 3
    assert len(inventory.calls) == 1


async def test_retry_idempotency_conflicts_across_runs_actors_and_normal_create(
    tmp_path: Path,
) -> None:
    """重试幂等键不能跨原运行、操作人或普通同步入口复用."""
    inventory = StaticInventoryAdapter([InventorySourceItem(sku="", quantity=1)])
    app = build_app(tmp_path / "retry-conflicts.db", inventory)
    first = await request(
        app,
        "POST",
        "/api/v1/inventory-sync/runs",
        sync_payload("retry-conflict-original-a", actor="运营甲"),
    )
    second = await request(
        app,
        "POST",
        "/api/v1/inventory-sync/runs",
        sync_payload("retry-conflict-original-b", actor="运营甲"),
    )
    first_id = str(first.json()["id"])
    second_id = str(second.json()["id"])
    created_retry = await request(
        app,
        "POST",
        f"/api/v1/inventory-sync/runs/{first_id}/retry",
        retry_payload("shared-retry-key", actor="运营甲"),
    )

    other_run = await request(
        app,
        "POST",
        f"/api/v1/inventory-sync/runs/{second_id}/retry",
        retry_payload("shared-retry-key", actor="运营甲"),
    )
    other_actor = await request(
        app,
        "POST",
        f"/api/v1/inventory-sync/runs/{first_id}/retry",
        retry_payload("shared-retry-key", actor="运营乙"),
    )
    normal_create = await request(
        app,
        "POST",
        "/api/v1/inventory-sync/runs",
        sync_payload("shared-retry-key", actor="运营甲"),
    )
    listed = await request(app, "GET", "/api/v1/inventory-sync/runs")

    assert created_retry.status_code == 200
    assert created_retry.json()["retry_of_run_id"] == first_id
    assert other_run.status_code == 409
    assert other_actor.status_code == 409
    assert normal_create.status_code == 409
    assert "其他库存同步重试请求" in other_run.json()["detail"]
    assert "其他库存同步重试请求" in other_actor.json()["detail"]
    assert "其他库存同步请求" in normal_create.json()["detail"]
    assert listed.json()["total"] == 3
    assert len(inventory.calls) == 3


@pytest.mark.parametrize(
    "overrides",
    [
        {"idempotency_key": ""},
        {"idempotency_key": "retry key"},
        {"idempotency_key": "r" * 129},
        {"reason": ""},
        {"reason": " "},
        {"reason": " a"},
        {"reason": "原因\n换行"},
        {"reason": "原" * 501},
        {"actor": ""},
        {"actor": "   "},
        {"actor": "bad\nactor"},
        {"actor": "a" * 101},
        {"source": "不可指定来源"},
    ],
)
async def test_invalid_retry_request_is_rejected_before_run_creation(
    tmp_path: Path,
    overrides: dict[str, str],
) -> None:
    """非法编号、原因、操作人或额外字段返回 422, 不新增运行也不访问适配器."""
    inventory = StaticInventoryAdapter([InventorySourceItem(sku="", quantity=1)])
    app = build_app(tmp_path / "invalid-retry.db", inventory)
    original = await request(
        app,
        "POST",
        "/api/v1/inventory-sync/runs",
        sync_payload("invalid-retry-original"),
    )
    original_id = str(original.json()["id"])

    response = await request(
        app,
        "POST",
        f"/api/v1/inventory-sync/runs/{original_id}/retry",
        {**retry_payload("valid-retry-key"), **overrides},
    )
    listed = await request(app, "GET", "/api/v1/inventory-sync/runs")

    assert response.status_code == 422
    assert listed.json()["total"] == 1
    assert len(inventory.calls) == 1


async def test_retrying_missing_run_returns_404_without_adapter_call(
    tmp_path: Path,
) -> None:
    """不存在原运行返回中文 404, 不创建记录也不访问库存源."""
    inventory = StaticInventoryAdapter([])
    app = build_app(tmp_path / "retry-missing.db", inventory)

    response = await request(
        app,
        "POST",
        "/api/v1/inventory-sync/runs/missing-run/retry",
        retry_payload("missing-run-retry"),
    )
    listed = await request(app, "GET", "/api/v1/inventory-sync/runs")

    assert response.status_code == 404
    assert "不存在" in response.json()["detail"]
    assert listed.json()["total"] == 0
    assert inventory.calls == []


async def test_retry_without_adapter_returns_503_without_consuming_key(
    tmp_path: Path,
) -> None:
    """未配置适配器时重试返回 503, 后续注入适配器仍可使用同一重试编号."""
    database = tmp_path / "retry-unavailable.db"
    failing_inventory = StaticInventoryAdapter([InventorySourceItem(sku="", quantity=1)])
    original_app = build_app(database, failing_inventory)
    original = await request(
        original_app,
        "POST",
        "/api/v1/inventory-sync/runs",
        sync_payload("retry-unavailable-original"),
    )
    original_id = str(original.json()["id"])
    payload = retry_payload("reusable-retry-key")

    unavailable = await request(
        build_app(database),
        "POST",
        f"/api/v1/inventory-sync/runs/{original_id}/retry",
        payload,
    )
    listed_after_unavailable = await request(
        build_app(database),
        "GET",
        "/api/v1/inventory-sync/runs",
    )
    successful_inventory = StaticInventoryAdapter([])
    configured = build_app(database, successful_inventory)
    retried = await request(
        configured,
        "POST",
        f"/api/v1/inventory-sync/runs/{original_id}/retry",
        payload,
    )

    assert unavailable.status_code == 503
    assert "尚未配置库存源适配器" in unavailable.json()["detail"]
    assert listed_after_unavailable.json()["total"] == 1
    assert retried.status_code == 200
    assert retried.json()["status"] == "completed"
    assert retried.json()["retry_of_run_id"] == original_id
    assert len(failing_inventory.calls) == 1
    assert len(successful_inventory.calls) == 1


async def test_retry_permissions_csrf_and_trusted_actor(tmp_path: Path) -> None:
    """重试复用执行写权限与 CSRF, 启用认证时覆盖请求中的伪造操作人."""
    database = tmp_path / "retry-permissions.db"
    auth = AuthStore(database)
    auth.ensure_schema()
    auth.create_user(
        "retry_operator",
        "库存运营员",
        "correct-horse-battery",
        Role.OPERATOR,
    )
    auth.create_user(
        "retry_auditor",
        "库存审计员",
        "correct-horse-battery",
        Role.AUDITOR,
    )
    inventory = SequenceInventoryAdapter(
        [
            [InventorySourceItem(sku="", quantity=1)],
            [],
        ]
    )
    app = build_app(database, inventory, auth_enabled=True)

    async with (
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as auditor,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as operator,
    ):
        auditor_login = await auditor.post(
            "/api/v1/auth/login",
            json={"username": "retry_auditor", "password": "correct-horse-battery"},
        )
        operator_login = await operator.post(
            "/api/v1/auth/login",
            json={"username": "retry_operator", "password": "correct-horse-battery"},
        )
        assert auditor_login.status_code == 200
        assert operator_login.status_code == 200
        auditor_csrf = str(auditor_login.json()["csrf_token"])
        operator_csrf = str(operator_login.json()["csrf_token"])
        original = await operator.post(
            "/api/v1/inventory-sync/runs",
            json=sync_payload("retry-auth-original", actor="伪造原操作人"),
            headers={"X-CSRF-Token": operator_csrf},
        )
        assert original.status_code == 200
        original_id = str(original.json()["id"])
        payload = retry_payload("retry-auth-key", actor="伪造管理员")

        forbidden_role = await auditor.post(
            f"/api/v1/inventory-sync/runs/{original_id}/retry",
            json=payload,
            headers={"X-CSRF-Token": auditor_csrf},
        )
        missing_csrf = await operator.post(
            f"/api/v1/inventory-sync/runs/{original_id}/retry",
            json=payload,
        )
        retried = await operator.post(
            f"/api/v1/inventory-sync/runs/{original_id}/retry",
            json=payload,
            headers={"X-CSRF-Token": operator_csrf},
        )

    assert forbidden_role.status_code == 403
    assert missing_csrf.status_code == 403
    assert retried.status_code == 200
    assert retried.json()["actor"] == "库存运营员 (retry_operator)"
    assert retried.json()["actor"] != payload["actor"]
    assert retried.json()["retry_of_run_id"] == original_id
    assert len(inventory.calls) == 2


async def test_retry_adapter_failure_redacts_response_database_and_audit(
    tmp_path: Path,
) -> None:
    """重试期间适配器异常、原因及底层次敏内容均不得泄露到响应、数据库或审计."""
    database = tmp_path / "retry-adapter-secret.db"
    secrets = (
        "postgresql://sellerflow:SECRET_RETRY_DB@127.0.0.1/sellerflow",
        "Authorization: Bearer SECRET_RETRY_TOKEN",
        "DEEPSEEK_API_KEY=SECRET_RETRY_KEY",
    )
    inventory = RaisingInventoryAdapter(RuntimeError("重试上游失败: " + " | ".join(secrets)))
    app = build_app(database, inventory)
    original = await request(
        app,
        "POST",
        "/api/v1/inventory-sync/runs",
        sync_payload("retry-adapter-original"),
    )
    original_id = str(original.json()["id"])
    sensitive_reason = "修复 " + secrets[-1]
    retried = await request(
        app,
        "POST",
        f"/api/v1/inventory-sync/runs/{original_id}/retry",
        retry_payload("retry-adapter-key", reason=sensitive_reason),
    )
    detail = await request(
        app,
        "GET",
        f"/api/v1/inventory-sync/runs/{retried.json()['id']}",
    )
    audit = await request(
        app,
        "GET",
        "/api/v1/audit-events",
        params={"domain": "inventory", "event_type": "inventory_sync_failed"},
    )

    assert original.status_code == 200
    assert retried.status_code == 200
    assert retried.json()["status"] == "failed"
    assert retried.json()["retry_of_run_id"] == original_id
    assert retried.json()["result_message"] == "库存源读取失败, 未应用任何库存规则"
    assert detail.json()["result_message"] == retried.json()["result_message"]
    assert audit.json()["total"] == 2
    combined = original.text + retried.text + detail.text + audit.text
    raw_database = database.read_bytes()
    for secret in (*secrets, sensitive_reason):
        assert secret not in combined
        assert secret.encode() not in raw_database
    assert len(inventory.calls) == 2


async def test_retry_rule_failure_redacts_exception_and_marks_new_run_failed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """重试复用规则边界脱敏, 未预期规则异常只形成固定失败说明."""
    database = tmp_path / "retry-rule-exception.db"
    inventory = StaticInventoryAdapter(
        [InventorySourceItem(sku="M3-RETRY-RULE-ERROR", quantity=10)]
    )
    app = build_app(database, inventory)
    await create_active_execution(
        app,
        sku="M3-RETRY-RULE-ERROR",
        suffix="retry-rule-error",
    )
    secret = "postgresql://user:SECRET_RETRY_RULE_DB@db/sellerflow"

    async def explode(
        self: PlatformExecutionService,
        request: InventoryBatchRequest,
    ) -> InventoryBatchResponse:
        """模拟规则服务在重试期间抛出携带数据库地址的未预期异常."""
        del self, request
        raise RuntimeError(secret)

    monkeypatch.setattr(PlatformExecutionService, "batch_update_inventory", explode)
    original = await request(
        app,
        "POST",
        "/api/v1/inventory-sync/runs",
        sync_payload("retry-rule-original"),
    )
    original_id = str(original.json()["id"])
    retried = await request(
        app,
        "POST",
        f"/api/v1/inventory-sync/runs/{original_id}/retry",
        retry_payload("retry-rule-key"),
    )
    detail = await request(
        app,
        "GET",
        f"/api/v1/inventory-sync/runs/{retried.json()['id']}",
    )
    audit = await request(
        app,
        "GET",
        "/api/v1/audit-events",
        params={"domain": "inventory", "event_type": "inventory_sync_failed"},
    )

    assert original.status_code == 200
    assert original.json()["status"] == "failed"
    assert retried.status_code == 200
    assert retried.json()["status"] == "failed"
    assert retried.json()["retry_of_run_id"] == original_id
    assert "库存规则执行失败" in retried.json()["items"][0]["message"]
    assert retried.json()["result_message"] == "库存同步失败, 请查看逐项结果"
    assert audit.json()["total"] == 2
    assert secret not in original.text + retried.text + detail.text + audit.text
    assert secret.encode() not in database.read_bytes()
    assert len(inventory.calls) == 2


async def test_retry_audit_uses_fixed_summary_without_request_details(
    tmp_path: Path,
) -> None:
    """重试审计只展示固定摘要, 不复制来源、幂等键、原因或原始异常."""
    inventory = SequenceInventoryAdapter(
        [
            [InventorySourceItem(sku="", quantity=1)],
            [],
        ]
    )
    app = build_app(tmp_path / "retry-audit.db", inventory)
    original = await request(
        app,
        "POST",
        "/api/v1/inventory-sync/runs",
        sync_payload(
            "retry-audit-original-key",
            source="retry-audit-private-source",
        ),
    )
    original_id = str(original.json()["id"])
    retry_key = "retry-audit-private-key"
    retry_reason = "内部重试原因-RETRY-REASON-MARKER"
    retried = await request(
        app,
        "POST",
        f"/api/v1/inventory-sync/runs/{original_id}/retry",
        retry_payload(retry_key, reason=retry_reason),
    )
    retry_id = str(retried.json()["id"])
    audit = await request(
        app,
        "GET",
        "/api/v1/audit-events",
        params={
            "domain": "inventory",
            "event_type": "inventory_sync_retry_requested",
        },
    )
    searches = [
        await request(
            app,
            "GET",
            "/api/v1/audit-events",
            params={"domain": "inventory", "q": marker},
        )
        for marker in (
            "retry-audit-private-source",
            retry_key,
            retry_reason,
        )
    ]

    assert retried.status_code == 200
    assert retried.json()["status"] == "completed"
    assert audit.status_code == 200
    assert audit.json()["total"] == 1
    event = audit.json()["items"][0]
    assert event["resource_type"] == "inventory_sync_run"
    assert event["resource_id"] == retry_id
    assert event["resource_name"] == "库存同步运行"
    assert event["summary"] == "库存同步受控重试"
    assert event["detail"] == "库存同步受控重试请求已持久化"
    assert all(search.json()["total"] == 0 for search in searches)
    for forbidden in (
        "retry-audit-private-source",
        retry_key,
        retry_reason,
        "库存快照",
    ):
        assert forbidden not in audit.text


def test_legacy_sqlite_inventory_sync_schema_adds_retry_lineage_column(
    tmp_path: Path,
) -> None:
    """旧 SQLite 同步运行表自动补可空谱系列, 原运行和字段值保持不变."""
    database = tmp_path / "legacy-inventory-sync.db"
    now = "2026-12-31T00:00:00+00:00"
    with sqlite3.connect(database) as connection:
        connection.executescript(
            """
            CREATE TABLE inventory_sync_runs (
                id TEXT PRIMARY KEY,
                source TEXT NOT NULL,
                actor TEXT NOT NULL,
                idempotency_key TEXT NOT NULL UNIQUE,
                status TEXT NOT NULL,
                total_items INTEGER NOT NULL DEFAULT 0,
                applied_count INTEGER NOT NULL DEFAULT 0,
                unchanged_count INTEGER NOT NULL DEFAULT 0,
                skipped_count INTEGER NOT NULL DEFAULT 0,
                failed_count INTEGER NOT NULL DEFAULT 0,
                result_message TEXT,
                created_at TEXT NOT NULL,
                started_at TEXT,
                completed_at TEXT,
                updated_at TEXT NOT NULL
            );
            """
        )
        connection.execute(
            """
            INSERT INTO inventory_sync_runs (
                id, source, actor, idempotency_key, status,
                result_message, created_at, completed_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "legacy-sync-run",
                "legacy-erp",
                "历史运营",
                "legacy-key",
                "completed",
                "库存快照为空, 未应用任何库存规则",
                now,
                now,
                now,
            ),
        )

    store = InventorySyncStore(database)
    store.ensure_schema()
    with sqlite3.connect(database) as connection:
        columns = {
            str(row[1])
            for row in connection.execute("PRAGMA table_info(inventory_sync_runs)").fetchall()
        }
        migrated = connection.execute(
            "SELECT id, retry_of_run_id FROM inventory_sync_runs WHERE id = ?",
            ("legacy-sync-run",),
        ).fetchone()

    assert "retry_of_run_id" in columns
    assert migrated == ("legacy-sync-run", None)
    assert store.list_runs(limit=20, offset=0).total == 1
    filtered = store.list_runs(
        limit=20,
        offset=0,
        source="legacy-erp",
        status=InventorySyncRunStatus.COMPLETED,
        retry_only=False,
    )
    assert filtered.total == 1
    assert [item.id for item in filtered.items] == ["legacy-sync-run"]
    assert store.get_run("legacy-sync-run").retry_of_run_id is None
