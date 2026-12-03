"""首次部署时，在已迁移的 PostgreSQL 数据库中创建第一个管理员。"""
import sys
import warnings
from getpass import GetPassWarning, getpass

from pydantic import ValidationError
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.db.session import SessionLocal
from app.models.user import AdminProfile, SysUser
from app.modules.user.router import UserCreateRequest


def has_admin(db: Session) -> bool:
    # 禁用或软删除的管理员仍算已有账号；初始化命令不能用来重置或接管它。
    return db.scalar(select(SysUser.id).where(SysUser.role == "ADMIN").limit(1)) is not None


def create_first_admin(db: Session, account: UserCreateRequest) -> bool:
    # 两个部署终端即使选择不同账号，也只能创建一个管理员。锁在事务结束时释放。
    db.execute(text("LOCK TABLE sys_user IN SHARE ROW EXCLUSIVE MODE"))
    if has_admin(db):
        return False
    if db.scalar(select(SysUser.id).where(SysUser.matches_username(account.username))) is not None:
        raise ValueError("该登录名已被使用，请重新运行并选择其他登录名。")
    user = SysUser(username=account.username, password_hash=hash_password(account.password),
                   real_name=account.real_name, role="ADMIN")
    db.add(user)
    db.flush()
    db.add(AdminProfile(user_id=user.id))
    return True


def main() -> None:
    existing = "库中已有管理员记录，初始化已跳过。"
    with SessionLocal() as db:
        if has_admin(db):
            print(existing)
            return
    if not sys.stdin.isatty():
        raise SystemExit("请在交互式终端运行，以便隐藏输入管理员密码。")
    username = input("管理员登录名：").strip()
    real_name = input("管理员姓名：").strip()
    with warnings.catch_warnings():
        warnings.simplefilter("error", GetPassWarning)
        try:
            password = getpass("管理员密码：")
            if password != getpass("再次输入密码："):
                raise SystemExit("两次输入的密码不一致。")
        except GetPassWarning:
            raise SystemExit("当前终端无法隐藏密码，请使用交互式终端。") from None
    try:
        account = UserCreateRequest(username=username, real_name=real_name, password=password, role="ADMIN")
    except ValidationError as exc:
        # Pydantic 的默认异常会包含实际输入，此处仅展示字段和规则。
        issues = [f"{error['loc'][0]}: {error['msg']}" for error in exc.errors(include_input=False)]
        raise SystemExit("账号校验失败：" + "；".join(issues)) from None
    try:
        with SessionLocal.begin() as db:
            created = create_first_admin(db, account)
    except ValueError as exc:
        raise SystemExit(str(exc)) from None
    print("首位管理员已创建，可使用刚设置的账号和密码登录。" if created else existing)


if __name__ == "__main__":
    main()
