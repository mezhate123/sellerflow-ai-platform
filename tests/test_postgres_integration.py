"""PostgreSQL 集成测试: 仅在显式提供隔离测试库时运行, 普通 CI 不依赖外部容器."""

import os

import httpx
import psycopg
import pytest
from alembic import command
from alembic.config import Config
from psycopg import sql

from sellerflow.auth.models import Role
from sellerflow.auth.store import AuthStore
from sellerflow.execution.sandbox import SandboxPlatformAdapter
from sellerflow.execution.store import ExecutionStore
from sellerflow.inventory_sync.models import InventorySourceItem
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

TEST_DATABASE_URL = os.getenv("SELLERFLOW_TEST_DATABASE_URL")
PASSWORD = "postgres-integration-password"
RESET_PASSWORD = "postgres-reset-password"
SOURCE = {
    "sku": "PG-BTL-001",
    "product_name": "PostgreSQL 测试保温杯",
    "target_marketplace": "amazon_us",
    "source_text": "品牌: ExampleBrand\n材质: 304 stainless steel",
}

pytestmark = pytest.mark.skipif(
    not TEST_DATABASE_URL,
    reason="设置 SELLERFLOW_TEST_DATABASE_URL 后才运行 PostgreSQL 集成测试",
)


class FakeGenerator:
    """返回可核验固定草稿, 不访问真实模型."""

    @property
    def model_name(self) -> str:
        """返回固定模型名称."""
        return "postgres-fake-model"

    async def generate(self, source: ProductSource) -> GeneratedListingContent:
        """生成与原文一致的简单事实和草稿."""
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
                title=GroundedText(text="ExampleBrand Bottle", source_fields=["brand"]),
                key_points=[GroundedText(text="Steel bottle.", source_fields=["material"])],
                description=GroundedText(text="A steel bottle.", source_fields=["material"]),
                search_terms=["steel bottle"],
                attributes=[
                    DraftAttribute(
                        name="material", value="304 stainless steel", source_fields=["material"]
                    )
                ],
            ),
        )


class PostgresInventoryAdapter:
    """返回固定补货快照并记录调用次数, 验证 PostgreSQL 上的库存同步闭环."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    async def fetch_inventory(self, *, sync_run_id: str) -> list[InventorySourceItem]:
        """记录运行编号并返回一条补货库存事实."""
        self.calls.append(sync_run_id)
        return [InventorySourceItem(sku="PG-BTL-001", quantity=5)]


def reset_database(url: str) -> None:
    """清空隔离测试库中的业务表, 防止测试数据或序列影响结果."""
    tables = [
        "alembic_version",
        "auth_login_attempts",
        "auth_events",
        "auth_sessions",
        "auth_users",
        "inventory_rule_versions",
        "inventory_sync_events",
        "inventory_sync_items",
        "inventory_sync_runs",
        "audit_events",
        "inventory_observations",
        "execution_events",
        "execution_actions",
        "platform_executions",
        "listing_rule_feedback_dispositions",
        "review_sla_notifications",
        "listing_task_events",
        "listing_task_versions",
        "listing_tasks",
    ]
    with psycopg.connect(url, autocommit=True) as connection:
        for table in tables:
            connection.execute(
                sql.SQL("DROP TABLE IF EXISTS {} CASCADE").format(sql.Identifier(table))
            )


@pytest.mark.asyncio
async def test_postgres_full_business_flow_uses_real_database() -> None:
    """真实 PostgreSQL 完成建表、审核版本、审批、执行、库存、规则和审计链路."""
    assert TEST_DATABASE_URL is not None
    reset_database(TEST_DATABASE_URL)

    inventory_adapter = PostgresInventoryAdapter()
    app = create_app(
        generator=FakeGenerator(),
        task_store=ReviewTaskStore(TEST_DATABASE_URL),
        execution_store=ExecutionStore(TEST_DATABASE_URL),
        platform_adapter=SandboxPlatformAdapter(),
        inventory_source_adapter=inventory_adapter,
    )
    auth = AuthStore(TEST_DATABASE_URL)
    auth.create_user("pgadmin", "数据库管理员", PASSWORD, Role.ADMIN)
    reviewer_user = auth.create_user("pgreviewer", "数据库审核员", PASSWORD, Role.REVIEWER)
    feedback_id: int | None = None
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as admin:
        login = await admin.post(
            "/api/v1/auth/login", json={"username": "pgadmin", "password": PASSWORD}
        )
        assert login.status_code == 200
        csrf = login.json()["csrf_token"]
        created = await admin.post(
            "/api/v1/listing-drafts", json=SOURCE, headers={"X-CSRF-Token": csrf}
        )
        assert created.status_code == 200
        task = created.json()
        assert task["priority"] == "normal"
        assert task["due_at"] is None
        planned = await admin.patch(
            f"/api/v1/listing-drafts/{task['id']}/plan",
            json={"priority": "urgent", "due_at": "2099-01-01T08:00:00+08:00"},
            headers={"X-CSRF-Token": csrf},
        )
        assert planned.status_code == 200
        assert planned.json()["priority"] == "urgent"
        assert planned.json()["due_at"] == "2099-01-01T00:00:00Z"
        assert planned.json()["is_overdue"] is False
        assert planned.json()["history"][-1]["event_type"] == "plan_updated"
        assert planned.json()["history"][-1]["actor"] == "数据库管理员 (pgadmin)"
        queue = await admin.get(
            "/api/v1/listing-drafts",
            params={
                "q": "pg-btl",
                "data_source": "constructed_sample",
                "has_missing_fields": "true",
                "priority": "urgent",
                "overdue": "false",
                "sort": "due_asc",
            },
        )
        assert queue.status_code == 200
        assert queue.json()["total"] == 1
        assert queue.json()["items"][0]["sku"] == "PG-BTL-001"
        assert queue.json()["items"][0]["is_overdue"] is False
        edited_draft = dict(task["draft"])
        edited_draft["title"] = {"text": "PostgreSQL Updated Bottle", "source_fields": ["brand"]}
        edited = await admin.patch(
            f"/api/v1/listing-drafts/{task['id']}",
            json={"editor_name": "伪造", "draft": edited_draft},
            headers={"X-CSRF-Token": csrf},
        )
        assert edited.status_code == 200
        assert edited.json()["history"][-1]["actor"] == "数据库管理员 (pgadmin)"
        self_approval = await admin.post(
            f"/api/v1/listing-drafts/{task['id']}/review",
            json={"action": "approve", "reviewer_name": "伪造"},
            headers={"X-CSRF-Token": csrf},
        )
        assert self_approval.status_code == 409
        restored = await admin.post(
            f"/api/v1/listing-drafts/{task['id']}/versions/1/restore",
            json={"reason": "PostgreSQL 集成验证历史恢复"},
            headers={"X-CSRF-Token": csrf},
        )
        assert restored.status_code == 200
        assert restored.json()["current_version"] == 3
        assert restored.json()["history"][-1]["restored_from_version"] == 1

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as reviewer:
        login = await reviewer.post(
            "/api/v1/auth/login", json={"username": "pgreviewer", "password": PASSWORD}
        )
        reviewer_csrf = login.json()["csrf_token"]
        approved = await reviewer.post(
            f"/api/v1/listing-drafts/{task['id']}/review",
            json={"action": "approve", "reviewer_name": "伪造"},
            headers={"X-CSRF-Token": reviewer_csrf},
        )
        assert approved.status_code == 200
        exported = await reviewer.get(
            f"/api/v1/listing-drafts/{task['id']}/export", params={"format": "json"}
        )
        assert exported.status_code == 200
        assert exported.json()["listing"]["title"] == "ExampleBrand Bottle"
        assert exported.json()["approved_by"] == "数据库审核员 (pgreviewer)"
        batch_exported = await reviewer.post(
            "/api/v1/listing-drafts/batch-export",
            json={"task_ids": [task["id"]], "export_format": "json"},
            headers={"X-CSRF-Token": reviewer_csrf},
        )
        assert batch_exported.status_code == 200
        assert batch_exported.json()["item_count"] == 1
        versions = await reviewer.get(f"/api/v1/listing-drafts/{task['id']}/versions")
        assert versions.status_code == 200
        assert [item["version"] for item in versions.json()["versions"]] == [1, 2, 3]
        assert versions.json()["versions"][2]["events"][0]["restored_from_version"] == 1
        version_two = await reviewer.get(f"/api/v1/listing-drafts/{task['id']}/versions/2")
        assert version_two.status_code == 200
        assert version_two.json()["draft"]["title"]["text"] == "PostgreSQL Updated Bottle"
        issue_id = approved.json()["review"]["issues"][0]["id"]
        feedback = await reviewer.post(
            f"/api/v1/listing-drafts/{task['id']}/feedback/issues",
            json={
                "issue_id": issue_id,
                "classification": "false_positive",
                "note": "PostgreSQL 集成验证审核人反馈",
            },
            headers={"X-CSRF-Token": reviewer_csrf},
        )
        assert feedback.status_code == 200
        feedback_id = feedback.json()["issue_accuracy_feedback"][-1]["id"]

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as admin:
        login = await admin.post(
            "/api/v1/auth/login", json={"username": "pgadmin", "password": PASSWORD}
        )
        csrf = login.json()["csrf_token"]
        submitted = await admin.post(
            "/api/v1/executions/listings",
            json={
                "listing_task_id": task["id"],
                "platform": "sandbox",
                "idempotency_key": "pg-submit",
                "actor": "伪造",
            },
            headers={"X-CSRF-Token": csrf},
        )
        assert submitted.status_code == 200
        execution_id = submitted.json()["id"]
        paused = await admin.post(
            f"/api/v1/executions/{execution_id}/inventory",
            json={"quantity": 0, "idempotency_key": "pg-stock", "actor": "伪造"},
            headers={"X-CSRF-Token": csrf},
        )
        assert paused.json()["status"] == "paused"
        sync_payload = {
            "idempotency_key": "pg-inventory-sync",
            "source": "postgres.warehouse",
            "actor": "伪造",
        }
        synced = await admin.post(
            "/api/v1/inventory-sync/runs",
            json=sync_payload,
            headers={"X-CSRF-Token": csrf},
        )
        assert synced.status_code == 200
        assert synced.json()["status"] == "completed"
        assert synced.json()["actor"] == "数据库管理员 (pgadmin)"
        assert synced.json()["items"][0]["decision"] == "auto_resumed"
        replayed = await admin.post(
            "/api/v1/inventory-sync/runs",
            json=sync_payload,
            headers={"X-CSRF-Token": csrf},
        )
        assert replayed.status_code == 200
        assert replayed.json()["id"] == synced.json()["id"]
        assert len(inventory_adapter.calls) == 1
        rule = await admin.put(
            "/api/v1/inventory-rules/sandbox-low-stock-pause",
            json={
                "expected_version": 1,
                "enabled": True,
                "threshold": 2,
                "actor": "伪造",
                "reason": "PostgreSQL 集成验证",
                "idempotency_key": "pg-rule-update",
            },
            headers={"X-CSRF-Token": csrf},
        )
        assert rule.status_code == 200
        assert rule.json()["current"]["version"] == 2
        assert feedback_id is not None
        triaged = await admin.post(
            f"/api/v1/rule-feedback/issue_accuracy/{feedback_id}/dispositions",
            json={"decision": "accepted", "note": "PostgreSQL 集成验证管理员处置"},
            headers={"X-CSRF-Token": csrf},
        )
        assert triaged.status_code == 200
        assert triaged.json()["latest_disposition"]["actor"] == "数据库管理员 (pgadmin)"
        audit = await admin.get("/api/v1/audit-events", params={"limit": 100})
        assert audit.status_code == 200
        assert audit.json()["total"] >= 10
        assert any(item["event_type"] == "rule_feedback_triaged" for item in audit.json()["items"])
        assert any(
            item["event_type"] == "inventory_sync_completed" for item in audit.json()["items"]
        )
        domains = {item["domain"] for item in audit.json()["items"]}
        assert {"review", "execution", "inventory", "rules", "auth"}.issubset(domains)

        reviewer_before_reset = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        )
        old_reviewer_login = await reviewer_before_reset.post(
            "/api/v1/auth/login", json={"username": "pgreviewer", "password": PASSWORD}
        )
        assert old_reviewer_login.status_code == 200
        anonymous = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        )
        for attempt in range(1, 6):
            failure = await anonymous.post(
                "/api/v1/auth/login",
                json={"username": "pgreviewer", "password": "wrong-password"},
            )
            assert failure.status_code == (429 if attempt == 5 else 401)
        reset_password = await admin.post(
            f"/api/v1/auth/users/{reviewer_user.id}/reset-password",
            json={"new_password": RESET_PASSWORD, "reason": "PostgreSQL 集成验证重置"},
            headers={"X-CSRF-Token": csrf},
        )
        assert reset_password.status_code == 200
        assert (await reviewer_before_reset.get("/api/v1/auth/session")).status_code == 401
        old_password_login = await anonymous.post(
            "/api/v1/auth/login", json={"username": "pgreviewer", "password": PASSWORD}
        )
        new_password_login = await anonymous.post(
            "/api/v1/auth/login",
            json={"username": "pgreviewer", "password": RESET_PASSWORD},
        )
        assert old_password_login.status_code == 401
        assert new_password_login.status_code == 200
        password_audit = await admin.get(
            "/api/v1/audit-events",
            params={"domain": "auth", "event_type": "password_reset"},
        )
        assert password_audit.json()["total"] == 1
        assert "PostgreSQL 集成验证重置" in password_audit.json()["items"][0]["detail"]
        assert RESET_PASSWORD not in str(password_audit.json())
        await reviewer_before_reset.aclose()
        await anonymous.aclose()
    reset_database(TEST_DATABASE_URL)


def test_postgres_alembic_upgrade_downgrade_and_reapply(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """隔离 PostgreSQL 可从空库升级、完整降级回滚并再次升级到同一 head."""
    assert TEST_DATABASE_URL is not None
    reset_database(TEST_DATABASE_URL)
    monkeypatch.setenv("SELLERFLOW_DATABASE_URL", TEST_DATABASE_URL)
    config = Config("alembic.ini")
    command.upgrade(config, "20261231_0003")
    with psycopg.connect(TEST_DATABASE_URL) as connection:
        connection.execute(
            "INSERT INTO listing_tasks ("
            "id, sku, product_name, target_marketplace, source_text, status, "
            "generator_model, current_version, created_at, updated_at"
            ") VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (
                "legacy-before-provenance",
                "OLD-1",
                "迁移前任务",
                "amazon_us",
                "构造资料",
                "needs_review",
                "fake-model",
                1,
                "2026-12-30T00:00:00+00:00",
                "2026-12-30T00:00:00+00:00",
            ),
        )
    command.upgrade(config, "head")
    with psycopg.connect(TEST_DATABASE_URL) as connection:
        version = connection.execute("SELECT version_num FROM alembic_version").fetchone()
        assert version == ("20261231_0013",)
        login_attempt_columns = {
            str(row[0])
            for row in connection.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = 'auth_login_attempts'"
            ).fetchall()
        }
        assert "username" in login_attempt_columns
        inventory_sync_tables = {
            str(row[0])
            for row in connection.execute(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema = 'public' "
                "AND table_name LIKE 'inventory_sync_%'"
            ).fetchall()
        }
        assert inventory_sync_tables == {
            "inventory_sync_runs",
            "inventory_sync_items",
            "inventory_sync_events",
        }
        inventory_sync_columns = {
            str(row[0])
            for row in connection.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = 'inventory_sync_runs'"
            ).fetchall()
        }
        assert "retry_of_run_id" in inventory_sync_columns
        migrated = connection.execute(
            "SELECT data_source, trial_cohort, priority, due_at FROM listing_tasks "
            "WHERE id = 'legacy-before-provenance'"
        ).fetchone()
        # 无法追认来源的旧任务必须保持历史未分类, 不能被计为真实试用.
        assert migrated == ("legacy_unclassified", None, "normal", None)
    command.downgrade(config, "base")
    with psycopg.connect(TEST_DATABASE_URL) as connection:
        remaining = connection.execute(
            "SELECT COUNT(*) FROM information_schema.tables "
            "WHERE table_schema = 'public' AND table_name LIKE 'listing_%'"
        ).fetchone()
        assert remaining == (0,)
        remaining_sync = connection.execute(
            "SELECT COUNT(*) FROM information_schema.tables "
            "WHERE table_schema = 'public' AND table_name LIKE 'inventory_sync_%'"
        ).fetchone()
        assert remaining_sync == (0,)
    command.upgrade(config, "head")
    reset_database(TEST_DATABASE_URL)
