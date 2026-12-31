"""让登录失败记录可按规范化用户名清除, 支撑目标账号改密后的锁定复位."""

from collections.abc import Sequence

from alembic import op

revision: str = "20261231_0010"
down_revision: str | None = "20261231_0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """增加可空用户名并清空无法归属的短期锁定; 历史审计和账号不受影响."""
    op.execute("ALTER TABLE auth_login_attempts ADD COLUMN username TEXT")
    # 旧摘要无法反推出账号, 保留后会出现重置密码仍被陈旧锁定挡住; 限流状态不属于审计证据.
    op.execute("DELETE FROM auth_login_attempts")
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_auth_login_attempts_username "
        "ON auth_login_attempts(username)"
    )


def downgrade() -> None:
    """开发期回滚移除辅助列; 新格式失败记录无法安全解释, 清空短期锁定而保留认证审计."""
    op.execute("DELETE FROM auth_login_attempts")
    op.execute("DROP INDEX IF EXISTS idx_auth_login_attempts_username")
    op.execute("ALTER TABLE auth_login_attempts DROP COLUMN username")
