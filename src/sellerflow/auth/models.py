"""登录、会话和权限模型; 角色到权限的映射是后端唯一授权依据."""

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class Role(StrEnum):
    """当前单角色权限模型, 后续需要多角色时可扩展为用户角色关联表."""

    ADMIN = "admin"
    REVIEWER = "reviewer"
    OPERATOR = "operator"
    AUDITOR = "auditor"


class Permission(StrEnum):
    """业务动作对应的最小权限, 路由必须显式声明所需权限."""

    LISTING_READ = "listing:read"
    LISTING_CREATE = "listing:create"
    LISTING_EDIT = "listing:edit"
    LISTING_REVIEW = "listing:review"
    EXECUTION_READ = "execution:read"
    EXECUTION_WRITE = "execution:write"
    RULE_READ = "rule:read"
    RULE_WRITE = "rule:write"
    AUDIT_READ = "audit:read"
    USERS_MANAGE = "users:manage"


_READ_PERMISSIONS = frozenset(
    {
        Permission.LISTING_READ,
        Permission.EXECUTION_READ,
        Permission.RULE_READ,
        Permission.AUDIT_READ,
    }
)

ROLE_PERMISSIONS: dict[Role, frozenset[Permission]] = {
    Role.ADMIN: frozenset(Permission),
    Role.REVIEWER: _READ_PERMISSIONS
    | {Permission.LISTING_CREATE, Permission.LISTING_EDIT, Permission.LISTING_REVIEW},
    Role.OPERATOR: _READ_PERMISSIONS - {Permission.AUDIT_READ} | {Permission.EXECUTION_WRITE},
    Role.AUDITOR: _READ_PERMISSIONS,
}


class User(BaseModel):
    """可安全返回给前端和写入审计的用户身份, 不包含密码哈希."""

    id: str
    username: str
    display_name: str
    role: Role
    active: bool = True
    created_at: datetime

    @property
    def audit_actor(self) -> str:
        """生成稳定且可读的审计操作人, 用户名避免同名显示名造成身份混淆."""
        return f"{self.display_name} ({self.username})"


class LoginRequest(BaseModel):
    """本地账号登录请求; 错误响应不会区分用户名不存在和密码错误."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    username: str = Field(min_length=1, max_length=50)
    password: str = Field(min_length=1, max_length=128)


class SessionResponse(BaseModel):
    """登录或会话读取结果, CSRF 令牌由前端保存并随写请求头发送."""

    user: User
    csrf_token: str
    expires_at: datetime


class SessionRecord(BaseModel):
    """服务端验证会话后返回的内部上下文."""

    user: User
    csrf_token: str
    expires_at: datetime


class SessionGrant(BaseModel):
    """登录成功时仅在响应中出现一次的原始会话与 CSRF 令牌."""

    token: str
    csrf_token: str
    user: User
    expires_at: datetime


class UserCreateRequest(BaseModel):
    """管理员创建本地账号的请求, 密码只进入哈希函数且不会写日志或审计详情."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    username: str = Field(min_length=3, max_length=50)
    display_name: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=12, max_length=128)
    role: Role


class UserUpdateRequest(BaseModel):
    """管理员调整账号角色、显示名或启停状态; 未提供字段保持不变."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    display_name: str | None = Field(default=None, min_length=1, max_length=100)
    role: Role | None = None
    active: bool | None = None
