"""登录、当前会话与注销 HTTP 接口."""

import re
from typing import Annotated

from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response, status

from sellerflow.auth.access import SESSION_COOKIE, AccessControl, authenticate_request
from sellerflow.auth.errors import (
    CurrentSessionRevocationError,
    InvalidCredentialsError,
    InvalidCurrentPasswordError,
    LastAdminProtectionError,
    PasswordUnchangedError,
    SelfPasswordResetError,
    SessionNotFoundError,
    UserAlreadyExistsError,
    UserNotFoundError,
)
from sellerflow.auth.models import (
    ActiveSession,
    LoginRequest,
    PasswordChangeRequest,
    PasswordMutationResponse,
    PasswordResetRequest,
    Permission,
    SessionMutationResponse,
    SessionRecord,
    SessionResponse,
    User,
    UserCreateRequest,
    UserUpdateRequest,
)
from sellerflow.auth.store import AuthStore

_SESSION_ID_PATTERN = re.compile(r"^[0-9a-f]{32}$")


def _validate_session_id(session_id: str) -> None:
    """拒绝不符合固定格式的公开会话编号, 并统一返回中文 422 原因."""
    if _SESSION_ID_PATTERN.fullmatch(session_id) is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="会话编号格式无效",
        )


def create_auth_router(
    store: AuthStore,
    access: AccessControl,
    *,
    session_ttl_seconds: int = 43_200,
    cookie_secure: bool = False,
) -> APIRouter:
    """创建认证路由; Cookie 设置 HttpOnly 与 SameSite=Lax, 生产部署应启用 Secure."""
    router = APIRouter(prefix="/api/v1/auth", tags=["auth"])

    @router.post("/login", response_model=SessionResponse, summary="登录本地账号")
    def login(request: LoginRequest, http_request: Request, response: Response) -> SessionResponse:
        """验证密码并签发随机会话; 失败统一返回 401, 不泄露账号是否存在."""
        # 仅使用直连客户端地址, 不信任任意 X-Forwarded-For, 避免攻击者伪造来源绕过限流.
        client = http_request.client.host if http_request.client is not None else "unknown"
        normalized_username = request.username.strip().lower()
        attempt_key = f"{normalized_username}:{client}"
        retry_after = store.login_retry_after(attempt_key)
        if retry_after > 0:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="登录失败次数过多, 请稍后再试",
                headers={"Retry-After": str(retry_after)},
            )
        try:
            user = store.authenticate(request.username, request.password)
        except InvalidCredentialsError as exc:
            locked_seconds = store.record_login_failure(attempt_key, normalized_username)
            store.record_event(
                "login_failed",
                request.username.strip().lower(),
                None,
                request.username.strip().lower(),
                "未验证登录用户",
                "凭据无效或账号已停用",
            )
            if locked_seconds > 0:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="登录失败次数过多, 请稍后再试",
                    headers={"Retry-After": str(locked_seconds)},
                ) from exc
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=str(exc),
            ) from exc
        grant = store.create_session(user, ttl_seconds=session_ttl_seconds)
        store.clear_login_failures(attempt_key)
        store.record_event(
            "login_succeeded",
            user.audit_actor,
            user.id,
            user.username,
            user.display_name,
            "本地密码登录成功",
        )
        response.set_cookie(
            key=SESSION_COOKIE,
            value=grant.token,
            max_age=session_ttl_seconds,
            httponly=True,
            secure=cookie_secure,
            samesite="lax",
            path="/",
        )
        return SessionResponse(
            user=grant.user,
            csrf_token=grant.csrf_token,
            expires_at=grant.expires_at,
        )

    @router.get("/session", response_model=SessionResponse, summary="读取当前登录会话")
    def get_session(
        request: Request,
        session_token: Annotated[str | None, Cookie(alias=SESSION_COOKIE)] = None,
    ) -> SessionResponse:
        """仅对有效 Cookie 返回当前用户; 原始会话令牌不会再出现在响应中."""
        record = authenticate_request(store, request, session_token)
        return SessionResponse(
            user=record.user,
            csrf_token=record.csrf_token,
            expires_at=record.expires_at,
        )

    @router.post("/logout", status_code=status.HTTP_204_NO_CONTENT, summary="注销当前会话")
    def logout(
        request: Request,
        response: Response,
        session_token: Annotated[str | None, Cookie(alias=SESSION_COOKIE)] = None,
    ) -> Response:
        """校验 CSRF 后撤销服务端会话并清除浏览器 Cookie."""
        record = authenticate_request(store, request, session_token)
        if session_token is not None:
            store.revoke_session(session_token)
        store.record_event(
            "logout",
            record.user.audit_actor,
            record.user.id,
            record.user.username,
            record.user.display_name,
            "用户主动注销",
        )
        response.delete_cookie(SESSION_COOKIE, path="/", samesite="lax", secure=cookie_secure)
        response.status_code = status.HTTP_204_NO_CONTENT
        return response

    @router.get("/sessions", response_model=list[ActiveSession], summary="查看本人活动会话")
    def list_active_sessions(
        record: Annotated[
            SessionRecord,
            Depends(access.require_session(Permission.AUTH_SELF)),
        ],
    ) -> list[ActiveSession]:
        """只读返回当前账号有效会话, 当前浏览器会话以标记区分且响应不含令牌材料."""
        if record.session_id is None:
            return []
        return store.list_active_sessions(record.user.id, record.session_id)

    @router.post(
        "/sessions/revoke-others",
        response_model=SessionMutationResponse,
        summary="撤销其他全部登录会话",
    )
    def revoke_other_active_sessions(
        record: Annotated[
            SessionRecord,
            Depends(access.require_session(Permission.AUTH_SELF)),
        ],
    ) -> SessionMutationResponse:
        """幂等撤销当前账号其他全部会话; 没有其他会话时返回零且不追加审计."""
        if record.session_id is None:
            revoked_count = 0
        else:
            revoked_count = store.revoke_other_sessions(
                record.user.id,
                record.session_id,
                record.user.audit_actor,
            )
        return SessionMutationResponse(
            message="已撤销其他全部活动会话",
            revoked_count=revoked_count,
        )

    @router.delete(
        "/sessions/{session_id}",
        response_model=SessionMutationResponse,
        summary="撤销本人的一条其他登录会话",
    )
    def revoke_active_session(
        session_id: str,
        record: Annotated[
            SessionRecord,
            Depends(access.require_session(Permission.AUTH_SELF)),
        ],
    ) -> SessionMutationResponse:
        """撤销当前账号的其他有效会话; 当前会话、无效目标和非法编号分别明确拒绝."""
        _validate_session_id(session_id)
        if record.session_id is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="登录会话不存在")
        try:
            store.revoke_other_session(
                record.user.id,
                record.session_id,
                session_id,
                record.user.audit_actor,
            )
        except CurrentSessionRevocationError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        except SessionNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        return SessionMutationResponse(message="登录会话已撤销", revoked_count=1)

    @router.post(
        "/change-password",
        response_model=PasswordMutationResponse,
        summary="验证当前密码后修改本人密码",
    )
    def change_password(
        request: PasswordChangeRequest,
        response: Response,
        user: Annotated[User, Depends(access.require(Permission.AUTH_SELF))],
    ) -> PasswordMutationResponse:
        """成功后撤销本人全部会话并清除当前浏览器 Cookie, 用户必须重新登录."""
        try:
            store.change_password(user.id, request.current_password, request.new_password)
        except InvalidCurrentPasswordError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        except PasswordUnchangedError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
            ) from exc
        except (UserNotFoundError, ValueError) as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        response.delete_cookie(SESSION_COOKIE, path="/", samesite="lax", secure=cookie_secure)
        return PasswordMutationResponse(message="密码已修改, 请使用新密码重新登录")

    return router


def create_user_admin_router(store: AuthStore, access: AccessControl) -> APIRouter:
    """创建仅管理员可用的账号管理接口, 所有变更写入认证审计."""
    router = APIRouter(prefix="/api/v1/auth/users", tags=["auth-users"])

    @router.get("", response_model=list[User], summary="查看本地账号")
    def list_users(
        user: Annotated[User, Depends(access.require(Permission.USERS_MANAGE))],
    ) -> list[User]:
        """返回公开用户字段, 不包含密码哈希或会话信息."""
        del user
        return store.list_users()

    @router.post(
        "", response_model=User, status_code=status.HTTP_201_CREATED, summary="创建本地账号"
    )
    def create_user(
        request: UserCreateRequest,
        actor: Annotated[User, Depends(access.require(Permission.USERS_MANAGE))],
    ) -> User:
        """创建账号并记录创建人; 密码不会进入事件详情或响应."""
        try:
            created = store.create_user(
                request.username, request.display_name, request.password, request.role
            )
        except (ValueError, UserAlreadyExistsError) as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        store.record_event(
            "user_created",
            actor.audit_actor,
            created.id,
            created.username,
            created.display_name,
            f"创建账号, 角色 {created.role.value}",
        )
        return created

    @router.patch("/{user_id}", response_model=User, summary="更新账号角色与状态")
    def update_user(
        user_id: str,
        request: UserUpdateRequest,
        actor: Annotated[User, Depends(access.require(Permission.USERS_MANAGE))],
    ) -> User:
        """调整角色、显示名或启停状态, 最后一名启用管理员受保护."""
        try:
            return store.update_user(user_id, request, actor.audit_actor)
        except UserNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except LastAdminProtectionError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        except UserAlreadyExistsError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    @router.post(
        "/{user_id}/reset-password",
        response_model=PasswordMutationResponse,
        summary="管理员重置其他本地账号密码",
    )
    def reset_password(
        user_id: str,
        request: PasswordResetRequest,
        actor: Annotated[User, Depends(access.require(Permission.USERS_MANAGE))],
    ) -> PasswordMutationResponse:
        """保留目标角色与启停状态, 撤销目标全部会话并清除旧锁定; 不返回任何密码材料."""
        try:
            target = store.reset_password(
                user_id,
                request.new_password,
                request.reason,
                actor.id,
                actor.audit_actor,
            )
        except UserNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except SelfPasswordResetError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        except PasswordUnchangedError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
            ) from exc
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
            ) from exc
        status_note = "; 账号仍为停用状态" if not target.active else ""
        return PasswordMutationResponse(
            message=f"账号 {target.username} 的密码已重置, 全部会话已撤销并清除失败锁定"
            f"{status_note}"
        )

    return router
