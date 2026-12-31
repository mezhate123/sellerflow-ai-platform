"""身份认证与会话业务异常."""


class UserAlreadyExistsError(Exception):
    """用户名或显示名已被其他账号使用时抛出."""


class InvalidCredentialsError(Exception):
    """用户名或密码错误的统一异常, 不区分具体失败原因."""


class UserNotFoundError(Exception):
    """账号编号不存在时抛出."""


class LastAdminProtectionError(Exception):
    """停用或降级最后一个启用管理员时抛出."""


class InvalidCurrentPasswordError(Exception):
    """自助改密时当前密码校验失败; 不能绕过当前密码直接替换."""


class PasswordUnchangedError(Exception):
    """新密码与当前密码相同时抛出, 避免制造无意义的密码轮换与审计."""


class SelfPasswordResetError(Exception):
    """管理员试图通过重置入口修改自己的密码时抛出, 必须走验证当前密码的自助入口."""
