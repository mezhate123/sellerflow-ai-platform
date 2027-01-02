"""FastAPI 认证依赖与角色权限检查; 所有路由复用同一授权入口."""

from collections.abc import Callable
from datetime import UTC, datetime

from fastapi import Cookie, HTTPException, Request, status

from sellerflow.auth.models import Permission, Role, SessionRecord, User
from sellerflow.auth.store import AuthStore

SESSION_COOKIE = "sellerflow_session"
CSRF_HEADER = "X-CSRF-Token"
_UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_LEGACY_LOCAL_USER = User(
    id="local-unauthenticated",
    username="local",
    display_name="本地试用用户",
    role=Role.ADMIN,
    created_at=datetime(2026, 1, 1, tzinfo=UTC),
)


class AccessControl:
    """在正式模式下验证会话、CSRF 与权限, 仅在显式测试/本地参数下允许兼容模式."""

    def __init__(self, store: AuthStore, enabled: bool = True) -> None:
        self._store = store
        self.enabled = enabled

    def require(self, permission: Permission) -> Callable[..., User]:
        """生成某个权限的 FastAPI 依赖, 中间件缺失时也不能绕过角色矩阵."""
        if not self.enabled:

            def local_user() -> User:
                """兼容模式返回固定本地管理员标识, 仅由 create_app 显式关闭认证时使用."""
                return _LEGACY_LOCAL_USER

            return local_user

        def dependency(
            request: Request,
            session_token: str | None = Cookie(default=None, alias=SESSION_COOKIE),
        ) -> User:
            """验证浏览器会话与写请求 CSRF, 再检查路由要求的最小权限."""
            return self._authorized_session(permission, request, session_token).user

        return dependency

    def require_session(self, permission: Permission) -> Callable[..., SessionRecord]:
        """返回已认证会话上下文, 让会话管理接口能识别当前浏览器会话."""
        if not self.enabled:

            def local_session() -> SessionRecord:
                """兼容模式使用不含原始令牌与 CSRF 的合成会话, 不提供真实账号会话管理."""
                return SessionRecord(
                    user=_LEGACY_LOCAL_USER,
                    csrf_token="",
                    expires_at=datetime.max.replace(tzinfo=UTC),
                    session_id=None,
                )

            return local_session

        def dependency(
            request: Request,
            session_token: str | None = Cookie(default=None, alias=SESSION_COOKIE),
        ) -> SessionRecord:
            """校验 Cookie 会话、权限矩阵与写请求 CSRF 后返回可信会话上下文."""
            return self._authorized_session(permission, request, session_token)

        return dependency

    def _authorized_session(
        self,
        permission: Permission,
        request: Request,
        session_token: str | None,
    ) -> SessionRecord:
        """统一执行认证、角色授权和写请求 CSRF 检查, 避免各入口产生权限差异."""
        record = authenticate_request(self._store, request, session_token)
        if permission not in self._permissions(record.user.role):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"当前角色 {record.user.role.value} 无权执行此操作",
            )
        # authenticate_request 已校验写请求 CSRF; 此处保留统一防御检查, 防止未来调用方绕过.
        if request.method in _UNSAFE_METHODS and not self._csrf_valid(request, record):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="CSRF 校验失败, 请刷新会话后重试",
            )
        return record

    @staticmethod
    def _permissions(role: Role) -> frozenset[Permission]:
        """延迟读取映射, 避免依赖模块出现循环导入."""
        from sellerflow.auth.models import ROLE_PERMISSIONS

        return ROLE_PERMISSIONS[role]

    def _csrf_valid(self, request: Request, record: SessionRecord) -> bool:
        """写请求必须携带登录响应发放的 CSRF 令牌."""
        token = request.headers.get(CSRF_HEADER, "")
        return bool(token) and self._store.verify_csrf(record, token)


def authenticate_request(
    store: AuthStore,
    request: Request,
    session_token: str | None,
) -> SessionRecord:
    """解析 Cookie 会话; 无令牌、过期、撤销或账号停用统一返回 401."""
    record = store.resolve_session(session_token) if session_token else None
    if record is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="请先登录",
            headers={"WWW-Authenticate": "Cookie"},
        )
    # 路由权限依赖还会检查 CSRF; 会话读取和注销通过同一请求检查函数确保注销也受保护.
    if request.method in _UNSAFE_METHODS:
        token = request.headers.get(CSRF_HEADER, "")
        if not token or not store.verify_csrf(record, token):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="CSRF 校验失败, 请刷新会话后重试",
            )
    return record


def actor_for(user: User, submitted_actor: str) -> str:
    """认证模式忽略客户端姓名并使用可信身份; 兼容模式保留旧本地试用行为."""
    return submitted_actor if user.id == _LEGACY_LOCAL_USER.id else user.audit_actor


def is_legacy_local_mode(user: User) -> bool:
    """返回是否为显式关闭认证的本地兼容请求, 供强制人类身份校验区分测试模式."""
    return user.id == _LEGACY_LOCAL_USER.id
