"""审核 SLA 站内提醒的持久化、接收人解析和幂等扫描实现."""

import hashlib
import sqlite3
from collections.abc import Generator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

from sellerflow.auth.models import Role, User
from sellerflow.database import DatabaseTarget, database_connection
from sellerflow.listing.review_sla_models import (
    ReviewSlaNotificationListResponse,
    ReviewSlaNotificationRecord,
    ReviewSlaNotificationType,
    ReviewSlaScanResponse,
)
from sellerflow.listing.task_store import ReviewTaskStore

_SCHEMA = """
CREATE TABLE IF NOT EXISTS review_sla_notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT NOT NULL,
    recipient_user_id TEXT NOT NULL,
    recipient_name TEXT NOT NULL,
    notification_type TEXT NOT NULL CHECK (
        notification_type IN ('upcoming', 'overdue', 'escalated')
    ),
    due_at TEXT NOT NULL,
    triggered_at TEXT NOT NULL,
    created_by TEXT NOT NULL,
    idempotency_key TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    message TEXT NOT NULL,
    read_at TEXT,
    FOREIGN KEY (task_id) REFERENCES listing_tasks(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_review_sla_notifications_recipient
    ON review_sla_notifications(recipient_user_id, read_at, triggered_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_review_sla_notifications_task
    ON review_sla_notifications(task_id, notification_type, due_at);
"""

_ACTIVE_TASK_STATUSES = ("needs_review", "returned")


class ReviewSlaNotificationNotFoundError(Exception):
    """通知不存在或不属于当前用户时抛出, 对调用方统一表现为 404."""


def _utc_now() -> datetime:
    """返回带时区的当前 UTC 时间, 供扫描和已读操作统一使用."""
    return datetime.now(UTC)


def _parse_datetime(value: str) -> datetime:
    """解析数据库中的 ISO 时间并补齐 UTC 时区, 兼容无时区旧数据."""
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _format_due_at(value: datetime) -> str:
    """把截止时间稳定格式化为中文通知中的 UTC 分钟精度文本."""
    return value.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")


def _idempotency_key(
    task_id: str,
    notification_type: ReviewSlaNotificationType,
    due_at: datetime,
    recipient_user_id: str,
) -> str:
    """生成不含敏感正文的固定长度幂等键; 截止时间变化会自然开启新周期."""
    raw = "|".join(
        (
            task_id,
            notification_type.value,
            due_at.astimezone(UTC).isoformat(),
            recipient_user_id,
        )
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _notification_copy(
    notification_type: ReviewSlaNotificationType,
    sku: str,
    due_at: datetime,
) -> tuple[str, str]:
    """只使用 SKU 与截止时间生成固定模板, 不读取商品名称、原文或提示词."""
    due_label = _format_due_at(due_at)
    if notification_type is ReviewSlaNotificationType.UPCOMING:
        return "审核任务即将到期", f"任务 {sku} 将于 {due_label} 到期。请及时完成审核。"
    if notification_type is ReviewSlaNotificationType.OVERDUE:
        return "审核任务已逾期", f"任务 {sku} 已超过截止时间 {due_label}。请尽快处理。"
    return "审核任务逾期升级", f"任务 {sku} 已逾期超过升级阈值。请管理员优先跟进。"


class ReviewSlaStore:
    """维护审核 SLA 站内提醒; 扫描只追加通知, 不改任务状态或负责人."""

    def __init__(self, database_target: DatabaseTarget) -> None:
        """保存与其他领域存储共享的 SQLite 路径或 PostgreSQL URL."""
        self._database_target = database_target

    @property
    def database_target(self) -> DatabaseTarget:
        """返回共享数据库目标, 供审计服务和测试确认数据归属."""
        return self._database_target

    def ensure_schema(self) -> None:
        """先在 SQLite 补齐任务表, 再确保 SLA 通知表存在, 兼容旧试运行库."""
        ReviewTaskStore(self._database_target).ensure_schema()
        with self._connection():
            pass

    @contextmanager
    def _connection(self) -> Generator[sqlite3.Connection, None, None]:
        """打开共享数据库并确保 SLA 表存在, PostgreSQL 结构仍由 Alembic 管理."""
        with database_connection(self._database_target) as connection:
            connection.executescript(_SCHEMA)
            yield connection

    @contextmanager
    def _transaction(self) -> Generator[sqlite3.Connection, None, None]:
        """开启写事务并确保失败回滚, 让同批通知要么完整写入要么全部撤销."""
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                yield connection
            except BaseException:
                connection.execute("ROLLBACK")
                raise
            else:
                connection.execute("COMMIT")

    def scan(
        self,
        *,
        upcoming_minutes: int,
        escalation_minutes: int,
        users: Sequence[User],
        fallback_user: User,
        auth_enabled: bool,
        now: datetime | None = None,
    ) -> ReviewSlaScanResponse:
        """按服务端时间扫描活动任务并幂等生成站内提醒.

        仅待审核或已退回且有截止时间的任务参与; 每个任务最多命中一个阶段.
        接收人规则在写入前确定, 通知和固定模板文案在同一事务落库.
        """
        scanned_at = (now or _utc_now()).astimezone(UTC)
        upcoming_window = timedelta(minutes=upcoming_minutes)
        escalation_window = timedelta(minutes=escalation_minutes)
        # 先初始化任务表, 防止全新 SQLite 文件首次扫描因缺少 listing_tasks 失败.
        self.ensure_schema()
        with self._transaction() as connection:
            task_rows = connection.execute(
                """
                SELECT id, sku, assigned_reviewer_id, due_at
                FROM listing_tasks
                WHERE status IN (?, ?) AND due_at IS NOT NULL
                ORDER BY due_at ASC, id ASC
                """,
                _ACTIVE_TASK_STATUSES,
            ).fetchall()
            created_by_type = {
                ReviewSlaNotificationType.UPCOMING: 0,
                ReviewSlaNotificationType.OVERDUE: 0,
                ReviewSlaNotificationType.ESCALATED: 0,
            }
            created_total = 0
            skipped_total = 0
            for row in task_rows:
                due_at = _parse_datetime(str(row["due_at"]))
                notification_type = self._classify(
                    due_at,
                    scanned_at,
                    upcoming_window,
                    escalation_window,
                )
                if notification_type is None:
                    continue
                recipients = self._recipients(
                    notification_type,
                    str(row["assigned_reviewer_id"])
                    if row["assigned_reviewer_id"] is not None
                    else None,
                    users,
                    fallback_user,
                    auth_enabled,
                )
                title, message = _notification_copy(
                    notification_type,
                    str(row["sku"]),
                    due_at,
                )
                for recipient in recipients:
                    key = _idempotency_key(
                        str(row["id"]),
                        notification_type,
                        due_at,
                        recipient.id,
                    )
                    cursor = connection.execute(
                        """
                        INSERT OR IGNORE INTO review_sla_notifications (
                            task_id, recipient_user_id, recipient_name, notification_type,
                            due_at, triggered_at, created_by, idempotency_key, title, message
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            str(row["id"]),
                            recipient.id,
                            recipient.display_name,
                            notification_type.value,
                            due_at.isoformat(),
                            scanned_at.isoformat(),
                            fallback_user.audit_actor,
                            key,
                            title,
                            message,
                        ),
                    )
                    if cursor.rowcount > 0:
                        created_total += 1
                        created_by_type[notification_type] += 1
                    else:
                        skipped_total += 1
        return ReviewSlaScanResponse(
            scanned_at=scanned_at,
            scanned_tasks=len(task_rows),
            created_notifications=created_total,
            skipped_notifications=skipped_total,
            upcoming_notifications=created_by_type[ReviewSlaNotificationType.UPCOMING],
            overdue_notifications=created_by_type[ReviewSlaNotificationType.OVERDUE],
            escalated_notifications=created_by_type[ReviewSlaNotificationType.ESCALATED],
        )

    def list_notifications(
        self,
        recipient_user_id: str,
        *,
        unread_only: bool = False,
        limit: int = 20,
        offset: int = 0,
    ) -> ReviewSlaNotificationListResponse:
        """只返回指定用户自己的通知, 从未读过滤后总数与全局未读计数分开."""
        with self._connection() as connection:
            unread_row = connection.execute(
                "SELECT COUNT(*) AS total FROM review_sla_notifications "
                "WHERE recipient_user_id = ? AND read_at IS NULL",
                (recipient_user_id,),
            ).fetchone()
            where = "recipient_user_id = ?"
            parameters: list[object] = [recipient_user_id]
            if unread_only:
                where += " AND read_at IS NULL"
            count_row = connection.execute(
                # 条件片段仅为本模块固定文本, 用户值通过占位符绑定.
                f"SELECT COUNT(*) AS total FROM review_sla_notifications WHERE {where}",  # noqa: S608
                parameters,
            ).fetchone()
            rows = connection.execute(
                # 排序字段固定, 分页使用参数绑定.
                f"""
                SELECT id, task_id, notification_type, due_at, triggered_at,
                       title, message, read_at
                FROM review_sla_notifications
                WHERE {where}
                ORDER BY triggered_at DESC, id DESC
                LIMIT ? OFFSET ?
                """,  # noqa: S608
                [*parameters, limit, offset],
            ).fetchall()
        return ReviewSlaNotificationListResponse(
            items=[self._build_record(row) for row in rows],
            total=int(count_row["total"]) if count_row is not None else 0,
            unread_count=int(unread_row["total"]) if unread_row is not None else 0,
            limit=limit,
            offset=offset,
        )

    def mark_read(
        self,
        notification_id: int,
        recipient_user_id: str,
        *,
        now: datetime | None = None,
    ) -> ReviewSlaNotificationRecord:
        """由接收人幂等标记已读; 非接收人按不存在处理, 避免泄露通知归属."""
        read_at = (now or _utc_now()).astimezone(UTC)
        with self._transaction() as connection:
            row = connection.execute(
                "SELECT id, task_id, notification_type, due_at, triggered_at, "
                "title, message, read_at FROM review_sla_notifications "
                "WHERE id = ? AND recipient_user_id = ?",
                (notification_id, recipient_user_id),
            ).fetchone()
            if row is None:
                raise ReviewSlaNotificationNotFoundError("站内提醒不存在")
            if row["read_at"] is None:
                connection.execute(
                    "UPDATE review_sla_notifications SET read_at = ? "
                    "WHERE id = ? AND recipient_user_id = ? AND read_at IS NULL",
                    (read_at.isoformat(), notification_id, recipient_user_id),
                )
                row = connection.execute(
                    "SELECT id, task_id, notification_type, due_at, triggered_at, "
                    "title, message, read_at FROM review_sla_notifications WHERE id = ?",
                    (notification_id,),
                ).fetchone()
        if row is None:
            raise ReviewSlaNotificationNotFoundError("站内提醒不存在")
        return self._build_record(row)

    @staticmethod
    def _classify(
        due_at: datetime,
        now: datetime,
        upcoming_window: timedelta,
        escalation_window: timedelta,
    ) -> ReviewSlaNotificationType | None:
        """按精确边界归类一个任务; 恰好到期仍算即将到期, 恰达阈值即升级."""
        if now <= due_at <= now + upcoming_window:
            return ReviewSlaNotificationType.UPCOMING
        if due_at < now:
            if now - due_at >= escalation_window:
                return ReviewSlaNotificationType.ESCALATED
            return ReviewSlaNotificationType.OVERDUE
        return None

    @staticmethod
    def _recipients(
        notification_type: ReviewSlaNotificationType,
        assignee_user_id: str | None,
        users: Sequence[User],
        fallback_user: User,
        auth_enabled: bool,
    ) -> list[User]:
        """解析启用管理员/审核员接收人; 升级时合并负责人和管理员并去重."""
        if not auth_enabled:
            return [fallback_user]
        active_eligible = {
            user.id: user
            for user in users
            if user.active and user.role in {Role.ADMIN, Role.REVIEWER}
        }
        active_admins = [user for user in active_eligible.values() if user.role is Role.ADMIN]
        assigned = active_eligible.get(assignee_user_id) if assignee_user_id is not None else None
        recipients: dict[str, User] = {}
        if notification_type is ReviewSlaNotificationType.ESCALATED:
            if assigned is not None:
                recipients[assigned.id] = assigned
            for admin in active_admins:
                recipients[admin.id] = admin
        elif assigned is not None:
            recipients[assigned.id] = assigned
        else:
            for admin in active_admins:
                recipients[admin.id] = admin
        return list(recipients.values()) or [fallback_user]

    @staticmethod
    def _build_record(row: sqlite3.Row) -> ReviewSlaNotificationRecord:
        """把数据库行还原为当前用户的强类型提醒记录."""
        return ReviewSlaNotificationRecord(
            id=int(row["id"]),
            task_id=str(row["task_id"]),
            notification_type=ReviewSlaNotificationType(str(row["notification_type"])),
            due_at=_parse_datetime(str(row["due_at"])),
            triggered_at=_parse_datetime(str(row["triggered_at"])),
            title=str(row["title"]),
            message=str(row["message"]),
            read_at=(_parse_datetime(str(row["read_at"])) if row["read_at"] is not None else None),
        )
