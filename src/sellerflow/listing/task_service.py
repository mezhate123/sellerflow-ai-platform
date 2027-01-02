"""把审核任务生成、人工修改和审核结论编排成可持久化的工作流."""

from sellerflow.listing.errors import InvalidDraftEditError, InvalidTaskStateError
from sellerflow.listing.models import (
    GeneratedListingContent,
    ListingDataSource,
    ListingDraftResponse,
    ProductSource,
)
from sellerflow.listing.provider import ListingGenerator
from sellerflow.listing.review import find_unknown_field_references, review_listing
from sellerflow.listing.service import ListingDraftService
from sellerflow.listing.task_models import (
    BatchReopenRequest,
    BatchReopenResponse,
    BatchTaskAssignmentRequest,
    BatchTaskAssignmentResponse,
    DraftEditRequest,
    IssueAccuracyFeedbackRequest,
    IssueResolutionRequest,
    ListingTaskDetail,
    ListingTaskListResponse,
    ListingTaskPriority,
    ListingTaskStatus,
    ListingVersionDetail,
    ListingVersionHistoryResponse,
    MissedIssueReportRequest,
    PersonalWorkSummary,
    ReopenRevisionRequest,
    RestoreVersionRequest,
    ReviewDecisionRequest,
    TaskAssignmentRequest,
    TaskCommentCreateRequest,
    TaskCommentMention,
    TaskCommentResolveRequest,
    TaskPlanUpdateRequest,
    TaskRevisionRequest,
    TaskSort,
    TaskSourceRevisionRequest,
)
from sellerflow.listing.task_store import ReviewTaskStore


class ListingTaskService:
    """负责生成并保存任务、保存人工修改以及提交审核结论."""

    def __init__(self, generator: ListingGenerator, store: ReviewTaskStore) -> None:
        self._generation = ListingDraftService(generator)
        self._store = store

    async def generate_task(self, source: ProductSource) -> ListingTaskDetail:
        """调用模型生成草稿并立即保存成待审核任务."""
        # 只有模型输出通过原文依据核对和风险检查后才会进入数据库.
        generated = await self._generation.create_draft(source)
        return self._store.create_task(source, generated)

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
        """把组合筛选和排序委托给存储层, 接口层不直接拼接查询逻辑."""
        return self._store.list_tasks(
            status=status,
            limit=limit,
            offset=offset,
            query=query,
            data_source=data_source,
            has_risk=has_risk,
            has_missing_fields=has_missing_fields,
            assigned_to_user_id=assigned_to_user_id,
            unassigned_only=unassigned_only,
            priority=priority,
            overdue=overdue,
            sort=sort,
        )

    def get_task(self, task_id: str) -> ListingTaskDetail:
        """读取一个任务的当前草稿、原始 AI 草稿和全部操作历史."""
        return self._store.get_task(task_id)

    def get_personal_work(self, user_id: str) -> PersonalWorkSummary:
        """读取当前登录用户的个人待办与未解决 @ 提醒."""
        return self._store.get_personal_work(user_id)

    def list_versions(self, task_id: str) -> ListingVersionHistoryResponse:
        """读取全部不可变版本及关联事件, 供多轮修订时间线和版本对照使用."""
        return self._store.list_versions(task_id)

    def get_version(self, task_id: str, version: int) -> ListingVersionDetail:
        """读取指定历史版本的草稿、事实和检查报告."""
        return self._store.get_version(task_id, version)

    def restore_version(
        self,
        task_id: str,
        source_version: int,
        request: RestoreVersionRequest,
        editor_name: str,
    ) -> ListingTaskDetail:
        """把历史页面文案恢复为新草稿版本, 重新核对依据和当前规则后再进入审核."""
        current = self._store.get_task(task_id)
        if current.status != ListingTaskStatus.NEEDS_REVIEW:
            raise InvalidTaskStateError("只有待审核任务可以从历史版本恢复为新草稿")
        if source_version == current.current_version:
            raise InvalidTaskStateError("来源版本就是当前版本, 无需恢复")
        source = self._store.get_version(task_id, source_version)
        restored_content = GeneratedListingContent(facts=current.facts, draft=source.draft)
        unknown_references = find_unknown_field_references(restored_content)
        if unknown_references:
            raise InvalidDraftEditError(
                "历史版本引用了当前任务已不存在的事实: " + "; ".join(unknown_references)
            )
        # 恢复只复制页面文案, 检查和缺失提示始终按当前事实与当前规则重新计算.
        review = review_listing(restored_content)
        return self._store.save_human_version(
            task_id=task_id,
            editor_name=editor_name,
            draft=source.draft,
            review=review,
            comment=request.reason,
            restored_from_version=source_version,
        )

    def assign_task(
        self,
        task_id: str,
        request: TaskAssignmentRequest,
        actor: str,
        assignee_name: str | None,
    ) -> ListingTaskDetail:
        """由接口完成身份与权限校验后, 写入负责人状态和留痕事件."""
        return self._store.assign_task(
            task_id,
            request.assignee_user_id,
            assignee_name,
            actor,
            request.reason,
        )

    def assign_tasks(
        self,
        request: BatchTaskAssignmentRequest,
        actor: str,
        assignee_name: str | None,
        *,
        actor_user_id: str,
        actor_is_admin: bool,
    ) -> BatchTaskAssignmentResponse:
        """把整批负责人调整交给存储层单事务执行, 成功后按请求顺序返回详情."""
        items = self._store.assign_tasks(
            request,
            assignee_name,
            actor,
            actor_user_id=actor_user_id,
            actor_is_admin=actor_is_admin,
        )
        return BatchTaskAssignmentResponse(updated_count=len(items), items=items)

    def update_plan(
        self,
        task_id: str,
        request: TaskPlanUpdateRequest,
        actor: str,
    ) -> ListingTaskDetail:
        """由接口校验可信身份后, 更新优先级/截止时间并记录前后值."""
        return self._store.update_plan(task_id, request, actor)

    def create_revision_task(
        self, task_id: str, request: TaskRevisionRequest, actor: str
    ) -> ListingTaskDetail:
        """从已批准定稿复制出新待审核任务, 保留来源链接并按当前规则重算."""
        current = self._store.get_task(task_id)
        if current.status != ListingTaskStatus.APPROVED or current.approved_version is None:
            raise InvalidTaskStateError("只有已批准定稿可以发起修订任务")
        if current.current_version != current.approved_version:
            raise InvalidTaskStateError("定稿版本与当前版本不一致, 无法发起修订")
        sku = request.new_sku or current.sku
        source = ProductSource(
            sku=sku,
            product_name=current.product_name,
            source_text=current.source.source_text,
            target_marketplace=current.target_marketplace,
            data_source=current.data_source,
            trial_cohort=current.trial_cohort,
        )
        content = GeneratedListingContent(facts=current.facts, draft=current.draft)
        unknown = find_unknown_field_references(content)
        if unknown:
            raise InvalidDraftEditError("定稿引用了不存在的商品事实: " + "; ".join(unknown))
        review = review_listing(content)
        generated = ListingDraftResponse(
            sku=sku,
            target_marketplace=current.target_marketplace,
            generator_model=f"revision-of-{task_id[:8]}-v{current.approved_version}",
            facts=current.facts,
            draft=current.draft,
            review=review,
        )
        return self._store.create_task(
            source,
            generated,
            created_by=actor,
            creation_details={
                "revision_of_task_id": task_id,
                "revision_of_version": current.approved_version,
                "revision_kind": "approved_final",
                "comment": request.reason,
            },
        )

    async def create_source_revision_task(
        self, task_id: str, request: TaskSourceRevisionRequest, actor: str
    ) -> ListingTaskDetail:
        """用修正或补充后的商品资料派生新任务, 重新调用模型并保留来源谱系."""
        current = self._store.get_task(task_id)
        # 商品名称和原文都未变化时拒绝, 防止只换 SKU 或无意义地重复生成任务.
        if (
            request.product_name == current.product_name
            and request.source_text == current.source.source_text
        ):
            raise InvalidDraftEditError(
                "商品名称和原始资料内容都与来源任务一致, 请至少修改一项后再创建派生任务"
            )
        sku = request.new_sku or current.sku
        # 目标站点、数据来源和真实试用批次由服务端继承, 客户端不能借派生任务篡改来源.
        source = ProductSource(
            sku=sku,
            product_name=request.product_name,
            source_text=request.source_text,
            target_marketplace=current.target_marketplace,
            data_source=current.data_source,
            trial_cohort=current.trial_cohort,
        )
        # 先完成模型生成与确定性检查, 失败时不会写入任何新任务或来源链接.
        generated = await self._generation.create_draft(source)
        changed_fields: list[str] = []
        if request.product_name != current.product_name:
            changed_fields.append("product_name")
        if request.source_text != current.source.source_text:
            changed_fields.append("source_text")
        if sku != current.sku:
            changed_fields.append("sku")
        return self._store.create_task(
            source,
            generated,
            created_by=actor,
            creation_details={
                "revision_of_task_id": task_id,
                "revision_of_version": current.current_version,
                "revision_kind": "source_update",
                "changed_fields": changed_fields,
                "comment": request.reason,
            },
        )

    def add_comment(
        self,
        task_id: str,
        request: TaskCommentCreateRequest,
        author_id: str,
        author_name: str,
        mentions: list[TaskCommentMention],
    ) -> ListingTaskDetail:
        """保存协作备注, 通知对象只保存服务端解析出的启用账号快照."""
        return self._store.add_comment(task_id, author_id, author_name, request.body, mentions)

    def resolve_comment(
        self,
        task_id: str,
        comment_id: int,
        request: TaskCommentResolveRequest,
        actor_id: str,
        actor_name: str,
    ) -> ListingTaskDetail:
        """由具备审核权限的协作者解决跟进备注."""
        return self._store.resolve_comment(task_id, comment_id, actor_id, actor_name, request.note)

    def edit_draft(self, task_id: str, request: DraftEditRequest) -> ListingTaskDetail:
        """校验人工修改稿并追加为新版本, 同时重新计算风险提示."""
        current = self._store.get_task(task_id)
        if current.status != ListingTaskStatus.NEEDS_REVIEW:
            raise InvalidTaskStateError(
                f"审核任务当前状态为 {current.status.value}, 只有待审核任务可以保存修改"
            )

        edited_content = GeneratedListingContent(facts=current.facts, draft=request.draft)
        unknown_references = find_unknown_field_references(edited_content)
        if unknown_references:
            raise InvalidDraftEditError(
                "人工修改稿引用了不存在的商品事实: " + "; ".join(unknown_references)
            )

        # 缺失字段由商品事实决定, 风险文案由英文草稿决定, 因此人工修改后只重算检查报告.
        review = review_listing(edited_content)
        return self._store.save_human_version(
            task_id=task_id,
            editor_name=request.editor_name,
            draft=request.draft,
            review=review,
        )

    def submit_review(
        self,
        task_id: str,
        request: ReviewDecisionRequest,
    ) -> ListingTaskDetail:
        """提交通过或退回结论, 状态变更与操作记录在同一数据库事务内完成."""
        return self._store.submit_review(task_id, request)

    def reopen_returned_task(
        self, task_id: str, request: ReopenRevisionRequest, actor: str
    ) -> ListingTaskDetail:
        """用可信操作人重新打开退回任务, 让原版本进入可修订状态并保留退回历史."""
        return self._store.reopen_returned_task(task_id, request.reason, actor)

    def reopen_returned_tasks(self, request: BatchReopenRequest, actor: str) -> BatchReopenResponse:
        """把整批已退回任务交给存储层单事务重开, 成功后按请求顺序返回详情."""
        items = self._store.reopen_returned_tasks(request, actor)
        return BatchReopenResponse(updated_count=len(items), items=items)

    def resolve_issue(
        self, task_id: str, issue_id: str, request: IssueResolutionRequest, actor: str
    ) -> ListingTaskDetail:
        """用可信操作人记录问题处理结论, 供审批门禁和历史核查."""
        return self._store.resolve_issue(task_id, issue_id, request.decision, request.reason, actor)

    def record_issue_feedback(
        self, task_id: str, request: IssueAccuracyFeedbackRequest, actor: str
    ) -> ListingTaskDetail:
        """记录审核人对规则判断准确性的判断, 不改变问题和审批状态."""
        return self._store.record_issue_feedback(
            task_id,
            request.issue_id,
            request.classification,
            request.note,
            actor,
        )

    def report_missed_issue(
        self, task_id: str, request: MissedIssueReportRequest, actor: str
    ) -> ListingTaskDetail:
        """保存审核人发现的疑似漏报, 作为规则评估线索; 来源需由任务信息单独判断."""
        return self._store.report_missed_issue(
            task_id,
            request.category,
            request.section,
            request.excerpt,
            request.note,
            actor,
        )
