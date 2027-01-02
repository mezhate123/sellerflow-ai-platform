"""上架草稿生成、人工修改和审核结论的 HTTP 接口."""

import re
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Response, status

from sellerflow.auth.access import AccessControl, actor_for
from sellerflow.auth.models import Permission, Role, User
from sellerflow.auth.store import AuthStore
from sellerflow.listing.errors import (
    AIProviderNotConfiguredError,
    AIProviderRequestError,
    InvalidAIResponseError,
    InvalidDraftEditError,
    InvalidTaskPlanError,
    InvalidTaskStateError,
    ListingTaskNotFoundError,
)
from sellerflow.listing.export import (
    ListingBatchExportRequest,
    ListingExportFormat,
    build_listing_batch_export,
    build_listing_export,
)
from sellerflow.listing.models import ListingDataSource, ListingSourceRequest, ProductSource
from sellerflow.listing.provider import ListingGenerator
from sellerflow.listing.task_models import (
    BatchListingCreateRequest,
    BatchListingCreateResponse,
    BatchListingCreateResult,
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
    TaskAssignmentFilter,
    TaskAssignmentRequest,
    TaskCommentCreateRequest,
    TaskCommentMention,
    TaskCommentResolveRequest,
    TaskPlanUpdateRequest,
    TaskRevisionRequest,
    TaskSort,
    TaskSourceRevisionRequest,
)
from sellerflow.listing.task_service import ListingTaskService
from sellerflow.listing.task_store import ReviewTaskStore, TaskAssignmentPermissionError


def create_listing_draft_router(
    generator: ListingGenerator,
    task_store: ReviewTaskStore,
    access: AccessControl,
    auth_store: AuthStore,
) -> APIRouter:
    """使用模型生成器和任务存储创建路由, 便于正式运行和测试时分别替换."""
    router = APIRouter(prefix="/api/v1/listing-drafts", tags=["listing-drafts"])
    service = ListingTaskService(generator=generator, store=task_store)

    @router.post(
        "",
        response_model=ListingTaskDetail,
        summary="生成并保存待审核的 Amazon US 商品上架草稿",
    )
    async def generate_listing_draft(
        source: ListingSourceRequest,
        user: Annotated[User, Depends(access.require(Permission.LISTING_CREATE))],
    ) -> ListingTaskDetail:
        """接收商品原始资料, 生成草稿后保存为审核任务并返回任务详情."""
        del user
        try:
            # 模型层只需要已校验的商品来源; 转回公共数据模型后再传给生成器.
            return await service.generate_task(ProductSource.model_validate(source.model_dump()))
        except AIProviderNotConfiguredError as exc:
            # 服务自身缺少模型凭据, 用 503 表示当前不可用, 此时不会创建任务.
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
            ) from exc
        except (AIProviderRequestError, InvalidAIResponseError) as exc:
            # 上游模型故障或输出无法通过核验时返回 502, 失败草稿不会进入数据库.
            raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc

    @router.get(
        "",
        response_model=ListingTaskListResponse,
        summary="分页查询上架审核任务列表",
    )
    def list_listing_tasks(
        user: Annotated[User, Depends(access.require(Permission.LISTING_READ))],
        status_filter: Annotated[
            ListingTaskStatus | None,
            Query(alias="status", description="按任务状态筛选, 不传时返回全部任务"),
        ] = None,
        query: Annotated[
            str | None,
            Query(alias="q", max_length=200, description="按 SKU 或商品名称进行不区分大小写搜索"),
        ] = None,
        data_source: Annotated[
            ListingDataSource | None,
            Query(description="按资料真实来源筛选"),
        ] = None,
        has_risk: Annotated[
            bool | None,
            Query(description="按当前版本是否命中风险文案筛选"),
        ] = None,
        has_missing_fields: Annotated[
            bool | None,
            Query(description="按当前版本是否存在缺失核心字段筛选"),
        ] = None,
        priority: Annotated[
            ListingTaskPriority | None,
            Query(description="按 low/normal/high/urgent 优先级筛选"),
        ] = None,
        overdue: Annotated[
            bool | None,
            Query(description="true 只看逾期, false 只看未逾期, 不传表示不限"),
        ] = None,
        sort: Annotated[
            TaskSort,
            Query(description="更新时间、风险、缺失、截止时间或优先级的排序方式"),
        ] = "updated_desc",
        assignment: Annotated[
            TaskAssignmentFilter,
            Query(description="any 全部, mine 我的待办, unassigned 未分配"),
        ] = "any",
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> ListingTaskListResponse:
        """按可组合条件筛选、排序并分页, 返回过滤后的任务总数供队列展示."""
        return service.list_tasks(
            status=status_filter,
            limit=limit,
            offset=offset,
            query=query,
            data_source=data_source,
            has_risk=has_risk,
            has_missing_fields=has_missing_fields,
            assigned_to_user_id=(
                user.id if assignment == "mine" and user.id != "local-unauthenticated" else None
            ),
            unassigned_only=assignment == "unassigned",
            priority=priority,
            overdue=overdue,
            sort=sort,
        )

    @router.post(
        "/batch",
        response_model=BatchListingCreateResponse,
        summary="批量生成并保存商品上架审核任务",
    )
    async def batch_create_listing_tasks(
        request: BatchListingCreateRequest,
        user: Annotated[User, Depends(access.require(Permission.LISTING_CREATE))],
    ) -> BatchListingCreateResponse:
        """顺序处理每个商品, 单条模型失败记入结果, 已创建任务不回滚."""
        del user
        results: list[BatchListingCreateResult] = []
        for index, item in enumerate(request.items, start=1):
            try:
                task = await service.generate_task(ProductSource.model_validate(item.model_dump()))
                results.append(
                    BatchListingCreateResult(
                        index=index, sku=item.sku, status="created", task_id=task.id
                    )
                )
            except (
                AIProviderNotConfiguredError,
                AIProviderRequestError,
                InvalidAIResponseError,
            ) as exc:
                results.append(
                    BatchListingCreateResult(
                        index=index, sku=item.sku, status="failed", error=str(exc)
                    )
                )
        created = sum(1 for item in results if item.status == "created")
        return BatchListingCreateResponse(
            total=len(results),
            created_count=created,
            failed_count=len(results) - created,
            results=results,
        )

    @router.post(
        "/batch-assignment",
        response_model=BatchTaskAssignmentResponse,
        summary="批量分配、认领或取消审核任务负责人",
    )
    def assign_listing_tasks(
        request: BatchTaskAssignmentRequest,
        user: Annotated[User, Depends(access.require(Permission.LISTING_REVIEW))],
    ) -> BatchTaskAssignmentResponse:
        """管理员可批量指定或取消负责人, 审核员只能批量认领或释放自己."""
        assignee_name: str | None = None
        desired_id = request.assignee_user_id
        if desired_id is not None:
            if user.role is not Role.ADMIN:
                # 审核员越权指定他人时直接拒绝, 不把目标账号是否存在暴露给越权请求.
                if desired_id != user.id:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN, detail="审核员只能认领自己"
                    )
                assignee_name = user.display_name
            else:
                target = next(
                    (item for item in auth_store.list_users() if item.id == desired_id), None
                )
                if target is None or not target.active:
                    raise HTTPException(
                        status_code=status.HTTP_404_NOT_FOUND, detail="负责人账号不存在或已停用"
                    )
                if target.role not in {Role.ADMIN, Role.REVIEWER}:
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        detail="负责人必须是启用中的管理员或审核员",
                    )
                assignee_name = target.display_name
        try:
            return service.assign_tasks(
                request,
                actor_for(user, "本地审核员"),
                assignee_name,
                actor_user_id=user.id,
                actor_is_admin=user.role is Role.ADMIN,
            )
        except ListingTaskNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except TaskAssignmentPermissionError as exc:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
        except InvalidTaskStateError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    @router.put(
        "/{task_id}/assignment", response_model=ListingTaskDetail, summary="分配或取消任务负责人"
    )
    def assign_listing_task(
        task_id: str,
        request: TaskAssignmentRequest,
        user: Annotated[User, Depends(access.require(Permission.LISTING_REVIEW))],
    ) -> ListingTaskDetail:
        """管理员可分配或改派, 审核员只能认领自己或释放自己的任务."""
        try:
            current = service.get_task(task_id)
            desired_id = request.assignee_user_id
            assignee_name: str | None = None
            if desired_id is None:
                if user.role is not Role.ADMIN and current.assigned_reviewer_id != user.id:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN, detail="只能释放分配给自己的任务"
                    )
            else:
                if user.role is not Role.ADMIN and desired_id != user.id:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN, detail="审核员只能认领自己"
                    )
                if (
                    user.role is not Role.ADMIN
                    and current.assigned_reviewer_id is not None
                    and current.assigned_reviewer_id != user.id
                ):
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN, detail="任务已分配给其他审核员"
                    )
                target = next(
                    (item for item in auth_store.list_users() if item.id == desired_id), None
                )
                if target is None or not target.active:
                    raise HTTPException(
                        status_code=status.HTTP_404_NOT_FOUND, detail="负责人账号不存在或已停用"
                    )
                if target.role not in {Role.ADMIN, Role.REVIEWER}:
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        detail="负责人必须是启用中的管理员或审核员",
                    )
                assignee_name = target.display_name
            return service.assign_task(
                task_id,
                request,
                actor_for(user, "本地审核员"),
                assignee_name,
            )
        except ListingTaskNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except InvalidTaskStateError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    @router.post(
        "/{task_id}/comments", response_model=ListingTaskDetail, summary="增加审核跟进备注"
    )
    def add_listing_comment(
        task_id: str,
        request: TaskCommentCreateRequest,
        user: Annotated[User, Depends(access.require(Permission.LISTING_EDIT))],
    ) -> ListingTaskDetail:
        """解析正文中的 @username, 只通知启用账号, 未知用户名保留为普通文本."""
        active = {item.username.casefold(): item for item in auth_store.list_users() if item.active}
        mentions: list[TaskCommentMention] = []
        seen: set[str] = set()
        for match in re.finditer(r"(?<![\w.])@([A-Za-z0-9_.-]{3,50})", request.body):
            target = active.get(match.group(1).casefold())
            if target is not None and target.id not in seen:
                seen.add(target.id)
                mentions.append(
                    TaskCommentMention(
                        user_id=target.id,
                        username=target.username,
                        display_name=target.display_name,
                    )
                )
        try:
            return service.add_comment(task_id, request, user.id, user.display_name, mentions)
        except ListingTaskNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    @router.post(
        "/{task_id}/comments/{comment_id}/resolve",
        response_model=ListingTaskDetail,
        summary="解决跟进备注",
    )
    def resolve_listing_comment(
        task_id: str,
        comment_id: Annotated[int, Path(ge=1)],
        request: TaskCommentResolveRequest,
        user: Annotated[User, Depends(access.require(Permission.LISTING_EDIT))],
    ) -> ListingTaskDetail:
        """记录解决人、时间和可选结论; 重复解决返回冲突."""
        try:
            return service.resolve_comment(task_id, comment_id, request, user.id, user.display_name)
        except ListingTaskNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except InvalidTaskStateError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    @router.post("/batch-export", summary="批量导出多个已批准内部定稿")
    def batch_export_listing_tasks(
        request: ListingBatchExportRequest,
        user: Annotated[User, Depends(access.require(Permission.LISTING_READ))],
    ) -> Response:
        """按请求顺序生成一份 CSV/JSON; 任一任务未批准时整批拒绝, 避免半份交接."""
        del user
        try:
            tasks = [service.get_task(task_id) for task_id in request.task_ids]
            exported = build_listing_batch_export(tasks, request.export_format)
        except ListingTaskNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except InvalidTaskStateError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        return Response(
            content=exported.content,
            media_type=exported.media_type,
            headers={"Content-Disposition": f'attachment; filename="{exported.filename}"'},
        )

    @router.get(
        "/workbench/my-work", response_model=PersonalWorkSummary, summary="读取我的待办与 @ 提醒"
    )
    def get_my_work(
        user: Annotated[User, Depends(access.require(Permission.LISTING_READ))],
    ) -> PersonalWorkSummary:
        """按可信登录身份汇总分配任务、未解决 @ 跟进和未分配数量."""
        return service.get_personal_work(user.id)

    @router.get(
        "/{task_id}",
        response_model=ListingTaskDetail,
        summary="查看单个上架审核任务详情",
    )
    def get_listing_task(
        task_id: str,
        user: Annotated[User, Depends(access.require(Permission.LISTING_READ))],
    ) -> ListingTaskDetail:
        """返回当前草稿、AI 原稿、依据、检查报告和操作历史."""
        del user
        try:
            return service.get_task(task_id)
        except ListingTaskNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    @router.get(
        "/{task_id}/versions",
        response_model=ListingVersionHistoryResponse,
        summary="查看任务全部修订版本与关联事件",
    )
    def list_listing_versions(
        task_id: str,
        user: Annotated[User, Depends(access.require(Permission.LISTING_READ))],
    ) -> ListingVersionHistoryResponse:
        """返回 AI 原稿、人工版本及各版本上的修改、审核或重开事件."""
        del user
        try:
            return service.list_versions(task_id)
        except ListingTaskNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    @router.get(
        "/{task_id}/versions/{version}",
        response_model=ListingVersionDetail,
        summary="读取指定历史版本用于对照",
    )
    def get_listing_version(
        task_id: str,
        version: Annotated[int, Path(ge=1)],
        user: Annotated[User, Depends(access.require(Permission.LISTING_READ))],
    ) -> ListingVersionDetail:
        """返回指定不可变版本的草稿、事实与检查报告, 不修改当前任务."""
        del user
        try:
            return service.get_version(task_id, version)
        except ListingTaskNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    @router.post(
        "/{task_id}/versions/{version}/restore",
        response_model=ListingTaskDetail,
        summary="把历史版本恢复为新的可审核草稿",
    )
    def restore_listing_version(
        task_id: str,
        version: Annotated[int, Path(ge=1)],
        request: RestoreVersionRequest,
        user: Annotated[User, Depends(access.require(Permission.LISTING_EDIT))],
    ) -> ListingTaskDetail:
        """追加新版本并重新运行当前检查; 原历史版本和当前已通过的定稿都不被覆盖."""
        try:
            return service.restore_version(
                task_id,
                version,
                request,
                actor_for(user, "当前编辑人"),
            )
        except ListingTaskNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except InvalidTaskStateError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        except InvalidDraftEditError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
            ) from exc

    @router.post(
        "/{task_id}/revisions",
        response_model=ListingTaskDetail,
        summary="从已批准定稿发起新修订任务",
    )
    def create_listing_revision(
        task_id: str,
        request: TaskRevisionRequest,
        user: Annotated[User, Depends(access.require(Permission.LISTING_EDIT))],
    ) -> ListingTaskDetail:
        """复制定稿为新待审核任务, 记录来源版本和原因; 原已批准任务保持不变."""
        try:
            return service.create_revision_task(task_id, request, actor_for(user, "当前编辑人"))
        except ListingTaskNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except InvalidTaskStateError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        except InvalidDraftEditError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
            ) from exc

    @router.post(
        "/{task_id}/source-revisions",
        response_model=ListingTaskDetail,
        summary="用更新后的商品资料派生新的待审核任务",
    )
    async def create_listing_source_revision(
        task_id: str,
        request: TaskSourceRevisionRequest,
        user: Annotated[User, Depends(access.require(Permission.LISTING_EDIT))],
    ) -> ListingTaskDetail:
        """用修正后的名称和原文重新生成待审核任务, 原任务及其历史保持不变."""
        try:
            return await service.create_source_revision_task(
                task_id, request, actor_for(user, "当前编辑人")
            )
        except ListingTaskNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except InvalidDraftEditError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
            ) from exc
        except AIProviderNotConfiguredError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
            ) from exc
        except (AIProviderRequestError, InvalidAIResponseError) as exc:
            raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc

    @router.get("/{task_id}/export", summary="下载已批准的内部定稿用于交接")
    def export_listing_task(
        task_id: str,
        user: Annotated[User, Depends(access.require(Permission.LISTING_READ))],
        export_format: Annotated[
            ListingExportFormat,
            Query(alias="format", description="JSON 结构化交接或 CSV 表格交接"),
        ] = "json",
    ) -> Response:
        """只导出已批准定稿的页面内容和必要审核元数据, 不包含原始供应商资料."""
        del user
        try:
            exported = build_listing_export(service.get_task(task_id), export_format)
        except ListingTaskNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except InvalidTaskStateError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        return Response(
            content=exported.content,
            media_type=exported.media_type,
            headers={"Content-Disposition": f'attachment; filename="{exported.filename}"'},
        )

    @router.patch(
        "/{task_id}",
        response_model=ListingTaskDetail,
        summary="保存运营对草稿的人工修改",
    )
    def edit_listing_task(
        task_id: str,
        request: DraftEditRequest,
        user: Annotated[User, Depends(access.require(Permission.LISTING_EDIT))],
    ) -> ListingTaskDetail:
        """把运营修改保存为新的草稿版本, 并返回重新计算后的检查报告."""
        trusted_request = request.model_copy(
            update={"editor_name": actor_for(user, request.editor_name)}
        )
        try:
            return service.edit_draft(task_id, trusted_request)
        except ListingTaskNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except InvalidTaskStateError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        except InvalidDraftEditError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
            ) from exc

    @router.patch(
        "/{task_id}/plan",
        response_model=ListingTaskDetail,
        summary="调整任务的优先级与截止时间",
    )
    def update_listing_plan(
        task_id: str,
        request: TaskPlanUpdateRequest,
        user: Annotated[User, Depends(access.require(Permission.LISTING_EDIT))],
    ) -> ListingTaskDetail:
        """仅待审核或已退回任务可调整计划; 显式 due_at=null 取消截止时间."""
        try:
            return service.update_plan(
                task_id,
                request,
                actor_for(user, "本地审核员"),
            )
        except ListingTaskNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except InvalidTaskStateError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        except InvalidTaskPlanError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
            ) from exc

    @router.post(
        "/batch-reopen",
        response_model=BatchReopenResponse,
        summary="批量重新打开已退回审核任务继续修订",
    )
    def reopen_listing_tasks(
        request: BatchReopenRequest,
        user: Annotated[User, Depends(access.require(Permission.LISTING_REVIEW))],
    ) -> BatchReopenResponse:
        """在单事务中重开整批已退回任务; 操作人来自认证会话, 不修改草稿版本."""
        try:
            return service.reopen_returned_tasks(request, actor_for(user, "当前审核人"))
        except ListingTaskNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except InvalidTaskStateError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    @router.post(
        "/{task_id}/review",
        response_model=ListingTaskDetail,
        summary="提交运营审核结论: 通过或退回修改",
    )
    def review_listing_task(
        task_id: str,
        request: ReviewDecisionRequest,
        user: Annotated[User, Depends(access.require(Permission.LISTING_REVIEW))],
    ) -> ListingTaskDetail:
        """记录审核人、时间、意见和最终版本; 审核通过不会写入真实店铺."""
        trusted_request = request.model_copy(
            update={"reviewer_name": actor_for(user, request.reviewer_name)}
        )
        try:
            return service.submit_review(task_id, trusted_request)
        except ListingTaskNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except InvalidTaskStateError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    @router.post(
        "/{task_id}/reopen",
        response_model=ListingTaskDetail,
        summary="重新打开已退回任务继续修订",
    )
    def reopen_listing_task(
        task_id: str,
        request: ReopenRevisionRequest,
        user: Annotated[User, Depends(access.require(Permission.LISTING_REVIEW))],
    ) -> ListingTaskDetail:
        """记录重开原因并把退回任务恢复为待审核; 不修改原版本和退回历史."""
        try:
            return service.reopen_returned_task(task_id, request, actor_for(user, "当前审核人"))
        except ListingTaskNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except InvalidTaskStateError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    @router.put(
        "/{task_id}/issues/{issue_id}", response_model=ListingTaskDetail, summary="处理一条审核问题"
    )
    def resolve_issue(
        task_id: str,
        issue_id: str,
        request: IssueResolutionRequest,
        user: Annotated[User, Depends(access.require(Permission.LISTING_EDIT))],
    ) -> ListingTaskDetail:
        """记录接受风险或不适用及理由; 操作人由认证会话覆盖, 审批门禁重新核对."""
        try:
            return service.resolve_issue(task_id, issue_id, request, actor_for(user, "当前审核人"))
        except ListingTaskNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except InvalidTaskStateError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    @router.post(
        "/{task_id}/feedback/issues",
        response_model=ListingTaskDetail,
        summary="反馈一条检查问题是有效问题还是误报",
    )
    def record_issue_feedback(
        task_id: str,
        request: IssueAccuracyFeedbackRequest,
        user: Annotated[User, Depends(access.require(Permission.LISTING_REVIEW))],
    ) -> ListingTaskDetail:
        """追加规则准确性反馈; 操作人来自认证身份, 已关闭任务仍可用于试用复盘."""
        try:
            return service.record_issue_feedback(task_id, request, actor_for(user, "当前审核人"))
        except ListingTaskNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except InvalidTaskStateError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    @router.post(
        "/{task_id}/feedback/missed",
        response_model=ListingTaskDetail,
        summary="记录审核人发现的疑似漏报",
    )
    def report_missed_issue(
        task_id: str,
        request: MissedIssueReportRequest,
        user: Annotated[User, Depends(access.require(Permission.LISTING_REVIEW))],
    ) -> ListingTaskDetail:
        """保存当前版本发现的漏报线索, 不修改草稿、问题清单或审核结论."""
        try:
            return service.report_missed_issue(task_id, request, actor_for(user, "当前审核人"))
        except ListingTaskNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except InvalidTaskStateError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    return router
