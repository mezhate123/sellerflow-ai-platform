"""基于现有 SQLite 审计表提供只读的统一检索."""

import json
import sqlite3
from collections.abc import Generator
from contextlib import contextmanager
from datetime import datetime
from typing import Literal, cast

from sellerflow.audit.models import AuditDomain, AuditEvent, AuditEventListResponse, AuditEventQuery
from sellerflow.database import DatabaseTarget, database_connection

# 各领域事件使用同一组字段对齐. 库存上报的执行域副本会被排除, 统一归入 inventory, 避免重复计数.
_UNIFIED_EVENTS_SQL = """
SELECT
    'review' AS domain,
    e.id AS source_id,
    e.event_type AS event_type,
    e.actor AS actor,
    e.occurred_at AS occurred_at,
    'listing_task' AS resource_type,
    e.task_id AS resource_id,
    e.task_id AS listing_task_id,
    COALESCE(t.product_name, t.sku) AS resource_name,
    t.sku AS sku,
    NULL AS external_id,
    e.version AS version,
    CAST(NULL AS INTEGER) AS quantity,
    CAST(NULL AS INTEGER) AS threshold,
    CAST(NULL AS INTEGER) AS rule_enabled,
    CASE e.event_type
        WHEN 'created' THEN '创建审核任务'
        WHEN 'draft_edited' THEN '保存人工修改草稿'
        WHEN 'approved' THEN '审核通过并形成内部定稿'
        WHEN 'returned' THEN '退回修改'
        WHEN 'reopened' THEN '重新打开修订'
        WHEN 'assigned' THEN '分配审核负责人'
        WHEN 'unassigned' THEN '取消审核负责人'
        WHEN 'plan_updated' THEN '调整任务优先级与截止时间'
        ELSE '审核事件'
    END AS summary,
    e.details_json AS raw_detail,
    e.details_json || ' ' ||
    CASE WHEN instr(e.details_json, '"title"') > 0 THEN '商品标题 ' ELSE '' END ||
    CASE WHEN instr(e.details_json, '"key_points"') > 0 THEN '卖点 ' ELSE '' END ||
    CASE WHEN instr(e.details_json, '"description"') > 0 THEN '商品描述 ' ELSE '' END ||
    CASE WHEN instr(e.details_json, '"search_terms"') > 0 THEN '搜索关键词 ' ELSE '' END ||
    CASE WHEN instr(e.details_json, '"attributes"') > 0 THEN '结构化属性 ' ELSE '' END
        AS search_text
FROM listing_task_events e
JOIN listing_tasks t ON t.id = e.task_id

UNION ALL

SELECT
    'review' AS domain,
    -d.id AS source_id,
    'rule_feedback_triaged' AS event_type,
    d.actor AS actor,
    d.recorded_at AS occurred_at,
    'listing_task' AS resource_type,
    d.task_id AS resource_id,
    d.task_id AS listing_task_id,
    COALESCE(t.product_name, t.sku) AS resource_name,
    t.sku AS sku,
    NULL AS external_id,
    d.task_version AS version,
    CAST(NULL AS INTEGER) AS quantity,
    CAST(NULL AS INTEGER) AS threshold,
    CAST(NULL AS INTEGER) AS rule_enabled,
    CASE d.decision
        WHEN 'accepted' THEN '规则反馈纳入评估'
        WHEN 'rejected' THEN '规则反馈不纳入调整'
        ELSE '处置规则反馈'
    END AS summary,
    d.note AS raw_detail,
    d.note || ' ' || d.feedback_kind || ' ' || CAST(d.feedback_id AS TEXT) || ' ' ||
    CASE d.decision WHEN 'accepted' THEN '纳入评估' ELSE '不纳入调整' END AS search_text
FROM listing_rule_feedback_dispositions d
JOIN listing_tasks t ON t.id = d.task_id

UNION ALL

SELECT
    'execution' AS domain,
    e.id AS source_id,
    e.event_type AS event_type,
    e.actor AS actor,
    e.occurred_at AS occurred_at,
    'platform_execution' AS resource_type,
    e.execution_id AS resource_id,
    pe.listing_task_id AS listing_task_id,
    COALESCE(t.product_name, pe.sku) AS resource_name,
    pe.sku AS sku,
    pe.external_id AS external_id,
    CAST(NULL AS INTEGER) AS version,
    CAST(NULL AS INTEGER) AS quantity,
    CAST(NULL AS INTEGER) AS threshold,
    CAST(NULL AS INTEGER) AS rule_enabled,
    CASE e.event_type
        WHEN 'submission_requested' THEN '提交已批准草稿'
        WHEN 'submission_confirmed' THEN '平台提交已确认'
        WHEN 'submission_failed' THEN '平台提交失败'
        WHEN 'submission_unknown' THEN '平台提交结果未知'
        WHEN 'pause_requested' THEN '请求暂停商品'
        WHEN 'pause_confirmed' THEN '商品暂停已确认'
        WHEN 'pause_failed' THEN '商品暂停失败'
        WHEN 'pause_unknown' THEN '商品暂停结果未知'
        WHEN 'resume_requested' THEN '请求恢复商品'
        WHEN 'resume_confirmed' THEN '商品恢复已确认'
        WHEN 'resume_failed' THEN '商品恢复失败'
        WHEN 'resume_unknown' THEN '商品恢复结果未知'
        WHEN 'reconciliation_started' THEN '开始结果对账'
        WHEN 'reconciliation_deferred' THEN '结果对账暂未完成'
        WHEN 'reconciliation_completed' THEN '结果对账完成'
        WHEN 'retry_requested' THEN '重试明确失败的平台动作'
        ELSE '平台执行事件'
    END AS summary,
    e.detail AS raw_detail,
    COALESCE(e.detail, '') AS search_text
FROM execution_events e
JOIN platform_executions pe ON pe.id = e.execution_id
LEFT JOIN listing_tasks t ON t.id = pe.listing_task_id
WHERE e.event_type != 'inventory_reported'

UNION ALL

SELECT
    'review' AS domain,
    -- SLA 通知使用独立高位区间, 避开审核事件正数 ID 与规则反馈负数 ID 的冲突.
    1000000000000 + n.id AS source_id,
    'review_sla_notified' AS event_type,
    n.created_by AS actor,
    n.triggered_at AS occurred_at,
    'listing_task' AS resource_type,
    n.task_id AS resource_id,
    n.task_id AS listing_task_id,
    '审核 SLA 站内提醒' AS resource_name,
    t.sku AS sku,
    NULL AS external_id,
    CAST(NULL AS INTEGER) AS version,
    CAST(NULL AS INTEGER) AS quantity,
    CAST(NULL AS INTEGER) AS threshold,
    CAST(NULL AS INTEGER) AS rule_enabled,
    CASE n.notification_type
        WHEN 'upcoming' THEN '发送审核即将到期提醒'
        WHEN 'overdue' THEN '发送审核逾期提醒'
        WHEN 'escalated' THEN '发送审核逾期升级提醒'
        ELSE '发送审核 SLA 提醒'
    END AS summary,
    n.message AS raw_detail,
    n.message || ' ' || n.notification_type AS search_text
FROM review_sla_notifications n
JOIN listing_tasks t ON t.id = n.task_id

UNION ALL

SELECT
    'inventory' AS domain,
    -e.id AS source_id,
    e.event_type AS event_type,
    e.actor AS actor,
    e.occurred_at AS occurred_at,
    'inventory_sync_run' AS resource_type,
    e.run_id AS resource_id,
    NULL AS listing_task_id,
    '库存同步运行' AS resource_name,
    NULL AS sku,
    NULL AS external_id,
    CAST(NULL AS INTEGER) AS version,
    CAST(NULL AS INTEGER) AS quantity,
    CAST(NULL AS INTEGER) AS threshold,
    CAST(NULL AS INTEGER) AS rule_enabled,
    CASE e.event_type
        WHEN 'inventory_sync_requested' THEN '发起库存同步'
        WHEN 'inventory_sync_completed' THEN '库存同步完成'
        WHEN 'inventory_sync_partial_failed' THEN '库存同步部分失败'
        WHEN 'inventory_sync_failed' THEN '库存同步失败'
        WHEN 'inventory_sync_retry_requested' THEN '库存同步受控重试'
        ELSE '库存同步事件'
    END AS summary,
    e.detail AS raw_detail,
    COALESCE(e.detail, '') AS search_text
FROM inventory_sync_events e
JOIN inventory_sync_runs r ON r.id = e.run_id

UNION ALL

SELECT
    'inventory' AS domain,
    i.id AS source_id,
    'inventory_reported' AS event_type,
    i.actor AS actor,
    i.created_at AS occurred_at,
    'platform_execution' AS resource_type,
    i.execution_id AS resource_id,
    pe.listing_task_id AS listing_task_id,
    COALESCE(t.product_name, pe.sku) AS resource_name,
    pe.sku AS sku,
    pe.external_id AS external_id,
    CAST(NULL AS INTEGER) AS version,
    i.quantity AS quantity,
    CAST(NULL AS INTEGER) AS threshold,
    CAST(NULL AS INTEGER) AS rule_enabled,
    '上报库存' AS summary,
    NULL AS raw_detail,
    CAST(i.quantity AS TEXT) AS search_text
FROM inventory_observations i
JOIN platform_executions pe ON pe.id = i.execution_id
LEFT JOIN listing_tasks t ON t.id = pe.listing_task_id

UNION ALL

SELECT
    'rules' AS domain,
    r.version AS source_id,
    CASE r.version WHEN 1 THEN 'rule_initialized' ELSE 'rule_updated' END AS event_type,
    r.actor AS actor,
    r.created_at AS occurred_at,
    'inventory_rule' AS resource_type,
    r.rule_key AS resource_id,
    NULL AS listing_task_id,
    'sandbox 低库存暂停规则' AS resource_name,
    NULL AS sku,
    NULL AS external_id,
    r.version AS version,
    CAST(NULL AS INTEGER) AS quantity,
    r.threshold AS threshold,
    r.enabled AS rule_enabled,
    CASE r.version WHEN 1 THEN '初始化库存规则配置' ELSE '更新库存规则配置' END AS summary,
    r.reason AS raw_detail,
    r.reason || ' ' || r.rule_key || ' ' || CAST(r.threshold AS TEXT) || ' ' ||
    CASE r.enabled WHEN 1 THEN '启用' ELSE '停用' END AS search_text
FROM inventory_rule_versions r

UNION ALL

SELECT
    'auth' AS domain,
    e.id AS source_id,
    e.event_type AS event_type,
    e.actor AS actor,
    e.occurred_at AS occurred_at,
    'auth_account' AS resource_type,
    COALESCE(e.target_user_id, e.target_username) AS resource_id,
    NULL AS listing_task_id,
    e.target_display_name AS resource_name,
    NULL AS sku,
    NULL AS external_id,
    CAST(NULL AS INTEGER) AS version,
    CAST(NULL AS INTEGER) AS quantity,
    CAST(NULL AS INTEGER) AS threshold,
    CAST(NULL AS INTEGER) AS rule_enabled,
    CASE e.event_type
        WHEN 'login_succeeded' THEN '登录成功'
        WHEN 'login_failed' THEN '登录失败'
        WHEN 'logout' THEN '退出登录'
        WHEN 'user_created' THEN '创建本地账号'
        WHEN 'user_updated' THEN '更新本地账号'
        WHEN 'password_changed' THEN '用户修改密码'
        WHEN 'password_reset' THEN '管理员重置密码'
        WHEN 'session_revoked' THEN '撤销登录会话'
        WHEN 'other_sessions_revoked' THEN '撤销其他登录会话'
        ELSE '认证事件'
    END AS summary,
    e.detail AS raw_detail,
    e.detail || ' ' || e.target_username || ' ' || e.target_display_name || ' ' || e.actor
        AS search_text
FROM auth_events e
"""

_DRAFT_FIELD_LABELS = {
    "title": "商品标题",
    "key_points": "卖点",
    "description": "商品描述",
    "search_terms": "搜索关键词",
    "attributes": "结构化属性",
}


class AuditStore:
    """以只读连接检索审核、执行和库存事件, 不从展示层反写业务表."""

    def __init__(self, database_path: DatabaseTarget) -> None:
        self._database_target = database_path

    @contextmanager
    def _connection(self) -> Generator[sqlite3.Connection, None, None]:
        """打开禁止写入的 SQLite 连接, 让审计查询无法误改原始证据."""
        with database_connection(self._database_target, read_only=True) as connection:
            yield connection

    def list_events(self, query: AuditEventQuery) -> AuditEventListResponse:
        """按筛选条件统一排序和分页, 总数与列表在同一数据库快照式查询流程内计算."""
        where_sql, parameters = self._where(query)
        with self._connection() as connection:
            count_row = connection.execute(
                # 联合查询和条件片段均为本模块常量, 用户值只通过占位符绑定.
                f"SELECT COUNT(*) AS total FROM ({_UNIFIED_EVENTS_SQL}) AS events {where_sql}",  # noqa: S608
                parameters,
            ).fetchone()
            rows = connection.execute(
                # 排序字段固定, 动态部分只来自白名单条件构造, 不接收原始 SQL 文本.
                f"""
                SELECT * FROM ({_UNIFIED_EVENTS_SQL}) AS events
                {where_sql}
                ORDER BY occurred_at DESC, domain ASC, source_id DESC
                LIMIT ? OFFSET ?
                """,  # noqa: S608
                [*parameters, query.limit, query.offset],
            ).fetchall()
        total = int(count_row["total"]) if count_row is not None else 0
        return AuditEventListResponse(
            items=[self._build_event(row) for row in rows],
            total=total,
            limit=query.limit,
            offset=query.offset,
        )

    @staticmethod
    def _where(query: AuditEventQuery) -> tuple[str, list[object]]:
        """构造参数化筛选条件; LIKE 通配符会被转义, 用户输入不能改变 SQL 结构."""
        clauses: list[str] = []
        parameters: list[object] = []
        if query.domain is not None:
            clauses.append("domain = ?")
            parameters.append(query.domain.value)
        if query.event_type is not None:
            clauses.append("event_type = ?")
            parameters.append(query.event_type)
        if query.actor is not None:
            clauses.append("LOWER(actor) LIKE LOWER(?) ESCAPE '\\'")
            parameters.append(_contains_pattern(query.actor))
        if query.occurred_from is not None:
            clauses.append("occurred_at >= ?")
            parameters.append(query.occurred_from.isoformat())
        if query.occurred_to is not None:
            clauses.append("occurred_at <= ?")
            parameters.append(query.occurred_to.isoformat())
        if query.q is not None:
            searched_columns = (
                "actor",
                "event_type",
                "summary",
                "search_text",
                "resource_id",
                "listing_task_id",
                "resource_name",
                "sku",
                "external_id",
                "CAST(quantity AS TEXT)",
            )
            clauses.append(
                "("
                + " OR ".join(
                    f"LOWER(COALESCE({column}, '')) LIKE LOWER(?) ESCAPE '\\'"
                    for column in searched_columns
                )
                + ")"
            )
            pattern = _contains_pattern(query.q)
            parameters.extend([pattern] * len(searched_columns))
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        return where_sql, parameters

    @staticmethod
    def _build_event(row: sqlite3.Row) -> AuditEvent:
        """把三类原始事件转换成统一模型, 并生成运营可读摘要与详情."""
        domain = AuditDomain(str(row["domain"]))
        event_type = str(row["event_type"])
        raw_detail = str(row["raw_detail"]) if row["raw_detail"] is not None else None
        # 规则反馈处置和 SLA 通知的 raw_detail 是固定模板文本; 其余审核事件才解析 JSON.
        if domain is AuditDomain.REVIEW and event_type not in {
            "rule_feedback_triaged",
            "review_sla_notified",
        }:
            detail = AuditStore._review_detail(event_type, raw_detail)
        else:
            detail = raw_detail
        quantity = int(row["quantity"]) if row["quantity"] is not None else None
        if domain is AuditDomain.INVENTORY and event_type == "inventory_reported":
            detail = f"库存数量: {quantity}"
        if domain is AuditDomain.RULES:
            # 规则原因与阈值属于不可变版本摘要, 导出和页面都直接展示同一内容.
            enabled = bool(row["rule_enabled"])
            detail = (
                f"规则 v{row['version']} · {'启用' if enabled else '停用'} · "
                f"触发阈值 {int(row['threshold'])} · 变更原因: {raw_detail or '未填写'}"
            )
        occurred_at = row["occurred_at"]
        resource_type = cast(
            Literal[
                "listing_task",
                "platform_execution",
                "inventory_sync_run",
                "inventory_rule",
                "auth_account",
            ],
            str(row["resource_type"]),
        )
        return AuditEvent(
            id=f"{domain.value}:{row['source_id']}",
            domain=domain,
            event_type=event_type,
            actor=str(row["actor"]),
            occurred_at=datetime.fromisoformat(str(occurred_at)),
            resource_type=resource_type,
            resource_id=str(row["resource_id"]),
            listing_task_id=(
                str(row["listing_task_id"]) if row["listing_task_id"] is not None else None
            ),
            resource_name=str(row["resource_name"]),
            sku=str(row["sku"]) if row["sku"] is not None else None,
            external_id=(str(row["external_id"]) if row["external_id"] is not None else None),
            version=int(row["version"]) if row["version"] is not None else None,
            quantity=quantity,
            summary=str(row["summary"]),
            detail=detail,
        )

    @staticmethod
    def _review_detail(event_type: str, raw_detail: str | None) -> str | None:
        """把审核事件 JSON 转成可读详情; 旧记录格式异常时保留空值而不破坏整页查询."""
        if raw_detail is None:
            return None
        try:
            parsed_details: object = json.loads(raw_detail)
        except (json.JSONDecodeError, TypeError):
            return None
        if not isinstance(parsed_details, dict):
            return None
        details = cast(dict[str, object], parsed_details)
        if event_type == "draft_edited":
            changed = details.get("changed_fields")
            if isinstance(changed, list):
                raw_fields = cast(list[object], changed)
                fields = [
                    _DRAFT_FIELD_LABELS.get(str(field), str(field))
                    for field in raw_fields
                    if isinstance(field, str)
                ]
                changed_detail = (
                    f"修改字段: {'、'.join(fields)}" if fields else "本次保存未改变草稿字段"
                )
                restored = details.get("restored_from_version")
                if isinstance(restored, int):
                    reason = details.get("comment")
                    suffix = f"; 原因: {reason}" if isinstance(reason, str) and reason else ""
                    return f"从版本 v{restored} 恢复; {changed_detail}{suffix}"
                return changed_detail
        comment = details.get("comment")
        return str(comment) if isinstance(comment, str) and comment else None


def _contains_pattern(value: str) -> str:
    """转义 LIKE 通配符, 让关键词中的 % 和下划线按普通字符搜索."""
    escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"
