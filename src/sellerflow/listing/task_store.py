"""审核任务的 SQLite 持久化存储与操作历史记录."""

import json
import sqlite3
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, cast
from uuid import uuid4

from pydantic import TypeAdapter
from pydantic_settings import BaseSettings, SettingsConfigDict

from sellerflow.database import DatabaseTarget, database_connection, is_postgres_target
from sellerflow.listing.errors import (
    InvalidTaskPlanError,
    InvalidTaskStateError,
    ListingTaskNotFoundError,
)
from sellerflow.listing.models import (
    IssueResolution,
    ListingDataSource,
    ListingDraft,
    ListingDraftResponse,
    ListingFact,
    ProductSource,
    ReviewReport,
    TargetMarketplace,
)
from sellerflow.listing.rule_feedback_models import (
    RuleFeedbackDecision,
    RuleFeedbackDispositionRecord,
    RuleFeedbackItem,
    RuleFeedbackKind,
    RuleFeedbackListResponse,
)
from sellerflow.listing.task_models import (
    BatchTaskAssignmentRequest,
    IssueAccuracyFeedbackRecord,
    ListingTaskDetail,
    ListingTaskListResponse,
    ListingTaskPriority,
    ListingTaskStatus,
    ListingTaskSummary,
    ListingVersionDetail,
    ListingVersionHistoryResponse,
    ListingVersionSummary,
    MissedIssueReportRecord,
    PersonalWorkMention,
    PersonalWorkSummary,
    PersonalWorkTask,
    ReviewAction,
    ReviewAuditEvent,
    ReviewDecisionRequest,
    ReviewEventType,
    TaskCommentMention,
    TaskCommentRecord,
    TaskPlanUpdateRequest,
    TaskSort,
)


class TaskStoreSettings(BaseSettings):
    """审核任务数据库配置, 从环境变量或本地 .env 读取."""

    model_config = SettingsConfigDict(
        env_prefix="SELLERFLOW_", env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    # 默认保存在项目 data 目录, 该目录已被 Git 忽略, 避免把本地业务数据提交到仓库.
    database_path: Path = Path("data/sellerflow.db")
    # 设置后优先连接 PostgreSQL; 未设置时继续使用本地 SQLite 文件.
    database_url: str | None = None


# 第一版使用 SQLite 保存本地试运行数据; 表结构把任务、版本和事件分开, 方便以后替换数据库.
_SCHEMA = """
CREATE TABLE IF NOT EXISTS listing_tasks (
    id TEXT PRIMARY KEY,
    sku TEXT NOT NULL,
    product_name TEXT NOT NULL,
    target_marketplace TEXT NOT NULL,
    data_source TEXT NOT NULL DEFAULT 'constructed_sample' CHECK (
        data_source IN ('real_trial', 'constructed_sample', 'test', 'legacy_unclassified')
    ),
    trial_cohort TEXT,
    assigned_reviewer_id TEXT,
    assigned_reviewer_name TEXT,
    assigned_at TEXT,
    assigned_by TEXT,
    source_text TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('needs_review', 'approved', 'returned')),
    priority TEXT NOT NULL DEFAULT 'normal' CHECK (
        priority IN ('low', 'normal', 'high', 'urgent')
    ),
    due_at TEXT,
    generator_model TEXT NOT NULL,
    current_version INTEGER NOT NULL,
    approved_version INTEGER,
    reviewer_name TEXT,
    reviewed_at TEXT,
    review_comment TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS listing_task_versions (
    task_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    facts_json TEXT NOT NULL,
    draft_json TEXT NOT NULL,
    review_json TEXT NOT NULL,
    author_type TEXT NOT NULL CHECK (author_type IN ('ai', 'human')),
    author_name TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (task_id, version),
    FOREIGN KEY (task_id) REFERENCES listing_tasks(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS listing_task_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT NOT NULL,
    event_type TEXT NOT NULL CHECK (
        event_type IN (
            'created', 'draft_edited', 'approved', 'returned', 'reopened',
            'assigned', 'unassigned', 'plan_updated'
        )
    ),
    actor TEXT NOT NULL,
    version INTEGER NOT NULL,
    occurred_at TEXT NOT NULL,
    details_json TEXT NOT NULL,
    FOREIGN KEY (task_id) REFERENCES listing_tasks(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_listing_tasks_status_updated
    ON listing_tasks(status, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_listing_task_events_task
    ON listing_task_events(task_id, id);
CREATE INDEX IF NOT EXISTS idx_listing_task_events_occurred
    ON listing_task_events(occurred_at DESC, id DESC);
CREATE TABLE IF NOT EXISTS listing_task_issue_resolutions (
    task_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    issue_id TEXT NOT NULL,
    decision TEXT NOT NULL CHECK (decision IN ('accepted_risk', 'not_applicable')),
    reason TEXT NOT NULL,
    actor TEXT NOT NULL,
    resolved_at TEXT NOT NULL,
    PRIMARY KEY (task_id, version, issue_id),
    FOREIGN KEY (task_id) REFERENCES listing_tasks(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS listing_issue_accuracy_feedback (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    issue_id TEXT NOT NULL,
    classification TEXT NOT NULL CHECK (classification IN ('confirmed', 'false_positive')),
    note TEXT NOT NULL,
    actor TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    FOREIGN KEY (task_id) REFERENCES listing_tasks(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_listing_issue_feedback_task
    ON listing_issue_accuracy_feedback(task_id, version, id DESC);

CREATE TABLE IF NOT EXISTS listing_missed_issue_reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    category TEXT NOT NULL CHECK (category IN ('missing_field', 'risk_claim', 'other')),
    section TEXT NOT NULL CHECK (
        section IN (
            'source', 'facts', 'title', 'key_points', 'description',
            'search_terms', 'attributes', 'other'
        )
    ),
    excerpt TEXT,
    note TEXT NOT NULL,
    actor TEXT NOT NULL,
    reported_at TEXT NOT NULL,
    FOREIGN KEY (task_id) REFERENCES listing_tasks(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_listing_missed_reports_task
    ON listing_missed_issue_reports(task_id, id DESC);

CREATE TABLE IF NOT EXISTS listing_rule_feedback_dispositions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT NOT NULL,
    feedback_kind TEXT NOT NULL CHECK (
        feedback_kind IN ('issue_accuracy', 'missed_issue')
    ),
    feedback_id INTEGER NOT NULL,
    task_version INTEGER NOT NULL,
    decision TEXT NOT NULL CHECK (decision IN ('accepted', 'rejected')),
    note TEXT NOT NULL,
    actor TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    FOREIGN KEY (task_id) REFERENCES listing_tasks(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_listing_rule_feedback_disposition_item
    ON listing_rule_feedback_dispositions(task_id, feedback_kind, feedback_id, id DESC);

CREATE TABLE IF NOT EXISTS listing_task_comments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    author_id TEXT NOT NULL,
    author_name TEXT NOT NULL,
    body TEXT NOT NULL,
    mentions_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    resolved_at TEXT,
    resolved_by_id TEXT,
    resolved_by_name TEXT,
    resolution_note TEXT,
    FOREIGN KEY (task_id) REFERENCES listing_tasks(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_listing_task_comments_task
    ON listing_task_comments(task_id, id);
"""

# 数据库里的 facts_json 是事实数组, 用 Pydantic 适配器恢复成强类型对象.
_FACT_LIST_ADAPTER: TypeAdapter[list[ListingFact]] = TypeAdapter(list[ListingFact])

# 排序和展示只使用这一处顺序, 避免前后端对 urgent/high 的先后理解不一致.
_PRIORITY_RANK: dict[ListingTaskPriority, int] = {
    ListingTaskPriority.LOW: 0,
    ListingTaskPriority.NORMAL: 1,
    ListingTaskPriority.HIGH: 2,
    ListingTaskPriority.URGENT: 3,
}
_PRIORITY_LABELS: dict[ListingTaskPriority, str] = {
    ListingTaskPriority.LOW: "低",
    ListingTaskPriority.NORMAL: "普通",
    ListingTaskPriority.HIGH: "高",
    ListingTaskPriority.URGENT: "紧急",
}
_SLA_ACTIVE_STATUSES = frozenset({ListingTaskStatus.NEEDS_REVIEW, ListingTaskStatus.RETURNED})


@dataclass(frozen=True)
class ListingTaskPreflightSnapshot:
    """发布前预检所需的最小审核任务投影, 不包含原文、事实或审核资料."""

    id: str
    status: str
    sku: str
    current_version: int
    approved_version: int | None
    draft_json: str | None


class TaskAssignmentPermissionError(Exception):
    """审核员尝试认领或释放不属于自己的任务时抛出, 对应 HTTP 403."""


def _utc_now() -> datetime:
    """返回带时区的 UTC 当前时间, 统一写入数据库的时间格式."""
    return datetime.now(UTC)


def _parse_datetime(value: str) -> datetime:
    """把数据库中的 ISO 时间字符串还原为带时区的 datetime."""
    return datetime.fromisoformat(value)


def _build_disposition_record(row: sqlite3.Row) -> RuleFeedbackDispositionRecord:
    """把数据库处置记录还原为强类型模型, 供任务详情和规则反馈队列共用."""
    return RuleFeedbackDispositionRecord(
        id=int(row["id"]),
        feedback_kind=RuleFeedbackKind(str(row["feedback_kind"])),
        feedback_id=int(row["feedback_id"]),
        task_version=int(row["task_version"]),
        decision=RuleFeedbackDecision(str(row["decision"])),
        note=str(row["note"]),
        actor=str(row["actor"]),
        recorded_at=_parse_datetime(str(row["recorded_at"])),
    )


def _latest_disposition_map(
    rows: list[sqlite3.Row],
) -> dict[tuple[RuleFeedbackKind, int], RuleFeedbackDispositionRecord]:
    """按反馈线索归并最新处置; 表只追加, 编号更大的记录代表更晚决定."""
    latest: dict[tuple[RuleFeedbackKind, int], RuleFeedbackDispositionRecord] = {}
    for row in rows:
        record = _build_disposition_record(row)
        key = (record.feedback_kind, record.feedback_id)
        current = latest.get(key)
        if current is None or record.id > current.id:
            latest[key] = record
    return latest


def _is_overdue(status: ListingTaskStatus, due_at: datetime | None, now: datetime) -> bool:
    """只对仍需运营处理的待审核/已退回任务计算逾期, 已批准定稿不继续累计 SLA."""
    return status in _SLA_ACTIVE_STATUSES and due_at is not None and due_at < now


def _format_plan_comment(
    old_priority: ListingTaskPriority,
    new_priority: ListingTaskPriority,
    old_due_at: datetime | None,
    new_due_at: datetime | None,
) -> str:
    """把计划前后值整理为运营可读的中文摘要, 原始值仍单独保存在事件 JSON."""

    def due_label(value: datetime | None) -> str:
        return "未设置" if value is None else value.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")

    changes: list[str] = []
    if old_priority is not new_priority:
        changes.append(
            f"优先级: {_PRIORITY_LABELS[old_priority]} → {_PRIORITY_LABELS[new_priority]}"
        )
    if old_due_at != new_due_at:
        changes.append(f"截止时间: {due_label(old_due_at)} → {due_label(new_due_at)}")
    return "; ".join(changes) if changes else "任务计划未变化"


class ReviewTaskStore:
    """保存审核任务、每次草稿版本以及不可省略的操作事件."""

    def __init__(self, database_path: DatabaseTarget) -> None:
        self._database_target = database_path

    @property
    def database_path(self) -> Path:
        """返回当前数据库文件路径, 供运维检查和测试读取."""
        return Path(self._database_target)

    @property
    def database_target(self) -> DatabaseTarget:
        """返回 SQLite 路径或 PostgreSQL URL, 供其他领域存储复用同一目标."""
        return self._database_target

    @classmethod
    def from_environment(cls) -> "ReviewTaskStore":
        """根据环境变量或 .env 创建默认存储."""
        settings = TaskStoreSettings()
        return cls(settings.database_url or settings.database_path)

    def ensure_schema(self) -> None:
        """在只读审计查询前初始化审核表, 避免数据库为空或尚未产生审核任务时查询失败."""
        with self._connection():
            pass

    def get_preflight_snapshots(
        self, task_ids: list[str]
    ) -> dict[str, ListingTaskPreflightSnapshot]:
        """只读批量读取预检所需字段, 缺表或缺列时不得顺带建表或迁移."""
        unique_ids = tuple(dict.fromkeys(task_ids))
        if not unique_ids:
            return {}
        # SQLite 连接即使开启 query_only 也可能创建空文件, 因此先确认已有数据库文件.
        if (
            not is_postgres_target(self._database_target)
            and not Path(self._database_target).exists()
        ):
            return {}

        placeholders = ", ".join("?" for _ in unique_ids)
        # 仅拼接受限占位符数量, 所有值仍由参数绑定.
        query = (
            "SELECT t.id AS id, t.status AS status, t.sku AS sku, "  # noqa: S608
            "t.current_version AS current_version, "
            "t.approved_version AS approved_version, v.draft_json AS draft_json "
            "FROM listing_tasks AS t "
            "LEFT JOIN listing_task_versions AS v "
            "ON v.task_id = t.id AND v.version = t.approved_version "
            f"WHERE t.id IN ({placeholders})"
        )
        with database_connection(self._database_target, read_only=True) as connection:
            task_columns = self._readonly_table_columns(connection, "listing_tasks")
            required_task_columns = {
                "id",
                "status",
                "sku",
                "current_version",
                "approved_version",
            }
            version_columns = self._readonly_table_columns(connection, "listing_task_versions")
            # 任一必需表或列尚不存在都视为没有可预检任务, 不能借只读请求执行 DDL.
            if not required_task_columns.issubset(task_columns):
                return {}
            if not {"task_id", "version", "draft_json"}.issubset(version_columns):
                return {}
            rows = connection.execute(query, unique_ids).fetchall()

        snapshots: dict[str, ListingTaskPreflightSnapshot] = {}
        for row in rows:
            approved_version = (
                int(row["approved_version"]) if row["approved_version"] is not None else None
            )
            snapshots[str(row["id"])] = ListingTaskPreflightSnapshot(
                id=str(row["id"]),
                status=str(row["status"]),
                sku=str(row["sku"]),
                current_version=int(row["current_version"]),
                approved_version=approved_version,
                draft_json=(str(row["draft_json"]) if row["draft_json"] is not None else None),
            )
        return snapshots

    def _readonly_table_columns(self, connection: sqlite3.Connection, table_name: str) -> set[str]:
        """只读取得固定业务表列名, 不执行任何建表、补列或迁移语句."""
        if is_postgres_target(self._database_target):
            rows = connection.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = current_schema() AND table_name = ?",
                (table_name,),
            ).fetchall()
            return {str(row["column_name"]) for row in rows}
        if table_name == "listing_tasks":
            rows = connection.execute("PRAGMA table_info(listing_tasks)").fetchall()
        elif table_name == "listing_task_versions":
            rows = connection.execute("PRAGMA table_info(listing_task_versions)").fetchall()
        else:
            return set()
        return {str(row["name"]) for row in rows}

    @staticmethod
    def _ensure_sqlite_provenance_columns(connection: sqlite3.Connection) -> None:
        """为旧 SQLite 兼容库补来源列; 既有任务保持历史未分类, 不追认为真实试用."""
        columns = {
            str(row["name"])
            for row in connection.execute("PRAGMA table_info(listing_tasks)").fetchall()
        }
        if "data_source" not in columns:
            connection.execute(
                "ALTER TABLE listing_tasks ADD COLUMN data_source TEXT NOT NULL "
                "DEFAULT 'legacy_unclassified'"
            )
        if "trial_cohort" not in columns:
            connection.execute("ALTER TABLE listing_tasks ADD COLUMN trial_cohort TEXT")
        # 分配字段均可空, 旧测试任务保持未分配, 不需要数据回填.
        for name in (
            "assigned_reviewer_id",
            "assigned_reviewer_name",
            "assigned_at",
            "assigned_by",
        ):
            if name not in columns:
                connection.execute(f"ALTER TABLE listing_tasks ADD COLUMN {name} TEXT")

        # 优先级和截止时间是简单的开发期计划字段: 旧任务取 normal 且无截止时间.
        if "priority" not in columns:
            connection.execute(
                "ALTER TABLE listing_tasks ADD COLUMN priority TEXT NOT NULL DEFAULT 'normal'"
            )
        if "due_at" not in columns:
            connection.execute("ALTER TABLE listing_tasks ADD COLUMN due_at TEXT")

    @staticmethod
    def _ensure_sqlite_event_support(connection: sqlite3.Connection) -> None:
        """重建仍带旧事件约束的 SQLite 表, 让计划和协作事件可以可靠落库."""
        row = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'listing_task_events'"
        ).fetchone()
        if row is None or "'plan_updated'" in str(row["sql"]):
            return
        # SQLite 不能直接修改 CHECK 约束; 在同一事务复制原事件, 失败时保留旧表.
        connection.execute("BEGIN IMMEDIATE")
        try:
            connection.execute(
                "ALTER TABLE listing_task_events RENAME TO listing_task_events_legacy"
            )
            connection.execute(
                """
                CREATE TABLE listing_task_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    task_id TEXT NOT NULL,
                    event_type TEXT NOT NULL CHECK (
                        event_type IN (
                            'created', 'draft_edited', 'approved', 'returned', 'reopened',
                            'assigned', 'unassigned', 'plan_updated'
                        )
                    ),
                    actor TEXT NOT NULL,
                    version INTEGER NOT NULL,
                    occurred_at TEXT NOT NULL,
                    details_json TEXT NOT NULL,
                    FOREIGN KEY (task_id) REFERENCES listing_tasks(id) ON DELETE CASCADE
                )
                """
            )
            connection.execute(
                """
                INSERT INTO listing_task_events (
                    id, task_id, event_type, actor, version, occurred_at, details_json
                )
                SELECT id, task_id, event_type, actor, version, occurred_at, details_json
                FROM listing_task_events_legacy
                """
            )
            connection.execute("DROP TABLE listing_task_events_legacy")
            connection.execute(
                "CREATE INDEX idx_listing_task_events_task ON listing_task_events(task_id, id)"
            )
            connection.execute(
                "CREATE INDEX idx_listing_task_events_occurred "
                "ON listing_task_events(occurred_at DESC, id DESC)"
            )
        except BaseException:
            connection.execute("ROLLBACK")
            raise
        else:
            connection.execute("COMMIT")

    @contextmanager
    def _connection(self) -> Generator[sqlite3.Connection, None, None]:
        """打开一次数据库连接并确保表结构存在, 退出时关闭连接."""
        # 统一连接入口负责 SQLite 文件名或 PostgreSQL URL; 只有真实请求才连接数据库.
        with database_connection(self._database_target) as connection:
            connection.executescript(_SCHEMA)
            # PostgreSQL 的结构变化只由 Alembic 管理; SQLite 试运行文件则在连接时安全补列.
            if not is_postgres_target(self._database_target):
                self._ensure_sqlite_provenance_columns(connection)
                self._ensure_sqlite_event_support(connection)
            yield connection

    @contextmanager
    def _transaction(self) -> Generator[sqlite3.Connection, None, None]:
        """开启写事务, 正常结束提交, 任意异常回滚, 防止任务和操作记录只写一半."""
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                yield connection
            except BaseException:
                connection.execute("ROLLBACK")
                raise
            else:
                connection.execute("COMMIT")

    def create_task(
        self,
        source: ProductSource,
        generated: ListingDraftResponse,
        *,
        created_by: str | None = None,
        creation_details: dict[str, object] | None = None,
    ) -> ListingTaskDetail:
        """把模型生成结果保存为待审核任务, 并写入第一版 AI 原稿和创建事件."""
        task_id = str(uuid4())
        now = _utc_now().isoformat()
        facts_json = json.dumps(
            [fact.model_dump(mode="json") for fact in generated.facts],
            ensure_ascii=False,
        )
        draft_json = generated.draft.model_dump_json()
        review_json = generated.review.model_dump_json()

        with self._transaction() as connection:
            # 主表记录任务状态和当前版本指针, 具体草稿内容放在版本表里.
            connection.execute(
                """
                INSERT INTO listing_tasks (
                    id, sku, product_name, target_marketplace, source_text, status,
                    data_source, trial_cohort, generator_model, current_version,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    task_id,
                    source.sku,
                    source.product_name,
                    source.target_marketplace,
                    source.source_text,
                    ListingTaskStatus.NEEDS_REVIEW.value,
                    source.data_source.value,
                    source.trial_cohort,
                    generated.generator_model,
                    1,
                    now,
                    now,
                ),
            )
            # 版本 1 永远是 AI 原稿; 后续人工修改只能追加新版本, 不能覆盖它.
            connection.execute(
                """
                INSERT INTO listing_task_versions (
                    task_id, version, facts_json, draft_json, review_json,
                    author_type, author_name, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    task_id,
                    1,
                    facts_json,
                    draft_json,
                    review_json,
                    "ai",
                    generated.generator_model,
                    now,
                ),
            )
            connection.execute(
                """
                INSERT INTO listing_task_events (
                    task_id, event_type, actor, version, occurred_at, details_json
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    task_id,
                    ReviewEventType.CREATED.value,
                    created_by or generated.generator_model,
                    1,
                    now,
                    json.dumps(creation_details or {}, ensure_ascii=False),
                ),
            )

        return self.get_task(task_id)

    def list_tasks(
        self,
        status: ListingTaskStatus | None,
        limit: int,
        offset: int,
        *,
        query: str | None = None,
        data_source: ListingDataSource | None = None,
        has_risk: bool | None = None,
        has_missing_fields: bool | None = None,
        assigned_to_user_id: str | None = None,
        unassigned_only: bool = False,
        priority: ListingTaskPriority | None = None,
        overdue: bool | None = None,
        sort: TaskSort = "updated_desc",
    ) -> ListingTaskListResponse:
        """按状态、文本、来源、审核结果和计划状态组合筛选, 排序分页后返回真实总数."""
        # 风险数和缺失字段位于跨数据库的 review_json 中;
        # 在应用层过滤能保持 SQLite 与 PostgreSQL 语义一致.
        list_sql = """
            SELECT t.*, v.review_json
            FROM listing_tasks t
            JOIN listing_task_versions v
              ON v.task_id = t.id AND v.version = t.current_version
        """
        parameters: list[object] = []
        if status is not None:
            list_sql += " WHERE t.status = ?"
            parameters.append(status.value)
        with self._connection() as connection:
            rows = connection.execute(list_sql, parameters).fetchall()
        now = _utc_now()
        items = [self._build_summary(row, now) for row in rows]
        needle = query.strip().casefold() if query and query.strip() else None
        if needle is not None:
            items = [
                item for item in items if needle in f"{item.sku}\n{item.product_name}".casefold()
            ]
        if data_source is not None:
            items = [item for item in items if item.data_source is data_source]
        if has_risk is not None:
            items = [item for item in items if (item.risk_finding_count > 0) is has_risk]
        if has_missing_fields is not None:
            items = [item for item in items if (len(item.missing_fields) > 0) is has_missing_fields]
        if assigned_to_user_id is not None:
            items = [item for item in items if item.assigned_reviewer_id == assigned_to_user_id]
        if unassigned_only:
            items = [item for item in items if item.assigned_reviewer_id is None]
        if priority is not None:
            items = [item for item in items if item.priority is priority]
        if overdue is not None:
            items = [item for item in items if item.is_overdue is overdue]

        if sort == "due_asc":
            # 无截止时间的任务排在最后; 同一截止时间仍保持最近更新优先.
            items.sort(key=lambda item: (item.updated_at, item.id), reverse=True)
            items.sort(
                key=lambda item: (
                    item.due_at is None,
                    item.due_at or datetime.max.replace(tzinfo=UTC),
                )
            )
        elif sort == "priority_desc":
            # 先按更新时间稳定排序, 再按优先级降序, 同优先级仍是最近更新在前.
            items.sort(key=lambda item: (item.updated_at, item.id), reverse=True)
            items.sort(key=lambda item: _PRIORITY_RANK[item.priority], reverse=True)
        elif sort == "updated_asc":
            items.sort(key=lambda item: (item.updated_at, item.id))
        else:
            # 先按时间稳定排序, 再按风险/缺失数量降序, 保证同数量任务仍按最近更新排列.
            items.sort(key=lambda item: (item.updated_at, item.id), reverse=True)
            if sort == "risk_desc":
                items.sort(key=lambda item: item.risk_finding_count, reverse=True)
            elif sort == "missing_desc":
                items.sort(key=lambda item: len(item.missing_fields), reverse=True)

        total = len(items)
        return ListingTaskListResponse(
            items=items[offset : offset + limit],
            total=total,
            limit=limit,
            offset=offset,
        )

    def get_task(self, task_id: str) -> ListingTaskDetail:
        """读取任务当前版本、AI 原稿和完整操作历史, 不存在时抛出业务异常."""
        with self._connection() as connection:
            task_row = self._fetch_task_row(connection, task_id)
            current_row = self._fetch_version_row(
                connection, task_id, int(task_row["current_version"])
            )
            original_row = self._fetch_version_row(connection, task_id, 1)
            event_rows = connection.execute(
                """
                SELECT id, event_type, actor, version, occurred_at, details_json
                FROM listing_task_events
                WHERE task_id = ?
                ORDER BY id ASC
                """,
                (task_id,),
            ).fetchall()
            resolution_rows = connection.execute(
                "SELECT issue_id, version, decision, reason, actor, resolved_at "
                "FROM listing_task_issue_resolutions WHERE task_id = ? AND version = ? "
                "ORDER BY issue_id",
                (task_id, int(task_row["current_version"])),
            ).fetchall()
            feedback_rows = connection.execute(
                "SELECT id, issue_id, version, classification, note, actor, recorded_at "
                "FROM listing_issue_accuracy_feedback "
                "WHERE task_id = ? AND version = ? ORDER BY id ASC",
                (task_id, int(task_row["current_version"])),
            ).fetchall()
            missed_rows = connection.execute(
                "SELECT id, version, category, section, excerpt, note, actor, reported_at "
                "FROM listing_missed_issue_reports "
                "WHERE task_id = ? ORDER BY id ASC",
                (task_id,),
            ).fetchall()
            disposition_rows = connection.execute(
                "SELECT id, task_id, feedback_kind, feedback_id, task_version, decision, "
                "note, actor, recorded_at FROM listing_rule_feedback_dispositions "
                "WHERE task_id = ? ORDER BY id ASC",
                (task_id,),
            ).fetchall()
            comment_rows = connection.execute(
                "SELECT id, task_id, version, author_id, author_name, body, mentions_json, "
                "created_at, resolved_at, resolved_by_id, resolved_by_name, resolution_note "
                "FROM listing_task_comments WHERE task_id = ? ORDER BY id ASC",
                (task_id,),
            ).fetchall()
        return self._build_detail(
            task_row,
            current_row,
            original_row,
            event_rows,
            resolution_rows,
            feedback_rows,
            missed_rows,
            comment_rows,
            disposition_rows,
            _utc_now(),
        )

    def list_versions(self, task_id: str) -> ListingVersionHistoryResponse:
        """按版本顺序返回不可变草稿和各版本发生的审核、修改或重开事件."""
        with self._connection() as connection:
            task_row = self._fetch_task_row(connection, task_id)
            version_rows = connection.execute(
                "SELECT version, author_type, author_name, created_at "
                "FROM listing_task_versions WHERE task_id = ? ORDER BY version ASC",
                (task_id,),
            ).fetchall()
            event_rows = connection.execute(
                "SELECT id, event_type, actor, version, occurred_at, details_json "
                "FROM listing_task_events WHERE task_id = ? ORDER BY id ASC",
                (task_id,),
            ).fetchall()
        events_by_version: dict[int, list[ReviewAuditEvent]] = {}
        for event_row in event_rows:
            event = self._build_event(event_row)
            events_by_version.setdefault(event.version, []).append(event)
        versions = [
            ListingVersionSummary(
                version=int(row["version"]),
                author_type=cast(Literal["ai", "human"], str(row["author_type"])),
                author_name=str(row["author_name"]),
                created_at=_parse_datetime(str(row["created_at"])),
                events=events_by_version.get(int(row["version"]), []),
            )
            for row in version_rows
        ]
        approved_value = task_row["approved_version"]
        return ListingVersionHistoryResponse(
            task_id=task_id,
            current_version=int(task_row["current_version"]),
            approved_version=int(approved_value) if approved_value is not None else None,
            versions=versions,
        )

    def get_version(self, task_id: str, version: int) -> ListingVersionDetail:
        """读取指定历史版本; 版本不存在时返回 404 业务异常而不是暴露损坏细节."""
        with self._connection() as connection:
            self._fetch_task_row(connection, task_id)
            row = connection.execute(
                "SELECT version, facts_json, draft_json, review_json, "
                "author_type, author_name, created_at "
                "FROM listing_task_versions WHERE task_id = ? AND version = ?",
                (task_id, version),
            ).fetchone()
        if row is None:
            raise ListingTaskNotFoundError(f"审核任务 {task_id} 的版本 {version} 不存在")
        return ListingVersionDetail(
            task_id=task_id,
            version=int(row["version"]),
            author_type=cast(Literal["ai", "human"], str(row["author_type"])),
            author_name=str(row["author_name"]),
            created_at=_parse_datetime(str(row["created_at"])),
            facts=_FACT_LIST_ADAPTER.validate_json(str(row["facts_json"])),
            draft=ListingDraft.model_validate_json(str(row["draft_json"])),
            review=ReviewReport.model_validate_json(str(row["review_json"])),
        )

    def get_personal_work(self, user_id: str) -> PersonalWorkSummary:
        """汇总当前用户的活动任务、SLA 风险、未解决 @ 提醒和未分配待审核数量."""
        with self._connection() as connection:
            assigned_rows = connection.execute(
                "SELECT id, sku, product_name, status, priority, due_at, current_version, "
                "updated_at "
                "FROM listing_tasks WHERE assigned_reviewer_id = ? "
                "AND status IN ('needs_review', 'returned') ORDER BY updated_at DESC",
                (user_id,),
            ).fetchall()
            mention_rows = connection.execute(
                "SELECT c.id AS comment_id, c.task_id, c.author_name, c.body, c.version, "
                "c.created_at, c.mentions_json, t.sku, t.product_name "
                "FROM listing_task_comments c JOIN listing_tasks t ON t.id = c.task_id "
                "WHERE c.resolved_at IS NULL ORDER BY c.created_at DESC"
            ).fetchall()
            unassigned = connection.execute(
                "SELECT COUNT(*) AS total FROM listing_tasks "
                "WHERE status = 'needs_review' AND assigned_reviewer_id IS NULL"
            ).fetchone()
        now = _utc_now()
        assigned_tasks = [
            PersonalWorkTask(
                task_id=str(row["id"]),
                sku=str(row["sku"]),
                product_name=str(row["product_name"]),
                status=ListingTaskStatus(str(row["status"])),
                priority=ListingTaskPriority(str(row["priority"])),
                due_at=(_parse_datetime(str(row["due_at"])) if row["due_at"] is not None else None),
                is_overdue=_is_overdue(
                    ListingTaskStatus(str(row["status"])),
                    _parse_datetime(str(row["due_at"])) if row["due_at"] is not None else None,
                    now,
                ),
                current_version=int(row["current_version"]),
                updated_at=_parse_datetime(str(row["updated_at"])),
            )
            for row in assigned_rows
        ]
        overdue_tasks = sum(item.is_overdue for item in assigned_tasks)
        urgent_tasks = sum(item.priority is ListingTaskPriority.URGENT for item in assigned_tasks)
        assigned_tasks.sort(
            key=lambda item: (
                0 if item.is_overdue else 1,
                -_PRIORITY_RANK[item.priority],
                item.due_at is None,
                item.due_at or datetime.max.replace(tzinfo=UTC),
                -item.updated_at.timestamp(),
            )
        )
        mentions: list[PersonalWorkMention] = []
        for row in mention_rows:
            raw_mentions = cast(list[dict[str, object]], json.loads(str(row["mentions_json"])))
            if not any(str(item.get("user_id")) == user_id for item in raw_mentions):
                continue
            mentions.append(
                PersonalWorkMention(
                    task_id=str(row["task_id"]),
                    sku=str(row["sku"]),
                    product_name=str(row["product_name"]),
                    comment_id=int(row["comment_id"]),
                    author_name=str(row["author_name"]),
                    body=str(row["body"]),
                    version=int(row["version"]),
                    created_at=_parse_datetime(str(row["created_at"])),
                )
            )
        return PersonalWorkSummary(
            assigned_tasks=assigned_tasks[:20],
            unresolved_mentions=mentions,
            unassigned_pending_tasks=int(str(unassigned["total"])) if unassigned else 0,
            overdue_tasks=overdue_tasks,
            urgent_tasks=urgent_tasks,
        )

    def get_review_metric_rows(
        self,
    ) -> tuple[
        list[dict[str, object]],
        list[dict[str, object]],
        list[dict[str, object]],
        list[dict[str, object]],
    ]:
        """读取试用指标所需的最小字段, 避免为统计接口反序列化每版完整草稿."""
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT t.id, t.status, t.data_source, t.trial_cohort,
                       t.created_at, t.reviewed_at, v.review_json,
                       (SELECT COUNT(*) FROM listing_task_versions hv
                        WHERE hv.task_id = t.id AND hv.author_type = 'human') AS human_versions
                FROM listing_tasks t JOIN listing_task_versions v
                  ON v.task_id = t.id AND v.version = t.current_version
                """
            ).fetchall()
            edit_rows = connection.execute(
                "SELECT task_id, details_json FROM listing_task_events WHERE event_type = ?",
                (ReviewEventType.DRAFT_EDITED.value,),
            ).fetchall()
            # 同一问题可能被复核多次。指标只采用最后一条判断, 历史记录仍完整保留供追溯。
            feedback_rows = connection.execute(
                """
                SELECT f.task_id, f.version, f.issue_id, f.classification
                FROM listing_issue_accuracy_feedback f
                JOIN (
                    SELECT task_id, version, issue_id, MAX(id) AS latest_id
                    FROM listing_issue_accuracy_feedback
                    GROUP BY task_id, version, issue_id
                ) latest ON latest.latest_id = f.id
                """
            ).fetchall()
            missed_rows = connection.execute(
                "SELECT task_id, category FROM listing_missed_issue_reports"
            ).fetchall()
        return (
            [dict(row) for row in rows],
            [dict(row) for row in edit_rows],
            [dict(row) for row in feedback_rows],
            [dict(row) for row in missed_rows],
        )

    def get_review_quality_trend_rows(
        self,
    ) -> tuple[
        list[dict[str, object]],
        list[dict[str, object]],
        list[dict[str, object]],
        list[dict[str, object]],
        list[dict[str, object]],
    ]:
        """读取趋势聚合所需的事件时间与结果, 不读取商品原文和反馈理由."""
        with self._connection() as connection:
            # 任务按创建时间形成趋势队列, 当前版本只用于统计风险和缺失标记.
            rows = connection.execute(
                """
                SELECT t.id, t.status, t.data_source, t.created_at, t.reviewed_at,
                       v.review_json,
                       (SELECT COUNT(*) FROM listing_task_versions hv
                        WHERE hv.task_id = t.id AND hv.author_type = 'human') AS human_versions
                FROM listing_tasks t JOIN listing_task_versions v
                  ON v.task_id = t.id AND v.version = t.current_version
                """
            ).fetchall()
            edit_rows = connection.execute(
                "SELECT task_id, occurred_at, details_json "
                "FROM listing_task_events WHERE event_type = ?",
                (ReviewEventType.DRAFT_EDITED.value,),
            ).fetchall()
            # 同一问题多次改判时只聚合最后结果, 并按最终记录的 UTC 时间入桶.
            feedback_rows = connection.execute(
                """
                SELECT f.task_id, f.classification, f.recorded_at
                FROM listing_issue_accuracy_feedback f
                JOIN (
                    SELECT task_id, version, issue_id, MAX(id) AS latest_id
                    FROM listing_issue_accuracy_feedback
                    GROUP BY task_id, version, issue_id
                ) latest ON latest.latest_id = f.id
                """
            ).fetchall()
            missed_rows = connection.execute(
                "SELECT task_id, reported_at FROM listing_missed_issue_reports"
            ).fetchall()
            # 每个反馈项只取最新处置, 重复改判不会让同一反馈被多次计入接受或拒绝.
            disposition_rows = connection.execute(
                """
                SELECT d.task_id, d.decision, d.recorded_at
                FROM listing_rule_feedback_dispositions d
                JOIN (
                    SELECT feedback_kind, feedback_id, MAX(id) AS latest_id
                    FROM listing_rule_feedback_dispositions
                    GROUP BY feedback_kind, feedback_id
                ) latest ON latest.latest_id = d.id
                """
            ).fetchall()
        return (
            [dict(row) for row in rows],
            [dict(row) for row in edit_rows],
            [dict(row) for row in feedback_rows],
            [dict(row) for row in missed_rows],
            [dict(row) for row in disposition_rows],
        )

    def save_human_version(
        self,
        task_id: str,
        editor_name: str,
        draft: ListingDraft,
        review: ReviewReport,
        *,
        comment: str | None = None,
        restored_from_version: int | None = None,
    ) -> ListingTaskDetail:
        """追加一版人工稿并记录检查报告; 可标注历史恢复来源和原因, 不覆盖旧稿."""
        now = _utc_now().isoformat()
        with self._transaction() as connection:
            row = connection.execute(
                """
                SELECT t.status, t.current_version, v.facts_json, v.draft_json
                FROM listing_tasks t
                JOIN listing_task_versions v
                  ON v.task_id = t.id AND v.version = t.current_version
                WHERE t.id = ?
                """,
                (task_id,),
            ).fetchone()
            if row is None:
                raise ListingTaskNotFoundError(f"审核任务 {task_id} 不存在")
            if str(row["status"]) != ListingTaskStatus.NEEDS_REVIEW.value:
                raise InvalidTaskStateError(
                    f"审核任务当前状态为 {row['status']}, 只有待审核任务可以保存修改"
                )

            old_draft = ListingDraft.model_validate_json(str(row["draft_json"]))
            changed_fields = self._changed_fields(old_draft, draft)
            new_version = int(row["current_version"]) + 1

            # 每次都追加新版本, 这样可以从历史中准确恢复任何一次人工保存.
            connection.execute(
                """
                INSERT INTO listing_task_versions (
                    task_id, version, facts_json, draft_json, review_json,
                    author_type, author_name, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    task_id,
                    new_version,
                    str(row["facts_json"]),
                    draft.model_dump_json(),
                    review.model_dump_json(),
                    "human",
                    editor_name,
                    now,
                ),
            )
            connection.execute(
                """
                UPDATE listing_tasks
                SET current_version = ?, updated_at = ?
                WHERE id = ?
                """,
                (new_version, now, task_id),
            )
            details: dict[str, object] = {"changed_fields": changed_fields}
            if comment:
                details["comment"] = comment
            if restored_from_version is not None:
                details["restored_from_version"] = restored_from_version
            details_json = json.dumps(details, ensure_ascii=False)
            connection.execute(
                """
                INSERT INTO listing_task_events (
                    task_id, event_type, actor, version, occurred_at, details_json
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    task_id,
                    ReviewEventType.DRAFT_EDITED.value,
                    editor_name,
                    new_version,
                    now,
                    details_json,
                ),
            )
            # 新版本中仍然存在且编号不变的问题继承人工处理结论; 已修改的问题自然消失.
            issue_ids = {issue.id for issue in review.issues}
            previous_resolutions = connection.execute(
                "SELECT issue_id, decision, reason, actor, resolved_at "
                "FROM listing_task_issue_resolutions WHERE task_id = ? AND version = ?",
                (task_id, int(row["current_version"])),
            ).fetchall()
            for resolution in previous_resolutions:
                if str(resolution["issue_id"]) in issue_ids:
                    connection.execute(
                        "INSERT INTO listing_task_issue_resolutions "
                        "(task_id, version, issue_id, decision, reason, actor, resolved_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (
                            task_id,
                            new_version,
                            str(resolution["issue_id"]),
                            str(resolution["decision"]),
                            str(resolution["reason"]),
                            str(resolution["actor"]),
                            str(resolution["resolved_at"]),
                        ),
                    )
        return self.get_task(task_id)

    def submit_review(self, task_id: str, request: ReviewDecisionRequest) -> ListingTaskDetail:
        """把待审核任务改为通过或退回, 同时记录审核人、时间、意见和版本."""
        now = _utc_now().isoformat()
        with self._transaction() as connection:
            row = self._fetch_task_row(connection, task_id)
            if str(row["status"]) != ListingTaskStatus.NEEDS_REVIEW.value:
                raise InvalidTaskStateError(
                    f"审核任务当前状态为 {row['status']}, 不能重复提交审核结论"
                )

            current_version = int(row["current_version"])
            comment = request.comment or None
            if request.action is ReviewAction.APPROVE:
                report_row = connection.execute(
                    "SELECT review_json FROM listing_task_versions "
                    "WHERE task_id = ? AND version = ?",
                    (task_id, current_version),
                ).fetchone()
                if report_row is None:
                    raise ListingTaskNotFoundError(f"审核任务 {task_id} 当前版本不存在")
                report = ReviewReport.model_validate_json(str(report_row["review_json"]))
                resolved_ids = {
                    str(item["issue_id"])
                    for item in connection.execute(
                        "SELECT issue_id FROM listing_task_issue_resolutions "
                        "WHERE task_id = ? AND version = ?",
                        (task_id, current_version),
                    ).fetchall()
                }
                unresolved = [
                    issue
                    for issue in report.issues
                    if issue.severity == "blocking" and issue.id not in resolved_ids
                ]
                if unresolved:
                    raise InvalidTaskStateError(
                        f"仍有 {len(unresolved)} 条阻断问题未处理, 请修改草稿或记录处理理由"
                    )
                last_editor = connection.execute(
                    "SELECT actor FROM listing_task_events WHERE task_id = ? "
                    "AND event_type = ? ORDER BY id DESC LIMIT 1",
                    (task_id, ReviewEventType.DRAFT_EDITED.value),
                ).fetchone()
                # 修改草稿的人不能立即批准自己的改动, 即使具备审核角色也需要另一名审核人.
                if last_editor is not None and str(last_editor["actor"]) == request.reviewer_name:
                    raise InvalidTaskStateError(
                        "修改草稿的审核人不能批准自己的修改, 请由另一名审核人复核"
                    )
                new_status = ListingTaskStatus.APPROVED
                event_type = ReviewEventType.APPROVED
                approved_version: int | None = current_version
            else:
                new_status = ListingTaskStatus.RETURNED
                event_type = ReviewEventType.RETURNED
                approved_version = None

            # 审核结论只改变内部任务状态; 第一版 M1 不调用任何电商平台接口.
            connection.execute(
                """
                UPDATE listing_tasks
                SET status = ?, approved_version = ?, reviewer_name = ?, reviewed_at = ?,
                    review_comment = ?, updated_at = ?
                WHERE id = ? AND status = ?
                """,
                (
                    new_status.value,
                    approved_version,
                    request.reviewer_name,
                    now,
                    comment,
                    now,
                    task_id,
                    ListingTaskStatus.NEEDS_REVIEW.value,
                ),
            )
            details: dict[str, object] = {}
            if comment is not None:
                details["comment"] = comment
            connection.execute(
                """
                INSERT INTO listing_task_events (
                    task_id, event_type, actor, version, occurred_at, details_json
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    task_id,
                    event_type.value,
                    request.reviewer_name,
                    current_version,
                    now,
                    json.dumps(details, ensure_ascii=False),
                ),
            )
        return self.get_task(task_id)

    def reopen_returned_task(self, task_id: str, reason: str, actor: str) -> ListingTaskDetail:
        """把已退回任务重新置为待审核并追加原因; 原退回结论保留在事件历史中."""
        now = _utc_now().isoformat()
        with self._transaction() as connection:
            row = self._fetch_task_row(connection, task_id)
            if str(row["status"]) != ListingTaskStatus.RETURNED.value:
                raise InvalidTaskStateError(
                    f"审核任务当前状态为 {row['status']}, 只有已退回任务可以重新打开修订"
                )
            version = int(row["current_version"])
            # 清空当前展示的退回元数据, 原意见仍在 returned 与 reopened 事件里可追溯.
            connection.execute(
                """
                UPDATE listing_tasks
                SET status = ?, approved_version = NULL, reviewer_name = NULL,
                    reviewed_at = NULL, review_comment = NULL, updated_at = ?
                WHERE id = ? AND status = ?
                """,
                (
                    ListingTaskStatus.NEEDS_REVIEW.value,
                    now,
                    task_id,
                    ListingTaskStatus.RETURNED.value,
                ),
            )
            connection.execute(
                """
                INSERT INTO listing_task_events (
                    task_id, event_type, actor, version, occurred_at, details_json
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    task_id,
                    ReviewEventType.REOPENED.value,
                    actor,
                    version,
                    now,
                    json.dumps({"comment": reason}, ensure_ascii=False),
                ),
            )
        return self.get_task(task_id)

    def assign_task(
        self,
        task_id: str,
        assignee_user_id: str | None,
        assignee_name: str | None,
        actor: str,
        reason: str = "",
    ) -> ListingTaskDetail:
        """分配、认领或取消负责人, 状态和留痕事件在同一事务提交."""
        now = _utc_now().isoformat()
        with self._transaction() as connection:
            row = self._fetch_task_row(connection, task_id)
            status = ListingTaskStatus(str(row["status"]))
            if status not in {ListingTaskStatus.NEEDS_REVIEW, ListingTaskStatus.RETURNED}:
                raise InvalidTaskStateError("只有待审核或已退回任务可以调整负责人")
            current_id = (
                str(row["assigned_reviewer_id"])
                if row["assigned_reviewer_id"] is not None
                else None
            )
            if current_id == assignee_user_id:
                raise InvalidTaskStateError("任务负责人没有变化")
            if assignee_user_id is None:
                connection.execute(
                    "UPDATE listing_tasks SET assigned_reviewer_id = NULL, "
                    "assigned_reviewer_name = NULL, assigned_at = NULL, assigned_by = NULL, "
                    "updated_at = ? WHERE id = ?",
                    (now, task_id),
                )
                event_type = ReviewEventType.UNASSIGNED
                details: dict[str, object] = {"comment": reason or "取消负责人"}
            else:
                connection.execute(
                    "UPDATE listing_tasks SET assigned_reviewer_id = ?, "
                    "assigned_reviewer_name = ?, assigned_at = ?, assigned_by = ?, updated_at = ? "
                    "WHERE id = ?",
                    (assignee_user_id, assignee_name, now, actor, now, task_id),
                )
                event_type = ReviewEventType.ASSIGNED
                details = {
                    "assignee_user_id": assignee_user_id,
                    "assignee_name": assignee_name,
                    "comment": reason or f"分配给 {assignee_name}",
                }
            connection.execute(
                "INSERT INTO listing_task_events "
                "(task_id, event_type, actor, version, occurred_at, details_json) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    task_id,
                    event_type.value,
                    actor,
                    int(row["current_version"]),
                    now,
                    json.dumps(details, ensure_ascii=False),
                ),
            )
        return self.get_task(task_id)

    def assign_tasks(
        self,
        request: BatchTaskAssignmentRequest,
        assignee_name: str | None,
        actor: str,
        *,
        actor_user_id: str,
        actor_is_admin: bool,
    ) -> list[ListingTaskDetail]:
        """在单一事务中校验并调整整批负责人, 任一项失败都不留下部分更新或事件."""
        desired_id = request.assignee_user_id
        if desired_id is not None and not assignee_name:
            # 目标姓名由接口层从启用账号解析; 缺失说明调用方破坏了服务边界.
            raise ValueError("批量分配任务时必须提供负责人姓名")

        now = _utc_now().isoformat()
        with self._transaction() as connection:
            rows: list[sqlite3.Row] = []
            for task_id in request.task_ids:
                # 先按输入顺序读齐所有任务, 让不存在任务在权限和状态判断前稳定返回 404.
                row = connection.execute(
                    "SELECT * FROM listing_tasks WHERE id = ?",
                    (task_id,),
                ).fetchone()
                if row is None:
                    raise ListingTaskNotFoundError(f"审核任务 {task_id} 不存在")
                rows.append(row)

            if not actor_is_admin:
                if desired_id is not None and desired_id != actor_user_id:
                    raise TaskAssignmentPermissionError("审核员只能认领自己")
                for row in rows:
                    current_id = (
                        str(row["assigned_reviewer_id"])
                        if row["assigned_reviewer_id"] is not None
                        else None
                    )
                    if desired_id is None:
                        if current_id != actor_user_id:
                            raise TaskAssignmentPermissionError("只能释放分配给自己的任务")
                    elif current_id is not None and current_id != actor_user_id:
                        raise TaskAssignmentPermissionError("任务已分配给其他审核员")

            # 写入前先检查全部状态和负责人变化, 即使后续事件写入触发数据库错误也能完整回滚.
            for row in rows:
                if ListingTaskStatus(str(row["status"])) not in _SLA_ACTIVE_STATUSES:
                    raise InvalidTaskStateError("只有待审核或已退回任务可以调整负责人")
            for row in rows:
                current_id = (
                    str(row["assigned_reviewer_id"])
                    if row["assigned_reviewer_id"] is not None
                    else None
                )
                if current_id == desired_id:
                    raise InvalidTaskStateError("任务负责人没有变化")

            for row in rows:
                task_id = str(row["id"])
                if desired_id is None:
                    connection.execute(
                        "UPDATE listing_tasks SET assigned_reviewer_id = NULL, "
                        "assigned_reviewer_name = NULL, assigned_at = NULL, assigned_by = NULL, "
                        "updated_at = ? WHERE id = ?",
                        (now, task_id),
                    )
                    event_type = ReviewEventType.UNASSIGNED
                    details: dict[str, object] = {"comment": request.reason or "取消负责人"}
                else:
                    connection.execute(
                        "UPDATE listing_tasks SET assigned_reviewer_id = ?, "
                        "assigned_reviewer_name = ?, assigned_at = ?, assigned_by = ?, "
                        "updated_at = ? WHERE id = ?",
                        (desired_id, assignee_name, now, actor, now, task_id),
                    )
                    event_type = ReviewEventType.ASSIGNED
                    details = {
                        "assignee_user_id": desired_id,
                        "assignee_name": assignee_name,
                        "comment": request.reason or f"分配给 {assignee_name}",
                    }
                connection.execute(
                    "INSERT INTO listing_task_events "
                    "(task_id, event_type, actor, version, occurred_at, details_json) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        task_id,
                        event_type.value,
                        actor,
                        int(row["current_version"]),
                        now,
                        json.dumps(details, ensure_ascii=False),
                    ),
                )

        # 事务提交后再读取完整详情, 调用方看到的每项历史都恰好包含本次一条事件.
        return [self.get_task(task_id) for task_id in request.task_ids]

    def update_plan(
        self,
        task_id: str,
        request: TaskPlanUpdateRequest,
        actor: str,
    ) -> ListingTaskDetail:
        """调整待审核或已退回任务的优先级与截止时间, 并记录不可变的前后值."""
        now_dt = _utc_now()
        now = now_dt.isoformat()
        supplied_fields = request.model_fields_set
        with self._transaction() as connection:
            row = self._fetch_task_row(connection, task_id)
            status = ListingTaskStatus(str(row["status"]))
            if status not in _SLA_ACTIVE_STATUSES:
                raise InvalidTaskStateError("只有待审核或已退回任务可以调整优先级和截止时间")

            old_priority = ListingTaskPriority(str(row["priority"]))
            old_due_raw = str(row["due_at"]) if row["due_at"] is not None else None
            old_due_at = _parse_datetime(old_due_raw) if old_due_raw is not None else None
            new_priority = request.priority if "priority" in supplied_fields else old_priority
            if new_priority is None:
                # 请求模型已阻止显式空优先级, 这里只用于收窄类型并保护存储层调用方.
                raise InvalidTaskPlanError("优先级不能为空")

            if "due_at" in supplied_fields:
                new_due_at = request.due_at.astimezone(UTC) if request.due_at is not None else None
                if new_due_at is not None and new_due_at <= now_dt:
                    raise InvalidTaskPlanError("新的截止时间必须晚于当前时间")
            else:
                new_due_at = old_due_at

            if new_priority is old_priority and new_due_at == old_due_at:
                raise InvalidTaskStateError("任务优先级和截止时间没有变化")

            new_due_iso = new_due_at.isoformat() if new_due_at is not None else None
            connection.execute(
                "UPDATE listing_tasks SET priority = ?, due_at = ?, updated_at = ? WHERE id = ?",
                (new_priority.value, new_due_iso, now, task_id),
            )
            details: dict[str, object] = {
                "old_priority": old_priority.value,
                "new_priority": new_priority.value,
                "old_due_at": old_due_raw,
                "new_due_at": new_due_iso,
                "comment": _format_plan_comment(old_priority, new_priority, old_due_at, new_due_at),
            }
            connection.execute(
                "INSERT INTO listing_task_events "
                "(task_id, event_type, actor, version, occurred_at, details_json) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    task_id,
                    ReviewEventType.PLAN_UPDATED.value,
                    actor,
                    int(row["current_version"]),
                    now,
                    json.dumps(details, ensure_ascii=False),
                ),
            )
        return self.get_task(task_id)

    def add_comment(
        self,
        task_id: str,
        author_id: str,
        author_name: str,
        body: str,
        mentions: list[TaskCommentMention],
    ) -> ListingTaskDetail:
        """追加一条任务跟进备注, 记录当前版本、作者和被 @ 的启用账号快照."""
        now = _utc_now().isoformat()
        with self._transaction() as connection:
            row = self._fetch_task_row(connection, task_id)
            connection.execute(
                "INSERT INTO listing_task_comments "
                "(task_id, version, author_id, author_name, body, mentions_json, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    task_id,
                    int(row["current_version"]),
                    author_id,
                    author_name,
                    body,
                    json.dumps([item.model_dump() for item in mentions], ensure_ascii=False),
                    now,
                ),
            )
        return self.get_task(task_id)

    def resolve_comment(
        self,
        task_id: str,
        comment_id: int,
        resolved_by_id: str,
        resolved_by_name: str,
        note: str,
    ) -> ListingTaskDetail:
        """把一条未解决跟进标记为已解决; 重复解决返回冲突而不是覆盖原结论."""
        now = _utc_now().isoformat()
        with self._transaction() as connection:
            self._fetch_task_row(connection, task_id)
            row = connection.execute(
                "SELECT resolved_at FROM listing_task_comments WHERE id = ? AND task_id = ?",
                (comment_id, task_id),
            ).fetchone()
            if row is None:
                raise ListingTaskNotFoundError(f"跟进备注 {comment_id} 不存在")
            if row["resolved_at"] is not None:
                raise InvalidTaskStateError("该跟进备注已经标记为解决")
            connection.execute(
                "UPDATE listing_task_comments SET resolved_at = ?, resolved_by_id = ?, "
                "resolved_by_name = ?, resolution_note = ? WHERE id = ? AND task_id = ?",
                (now, resolved_by_id, resolved_by_name, note or None, comment_id, task_id),
            )
        return self.get_task(task_id)

    def resolve_issue(
        self,
        task_id: str,
        issue_id: str,
        decision: Literal["accepted_risk", "not_applicable"],
        reason: str,
        actor: str,
    ) -> ListingTaskDetail:
        """记录当前版本问题的处理结论; 阻断审批只承认真实存在的当前问题."""
        now = _utc_now().isoformat()
        with self._transaction() as connection:
            row = self._fetch_task_row(connection, task_id)
            if str(row["status"]) != ListingTaskStatus.NEEDS_REVIEW.value:
                raise InvalidTaskStateError("只有待审核任务可以处理检查问题")
            version = int(row["current_version"])
            report_row = connection.execute(
                "SELECT review_json FROM listing_task_versions WHERE task_id = ? AND version = ?",
                (task_id, version),
            ).fetchone()
            if report_row is None:
                raise ListingTaskNotFoundError(f"审核任务 {task_id} 当前版本不存在")
            report = ReviewReport.model_validate_json(str(report_row["review_json"]))
            if not any(issue.id == issue_id for issue in report.issues):
                raise InvalidTaskStateError("当前版本不存在该检查问题, 请刷新后重试")
            connection.execute(
                "INSERT INTO listing_task_issue_resolutions "
                "(task_id, version, issue_id, decision, reason, actor, resolved_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(task_id, version, issue_id) DO UPDATE SET "
                "decision = excluded.decision, reason = excluded.reason, actor = excluded.actor, "
                "resolved_at = excluded.resolved_at",
                (task_id, version, issue_id, decision, reason, actor, now),
            )
        return self.get_task(task_id)

    def record_issue_feedback(
        self,
        task_id: str,
        issue_id: str,
        classification: Literal["confirmed", "false_positive"],
        note: str,
        actor: str,
    ) -> ListingTaskDetail:
        """追加一条规则准确性反馈, 即使任务已关闭也允许为试用复盘留下证据."""
        now = _utc_now().isoformat()
        with self._transaction() as connection:
            row = self._fetch_task_row(connection, task_id)
            version = int(row["current_version"])
            report_row = connection.execute(
                "SELECT review_json FROM listing_task_versions WHERE task_id = ? AND version = ?",
                (task_id, version),
            ).fetchone()
            if report_row is None:
                raise ListingTaskNotFoundError(f"审核任务 {task_id} 当前版本不存在")
            report = ReviewReport.model_validate_json(str(report_row["review_json"]))
            if not any(issue.id == issue_id for issue in report.issues):
                raise InvalidTaskStateError("当前版本不存在该检查问题, 请刷新后重试")
            connection.execute(
                "INSERT INTO listing_issue_accuracy_feedback "
                "(task_id, version, issue_id, classification, note, actor, recorded_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (task_id, version, issue_id, classification, note, actor, now),
            )
        return self.get_task(task_id)

    def report_missed_issue(
        self,
        task_id: str,
        category: Literal["missing_field", "risk_claim", "other"],
        section: Literal[
            "source",
            "facts",
            "title",
            "key_points",
            "description",
            "search_terms",
            "attributes",
            "other",
        ],
        excerpt: str,
        note: str,
        actor: str,
    ) -> ListingTaskDetail:
        """追加一条疑似漏报; 反馈不修改草稿或审核状态, 仅作为后续规则评估样本."""
        now = _utc_now().isoformat()
        with self._transaction() as connection:
            row = self._fetch_task_row(connection, task_id)
            version = int(row["current_version"])
            version_row = connection.execute(
                "SELECT version FROM listing_task_versions WHERE task_id = ? AND version = ?",
                (task_id, version),
            ).fetchone()
            if version_row is None:
                raise ListingTaskNotFoundError(f"审核任务 {task_id} 当前版本不存在")
            connection.execute(
                "INSERT INTO listing_missed_issue_reports "
                "(task_id, version, category, section, excerpt, note, actor, reported_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (task_id, version, category, section, excerpt or None, note, actor, now),
            )
        return self.get_task(task_id)

    def list_rule_feedback(
        self,
        status: Literal["open", "triaged", "all"] = "open",
        limit: int = 20,
        offset: int = 0,
    ) -> RuleFeedbackListResponse:
        """汇总跨任务规则反馈并附带最新处置, 让规则负责人无需逐任务翻找."""
        with self._connection() as connection:
            issue_rows = connection.execute(
                """
                SELECT f.id AS feedback_id, f.task_id, f.version, f.issue_id,
                       f.classification, f.note, f.actor AS submitted_by,
                       f.recorded_at AS submitted_at, t.sku, t.product_name,
                       t.data_source, t.trial_cohort
                FROM listing_issue_accuracy_feedback f
                JOIN listing_tasks t ON t.id = f.task_id
                ORDER BY f.id DESC
                """
            ).fetchall()
            missed_rows = connection.execute(
                """
                SELECT f.id AS feedback_id, f.task_id, f.version, f.category,
                       f.section, f.excerpt, f.note, f.actor AS submitted_by,
                       f.reported_at AS submitted_at, t.sku, t.product_name,
                       t.data_source, t.trial_cohort
                FROM listing_missed_issue_reports f
                JOIN listing_tasks t ON t.id = f.task_id
                ORDER BY f.id DESC
                """
            ).fetchall()
            disposition_rows = connection.execute(
                "SELECT id, task_id, feedback_kind, feedback_id, task_version, decision, "
                "note, actor, recorded_at FROM listing_rule_feedback_dispositions "
                "ORDER BY id ASC"
            ).fetchall()

        latest_dispositions = _latest_disposition_map(disposition_rows)
        items: list[RuleFeedbackItem] = []
        seen_issue_feedback: set[tuple[str, int, str]] = set()
        for row in issue_rows:
            feedback_id = int(row["feedback_id"])
            # 同一问题多次改判时只把最新判断送入处置队列, 旧判断仍在任务历史中保留.
            issue_key = (str(row["task_id"]), int(row["version"]), str(row["issue_id"]))
            if issue_key in seen_issue_feedback:
                continue
            seen_issue_feedback.add(issue_key)
            items.append(
                RuleFeedbackItem(
                    feedback_kind=RuleFeedbackKind.ISSUE_ACCURACY,
                    feedback_id=feedback_id,
                    task_id=str(row["task_id"]),
                    sku=str(row["sku"]),
                    product_name=str(row["product_name"]),
                    data_source=ListingDataSource(str(row["data_source"])),
                    trial_cohort=(
                        str(row["trial_cohort"]) if row["trial_cohort"] is not None else None
                    ),
                    version=int(row["version"]),
                    submitted_by=str(row["submitted_by"]),
                    submitted_at=_parse_datetime(str(row["submitted_at"])),
                    issue_id=str(row["issue_id"]),
                    classification=cast(
                        Literal["confirmed", "false_positive"], str(row["classification"])
                    ),
                    note=str(row["note"]),
                    latest_disposition=latest_dispositions.get(
                        (RuleFeedbackKind.ISSUE_ACCURACY, feedback_id)
                    ),
                )
            )
        for row in missed_rows:
            feedback_id = int(row["feedback_id"])
            items.append(
                RuleFeedbackItem(
                    feedback_kind=RuleFeedbackKind.MISSED_ISSUE,
                    feedback_id=feedback_id,
                    task_id=str(row["task_id"]),
                    sku=str(row["sku"]),
                    product_name=str(row["product_name"]),
                    data_source=ListingDataSource(str(row["data_source"])),
                    trial_cohort=(
                        str(row["trial_cohort"]) if row["trial_cohort"] is not None else None
                    ),
                    version=int(row["version"]),
                    submitted_by=str(row["submitted_by"]),
                    submitted_at=_parse_datetime(str(row["submitted_at"])),
                    category=cast(
                        Literal["missing_field", "risk_claim", "other"], str(row["category"])
                    ),
                    section=str(row["section"]),
                    excerpt=str(row["excerpt"]) if row["excerpt"] is not None else None,
                    note=str(row["note"]),
                    latest_disposition=latest_dispositions.get(
                        (RuleFeedbackKind.MISSED_ISSUE, feedback_id)
                    ),
                )
            )

        # 队列先显示尚未处置的线索, 同状态内按提交时间和编号倒序便于处理最新证据.
        items.sort(
            key=lambda item: (
                item.latest_disposition is not None,
                -item.submitted_at.timestamp(),
                -item.feedback_id,
            )
        )
        open_count = sum(item.latest_disposition is None for item in items)
        triaged_count = len(items) - open_count
        if status == "open":
            filtered = [item for item in items if item.latest_disposition is None]
        elif status == "triaged":
            filtered = [item for item in items if item.latest_disposition is not None]
        else:
            filtered = items
        return RuleFeedbackListResponse(
            items=filtered[offset : offset + limit],
            total=len(filtered),
            open_count=open_count,
            triaged_count=triaged_count,
            limit=limit,
            offset=offset,
        )

    def triage_rule_feedback(
        self,
        feedback_kind: RuleFeedbackKind,
        feedback_id: int,
        decision: RuleFeedbackDecision,
        note: str,
        actor: str,
    ) -> RuleFeedbackItem:
        """追加管理员处置, 不改写运营原始反馈; 再次处置会保留更早决定."""
        now = _utc_now().isoformat()
        with self._transaction() as connection:
            if feedback_kind is RuleFeedbackKind.ISSUE_ACCURACY:
                feedback_row = connection.execute(
                    "SELECT task_id, version FROM listing_issue_accuracy_feedback WHERE id = ?",
                    (feedback_id,),
                ).fetchone()
            else:
                feedback_row = connection.execute(
                    "SELECT task_id, version FROM listing_missed_issue_reports WHERE id = ?",
                    (feedback_id,),
                ).fetchone()
            if feedback_row is None:
                raise ListingTaskNotFoundError(f"反馈记录 {feedback_id} 不存在")
            task_id = str(feedback_row["task_id"])
            connection.execute(
                "INSERT INTO listing_rule_feedback_dispositions "
                "(task_id, feedback_kind, feedback_id, task_version, decision, note, actor, "
                "recorded_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    task_id,
                    feedback_kind.value,
                    feedback_id,
                    int(feedback_row["version"]),
                    decision.value,
                    note,
                    actor,
                    now,
                ),
            )

        result = self.list_rule_feedback(status="all", limit=1_000_000)
        return next(
            item
            for item in result.items
            if item.feedback_kind is feedback_kind and item.feedback_id == feedback_id
        )

    @staticmethod
    def _changed_fields(old_draft: ListingDraft, new_draft: ListingDraft) -> list[str]:
        """列出本次人工保存实际修改了哪些顶层草稿字段."""
        changed_fields: list[str] = []
        if old_draft.title != new_draft.title:
            changed_fields.append("title")
        if old_draft.key_points != new_draft.key_points:
            changed_fields.append("key_points")
        if old_draft.description != new_draft.description:
            changed_fields.append("description")
        if old_draft.search_terms != new_draft.search_terms:
            changed_fields.append("search_terms")
        if old_draft.attributes != new_draft.attributes:
            changed_fields.append("attributes")
        return changed_fields

    @staticmethod
    def _fetch_task_row(connection: sqlite3.Connection, task_id: str) -> sqlite3.Row:
        """读取任务主表记录, 不存在时抛出带任务编号的中文业务异常."""
        row = connection.execute(
            "SELECT * FROM listing_tasks WHERE id = ?",
            (task_id,),
        ).fetchone()
        if row is None:
            raise ListingTaskNotFoundError(f"审核任务 {task_id} 不存在")
        return row

    @staticmethod
    def _fetch_version_row(
        connection: sqlite3.Connection,
        task_id: str,
        version: int,
    ) -> sqlite3.Row:
        """读取指定版本的快照, 数据缺失说明存储已损坏, 直接报错而不是返回空草稿."""
        row = connection.execute(
            """
            SELECT version, facts_json, draft_json, review_json,
                   author_type, author_name, created_at
            FROM listing_task_versions
            WHERE task_id = ? AND version = ?
            """,
            (task_id, version),
        ).fetchone()
        if row is None:
            raise RuntimeError(f"审核任务 {task_id} 缺少版本 {version} 的数据")
        return row

    @staticmethod
    def _build_summary(row: sqlite3.Row, now: datetime | None = None) -> ListingTaskSummary:
        """把任务主表与当前版本检查报告组合成列表摘要."""
        review = ReviewReport.model_validate_json(str(row["review_json"]))
        target_marketplace = cast(TargetMarketplace, str(row["target_marketplace"]))
        reviewed_at_value = row["reviewed_at"]
        status = ListingTaskStatus(str(row["status"]))
        due_at = _parse_datetime(str(row["due_at"])) if row["due_at"] is not None else None
        current_time = now or _utc_now()
        return ListingTaskSummary(
            id=str(row["id"]),
            sku=str(row["sku"]),
            product_name=str(row["product_name"]),
            target_marketplace=target_marketplace,
            data_source=ListingDataSource(str(row["data_source"])),
            trial_cohort=(str(row["trial_cohort"]) if row["trial_cohort"] is not None else None),
            assigned_reviewer_id=(
                str(row["assigned_reviewer_id"])
                if row["assigned_reviewer_id"] is not None
                else None
            ),
            assigned_reviewer_name=(
                str(row["assigned_reviewer_name"])
                if row["assigned_reviewer_name"] is not None
                else None
            ),
            assigned_at=(
                _parse_datetime(str(row["assigned_at"])) if row["assigned_at"] is not None else None
            ),
            status=status,
            priority=ListingTaskPriority(str(row["priority"])),
            due_at=due_at,
            is_overdue=_is_overdue(status, due_at, current_time),
            generator_model=str(row["generator_model"]),
            current_version=int(row["current_version"]),
            missing_fields=review.missing_fields,
            risk_finding_count=len(review.risk_findings),
            reviewer_name=(str(row["reviewer_name"]) if row["reviewer_name"] is not None else None),
            reviewed_at=(
                _parse_datetime(str(reviewed_at_value)) if reviewed_at_value is not None else None
            ),
            created_at=_parse_datetime(str(row["created_at"])),
            updated_at=_parse_datetime(str(row["updated_at"])),
        )

    @staticmethod
    def _build_detail(
        task_row: sqlite3.Row,
        current_row: sqlite3.Row,
        original_row: sqlite3.Row,
        event_rows: list[sqlite3.Row],
        resolution_rows: list[sqlite3.Row] | None = None,
        feedback_rows: list[sqlite3.Row] | None = None,
        missed_rows: list[sqlite3.Row] | None = None,
        comment_rows: list[sqlite3.Row] | None = None,
        disposition_rows: list[sqlite3.Row] | None = None,
        now: datetime | None = None,
    ) -> ListingTaskDetail:
        """把任务主表、当前版本、AI 原稿和操作事件组装成完整详情."""
        source = ProductSource(
            sku=str(task_row["sku"]),
            product_name=str(task_row["product_name"]),
            source_text=str(task_row["source_text"]),
            target_marketplace=cast(TargetMarketplace, str(task_row["target_marketplace"])),
            data_source=ListingDataSource(str(task_row["data_source"])),
            trial_cohort=(
                str(task_row["trial_cohort"]) if task_row["trial_cohort"] is not None else None
            ),
        )
        facts = _FACT_LIST_ADAPTER.validate_json(str(current_row["facts_json"]))
        current_draft = ListingDraft.model_validate_json(str(current_row["draft_json"]))
        current_review = ReviewReport.model_validate_json(str(current_row["review_json"]))
        original_draft = ListingDraft.model_validate_json(str(original_row["draft_json"]))
        original_review = ReviewReport.model_validate_json(str(original_row["review_json"]))
        history = [ReviewTaskStore._build_event(event_row) for event_row in event_rows]
        latest_dispositions = _latest_disposition_map(disposition_rows or [])

        approved_version_value = task_row["approved_version"]
        reviewed_at_value = task_row["reviewed_at"]
        status = ListingTaskStatus(str(task_row["status"]))
        due_at = (
            _parse_datetime(str(task_row["due_at"])) if task_row["due_at"] is not None else None
        )
        return ListingTaskDetail(
            id=str(task_row["id"]),
            sku=source.sku,
            product_name=source.product_name,
            target_marketplace=source.target_marketplace,
            data_source=source.data_source,
            trial_cohort=source.trial_cohort,
            assigned_reviewer_id=(
                str(task_row["assigned_reviewer_id"])
                if task_row["assigned_reviewer_id"] is not None
                else None
            ),
            assigned_reviewer_name=(
                str(task_row["assigned_reviewer_name"])
                if task_row["assigned_reviewer_name"] is not None
                else None
            ),
            assigned_at=(
                _parse_datetime(str(task_row["assigned_at"]))
                if task_row["assigned_at"] is not None
                else None
            ),
            assigned_by=(
                str(task_row["assigned_by"]) if task_row["assigned_by"] is not None else None
            ),
            status=status,
            priority=ListingTaskPriority(str(task_row["priority"])),
            due_at=due_at,
            is_overdue=_is_overdue(status, due_at, now or _utc_now()),
            generator_model=str(task_row["generator_model"]),
            current_version=int(task_row["current_version"]),
            approved_version=(
                int(approved_version_value) if approved_version_value is not None else None
            ),
            source=source,
            facts=facts,
            draft=current_draft,
            review=current_review,
            original_draft=original_draft,
            original_review=original_review,
            reviewer_name=(
                str(task_row["reviewer_name"]) if task_row["reviewer_name"] is not None else None
            ),
            reviewed_at=(
                _parse_datetime(str(reviewed_at_value)) if reviewed_at_value is not None else None
            ),
            review_comment=(
                str(task_row["review_comment"]) if task_row["review_comment"] is not None else None
            ),
            created_at=_parse_datetime(str(task_row["created_at"])),
            updated_at=_parse_datetime(str(task_row["updated_at"])),
            history=history,
            issue_resolutions=[
                IssueResolution(
                    issue_id=str(row["issue_id"]),
                    version=int(row["version"]),
                    decision=cast(Literal["accepted_risk", "not_applicable"], str(row["decision"])),
                    reason=str(row["reason"]),
                    actor=str(row["actor"]),
                    resolved_at=_parse_datetime(str(row["resolved_at"])),
                )
                for row in (resolution_rows or [])
            ],
            issue_accuracy_feedback=[
                IssueAccuracyFeedbackRecord(
                    id=int(row["id"]),
                    issue_id=str(row["issue_id"]),
                    version=int(row["version"]),
                    classification=cast(
                        Literal["confirmed", "false_positive"], str(row["classification"])
                    ),
                    note=str(row["note"]),
                    actor=str(row["actor"]),
                    recorded_at=_parse_datetime(str(row["recorded_at"])),
                    latest_disposition=latest_dispositions.get(
                        (RuleFeedbackKind.ISSUE_ACCURACY, int(row["id"]))
                    ),
                )
                for row in (feedback_rows or [])
            ],
            missed_issue_reports=[
                MissedIssueReportRecord(
                    id=int(row["id"]),
                    version=int(row["version"]),
                    category=cast(
                        Literal["missing_field", "risk_claim", "other"], str(row["category"])
                    ),
                    section=cast(
                        Literal[
                            "source",
                            "facts",
                            "title",
                            "key_points",
                            "description",
                            "search_terms",
                            "attributes",
                            "other",
                        ],
                        str(row["section"]),
                    ),
                    excerpt=(str(row["excerpt"]) if row["excerpt"] is not None else None),
                    note=str(row["note"]),
                    actor=str(row["actor"]),
                    reported_at=_parse_datetime(str(row["reported_at"])),
                    latest_disposition=latest_dispositions.get(
                        (RuleFeedbackKind.MISSED_ISSUE, int(row["id"]))
                    ),
                )
                for row in (missed_rows or [])
            ],
            comments=[
                TaskCommentRecord(
                    id=int(row["id"]),
                    task_id=str(row["task_id"]),
                    version=int(row["version"]),
                    author_id=str(row["author_id"]),
                    author_name=str(row["author_name"]),
                    body=str(row["body"]),
                    mentions=[
                        TaskCommentMention.model_validate(item)
                        for item in cast(
                            list[dict[str, object]], json.loads(str(row["mentions_json"]))
                        )
                    ],
                    created_at=_parse_datetime(str(row["created_at"])),
                    resolved_at=(
                        _parse_datetime(str(row["resolved_at"]))
                        if row["resolved_at"] is not None
                        else None
                    ),
                    resolved_by_id=(
                        str(row["resolved_by_id"]) if row["resolved_by_id"] is not None else None
                    ),
                    resolved_by_name=(
                        str(row["resolved_by_name"])
                        if row["resolved_by_name"] is not None
                        else None
                    ),
                    resolution_note=(
                        str(row["resolution_note"]) if row["resolution_note"] is not None else None
                    ),
                )
                for row in (comment_rows or [])
            ],
        )

    @staticmethod
    def _build_event(row: sqlite3.Row) -> ReviewAuditEvent:
        """把事件详情中的 JSON 字段还原为审核意见和改动字段列表."""
        details_raw = cast(object, json.loads(str(row["details_json"])))
        details = cast(dict[str, object], details_raw) if isinstance(details_raw, dict) else {}
        comment_value = details.get("comment")
        changed_value = details.get("changed_fields")
        restored_value = details.get("restored_from_version")
        assignee_id_value = details.get("assignee_user_id")
        assignee_name_value = details.get("assignee_name")
        old_priority_value = details.get("old_priority")
        new_priority_value = details.get("new_priority")
        old_due_value = details.get("old_due_at")
        new_due_value = details.get("new_due_at")
        revision_task_value = details.get("revision_of_task_id")
        revision_version_value = details.get("revision_of_version")
        revision_kind_value = details.get("revision_kind")
        changed_fields = (
            [str(item) for item in cast(list[object], changed_value)]
            if isinstance(changed_value, list)
            else []
        )
        return ReviewAuditEvent(
            id=int(row["id"]),
            event_type=ReviewEventType(str(row["event_type"])),
            actor=str(row["actor"]),
            version=int(row["version"]),
            occurred_at=_parse_datetime(str(row["occurred_at"])),
            comment=str(comment_value) if isinstance(comment_value, str) else None,
            changed_fields=changed_fields,
            restored_from_version=(
                int(restored_value) if isinstance(restored_value, int) else None
            ),
            assignee_user_id=(
                str(assignee_id_value) if isinstance(assignee_id_value, str) else None
            ),
            assignee_name=(
                str(assignee_name_value) if isinstance(assignee_name_value, str) else None
            ),
            old_priority=(
                ListingTaskPriority(str(old_priority_value))
                if isinstance(old_priority_value, str)
                else None
            ),
            new_priority=(
                ListingTaskPriority(str(new_priority_value))
                if isinstance(new_priority_value, str)
                else None
            ),
            old_due_at=(
                _parse_datetime(str(old_due_value)) if isinstance(old_due_value, str) else None
            ),
            new_due_at=(
                _parse_datetime(str(new_due_value)) if isinstance(new_due_value, str) else None
            ),
            revision_of_task_id=(
                str(revision_task_value) if isinstance(revision_task_value, str) else None
            ),
            revision_of_version=(
                int(revision_version_value) if isinstance(revision_version_value, int) else None
            ),
            revision_kind=(
                revision_kind_value
                if revision_kind_value in ("approved_final", "source_update")
                else None
            ),
        )
