"""登录、会话和权限模型; 角色到权限的映射是后端唯一授权依据."""

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, field_validator

from sellerflow.auth.password import validate_password_strength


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
    AUTH_SELF = "auth:self"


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
    | {
        Permission.LISTING_CREATE,
        Permission.LISTING_EDIT,
        Permission.LISTING_REVIEW,
        Permission.AUTH_SELF,
    },
    Role.OPERATOR: _READ_PERMISSIONS - {Permission.AUDIT_READ}
    | {Permission.EXECUTION_WRITE, Permission.AUTH_SELF},
    Role.AUDITOR: _READ_PERMISSIONS | {Permission.AUTH_SELF},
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
    """服务端验证会话后返回的内部上下文; 公开编号不能暴露数据库令牌摘要."""

    user: User
    csrf_token: str
    expires_at: datetime
    session_id: str | None = None


class ActiveSession(BaseModel):
    """登录会话管理列表中的安全公开视图, 不返回令牌、摘要或 CSRF 值."""

    session_id: str
    created_at: datetime
    expires_at: datetime
    is_current: bool


class SessionMutationResponse(BaseModel):
    """撤销登录会话后的固定中文结果和受影响数量, 不包含任何会话材料."""

    message: str
    revoked_count: int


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


class PasswordChangeRequest(BaseModel):
    """登录用户修改自己的密码; 必须同时验证当前密码和至少 12 位的新密码."""

    model_config = ConfigDict(extra="forbid")

    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=1, max_length=128)

    @field_validator("new_password")
    @classmethod
    def validate_new_password(cls, value: str) -> str:
        """复用账号创建时的长度与非全空白规则, 不让改密入口接受弱密码."""
        validate_password_strength(value)
        return value


class PasswordResetRequest(BaseModel):
    """管理员为其他本地账号重置密码; 必须填写可审计原因且不能提交空密码."""

    model_config = ConfigDict(extra="forbid")

    new_password: str = Field(min_length=1, max_length=128)
    reason: str = Field(min_length=1, max_length=500)

    @field_validator("new_password")
    @classmethod
    def validate_new_password(cls, value: str) -> str:
        """管理员重置同样遵守 12 至 128 位且不能全为空白的密码规则."""
        validate_password_strength(value)
        return value

    @field_validator("reason")
    @classmethod
    def validate_reason(cls, value: str) -> str:
        """原因去除首尾空白后至少保留两个字符, 防止用空说明绕过审计目的."""
        normalized = value.strip()
        if len(normalized) < 2:
            raise ValueError("重置原因至少需要 2 个字符")
        return normalized


class PasswordMutationResponse(BaseModel):
    """改密或重置成功响应; 只返回中文结果说明, 绝不回显密码、哈希或令牌."""

    message: str
