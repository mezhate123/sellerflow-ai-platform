"""身份认证与会话业务异常."""


class UserAlreadyExistsError(Exception):
    """用户名或显示名已被其他账号使用时抛出."""


class InvalidCredentialsError(Exception):
    """用户名或密码错误的统一异常, 不区分具体失败原因."""
