"""使用标准库 scrypt 的密码哈希与强度检查, 不在数据库中保存明文密码."""

import base64
import hashlib
import hmac
import secrets

_N = 2**14
_R = 8
_P = 1
_KEY_LENGTH = 32


def validate_password_strength(password: str) -> None:
    """新账号密码至少 12 位且不能全为空白, 失败时抛出中文异常."""
    if len(password) < 12 or len(password) > 128:
        raise ValueError("密码长度必须为 12 到 128 个字符")
    if not password.strip():
        raise ValueError("密码不能全部为空白")


def hash_password(password: str) -> str:
    """使用随机盐生成自描述 scrypt 哈希, 每次相同密码得到不同结果."""
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=_N,
        r=_R,
        p=_P,
        dklen=_KEY_LENGTH,
    )
    return f"scrypt${_N}${_R}${_P}${_encode(salt)}${_encode(digest)}"


def verify_password(password: str, encoded: str) -> bool:
    """校验密码并限制哈希参数范围, 格式异常时返回 False 而不泄露内部错误."""
    try:
        scheme, n_text, r_text, p_text, salt_text, digest_text = encoded.split("$")
        n, r, p = int(n_text), int(r_text), int(p_text)
        if scheme != "scrypt" or not (2 <= n <= 2**16 and 1 <= r <= 32 and 1 <= p <= 8):
            return False
        salt = _decode(salt_text)
        expected = _decode(digest_text)
        actual = hashlib.scrypt(
            password.encode("utf-8"), salt=salt, n=n, r=r, p=p, dklen=len(expected)
        )
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False


def _encode(value: bytes) -> str:
    """用无填充 URL-safe Base64 保存二进制盐和摘要."""
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def _decode(value: str) -> bytes:
    """恢复无填充 Base64, 非法内容转换为 ValueError 供校验函数捕获."""
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
