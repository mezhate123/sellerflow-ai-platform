"""登录、当前会话与注销 HTTP 接口."""

from typing import Annotated

from fastapi import APIRouter, Cookie, HTTPException, Request, Response, status

from sellerflow.auth.access import SESSION_COOKIE, authenticate_request
from sellerflow.auth.errors import InvalidCredentialsError
from sellerflow.auth.models import LoginRequest, SessionResponse
from sellerflow.auth.store import AuthStore


def create_auth_router(
    store: AuthStore,
    *,
    session_ttl_seconds: int = 43_200,
    cookie_secure: bool = False,
) -> APIRouter:
    """创建认证路由; Cookie 设置 HttpOnly 与 SameSite=Lax, 生产部署应启用 Secure."""
    router = APIRouter(prefix="/api/v1/auth", tags=["auth"])

    @router.post("/login", response_model=SessionResponse, summary="登录本地账号")
    def login(request: LoginRequest, response: Response) -> SessionResponse:
        """验证密码并签发随机会话; 失败统一返回 401, 不泄露账号是否存在."""
        try:
            user = store.authenticate(request.username, request.password)
        except InvalidCredentialsError as exc:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=str(exc),
            ) from exc
        grant = store.create_session(user, ttl_seconds=session_ttl_seconds)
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
        authenticate_request(store, request, session_token)
        if session_token is not None:
            store.revoke_session(session_token)
        response.delete_cookie(SESSION_COOKIE, path="/", samesite="lax", secure=cookie_secure)
        response.status_code = status.HTTP_204_NO_CONTENT
        return response

    return router
