"""命令行创建本地账号; 密码通过隐藏输入读取, 不接受命令行明文参数."""

import argparse
import getpass
from pathlib import Path

from sellerflow.auth.errors import UserAlreadyExistsError
from sellerflow.auth.models import Role
from sellerflow.auth.store import AuthStore
from sellerflow.listing.task_store import ReviewTaskStore


def main() -> None:
    """解析账号信息、二次确认密码并写入认证数据库."""
    parser = argparse.ArgumentParser(description="创建 SellerFlow AI 本地账号")
    parser.add_argument("create-user", nargs="?", const="create-user", default="create-user")
    parser.add_argument("--username", required=True)
    parser.add_argument("--display-name", required=True)
    parser.add_argument("--role", choices=[role.value for role in Role], required=True)
    parser.add_argument("--database", type=Path, default=None)
    args = parser.parse_args()
    password = getpass.getpass("密码(至少 12 位): ")
    confirmation = getpass.getpass("再次输入密码: ")
    if password != confirmation:
        raise SystemExit("两次输入的密码不一致")
    try:
        target = args.database or ReviewTaskStore.from_environment().database_target
        user = AuthStore(target).create_user(
            username=args.username,
            display_name=args.display_name,
            password=password,
            role=Role(args.role),
        )
    except (ValueError, UserAlreadyExistsError) as exc:
        raise SystemExit(str(exc)) from exc
    print(f"已创建用户 {user.username}, 角色 {user.role.value}, 显示名 {user.display_name}")


if __name__ == "__main__":
    main()
