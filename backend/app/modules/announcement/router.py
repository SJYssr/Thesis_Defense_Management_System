"""Announcement 公告模块 + Notification 通知中心."""
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from app.core.exceptions import BusinessException, ResourceNotFoundException
from app.core.permissions import CurrentUser, get_current_user, require_admin
from app.core.response import ResponseUtil, page_dict
from app.db.session import get_db
from app.models.business import TaskBook
from app.models.system import Announcement, Notification
from app.models.user import SysUser
from app.shared import audit
from app.shared import state_machine as sm
from app.shared.announcements import visible_announcements
from app.shared.query import paginate
from app.shared.workflow_links import workflow_path

router = APIRouter(prefix="/announcements", tags=["Announcement"])
admin_router = APIRouter(prefix="/admin/announcements", tags=["Announcement-Admin"])
notification_router = APIRouter(prefix="/notifications", tags=["Notification"])

PRIORITY_CN = {"NORMAL": "普通", "IMPORTANT": "重要", "URGENT": "紧急"}


def _item(a: Announcement, publisher_name: str | None = None) -> dict:
    return {
        "id": a.id, "title": a.title, "content": a.content, "priority": a.priority,
        "priority_cn": PRIORITY_CN.get(a.priority, a.priority), "status": a.status,
        "publisher_name": publisher_name, "publish_time": a.publish_time.isoformat() if a.publish_time else None,
        "expire_time": a.expire_time.isoformat() if a.expire_time else None,
    }


def _publisher_names(db: Session, rows: list[Announcement]) -> dict[int, str]:
    """批量取发布人姓名, 避免逐行查库。

    此前列表页从不对 publisher_name 求值, 管理端"发布人"列恒为空。
    """
    ids = {a.publisher_id for a in rows if a.publisher_id}
    if not ids:
        return {}
    return dict(db.execute(select(SysUser.id, SysUser.real_name).where(SysUser.id.in_(ids))).all())


def _filters(keyword: str | None, priority: str | None):
    conditions = []
    if priority:
        conditions.append(Announcement.priority == priority)
    if keyword and keyword.strip():
        term = keyword.strip()
        conditions.append(or_(Announcement.title.icontains(term, autoescape=True),
                              Announcement.content.icontains(term, autoescape=True)))
    return conditions


@router.get("")
def list_announcements(page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100),
                       keyword: str | None = None, priority: str | None = None,
                       _: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    rows, total = paginate(db, visible_announcements(), page=page, size=page_size, filters=_filters(keyword, priority))
    names = _publisher_names(db, rows)
    return ResponseUtil.page([_item(a, names.get(a.publisher_id)) for a in rows], total, page, page_size)


@router.get("/{announcement_id}")
def get_announcement(announcement_id: int, _: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    a = db.scalar(visible_announcements().where(Announcement.id == announcement_id))
    if a is None:
        raise ResourceNotFoundException("公告不存在")
    publisher = db.get(SysUser, a.publisher_id)
    return ResponseUtil.success(_item(a, publisher.real_name if publisher else None))


# ---------- 管理员 ----------

class AnnouncementRequest(BaseModel):
    title: str = Field(min_length=2, max_length=255)
    content: str = Field(min_length=2)
    priority: str = Field(default="NORMAL", pattern="^(NORMAL|IMPORTANT|URGENT)$")
    expire_time: datetime | None = None
    # D55: 引入草稿态; 默认 PUBLISHED 保留"创建即发布"的既有调用行为
    status: Literal["DRAFT", "PUBLISHED"] = "PUBLISHED"


@admin_router.get("")
def admin_list(page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100), status: str | None = None,
               keyword: str | None = None, priority: str | None = None, include_counts: bool = False,
               _: CurrentUser = Depends(require_admin), db: Session = Depends(get_db)):
    filters = _filters(keyword, priority)
    conds = [*filters, Announcement.status == status] if status else filters
    rows, total = paginate(db, select(Announcement).order_by(Announcement.id.desc()),
                           page=page, size=page_size, filters=conds)
    names = _publisher_names(db, rows)
    data = page_dict([_item(a, names.get(a.publisher_id)) for a in rows], total, page, page_size)
    if include_counts:
        data["status_counts"] = dict(db.execute(
            select(Announcement.status, func.count()).where(*filters).group_by(Announcement.status)).all())
    return ResponseUtil.success(data)


@admin_router.post("")
def create_announcement(body: AnnouncementRequest, user: CurrentUser = Depends(require_admin), db: Session = Depends(get_db)):
    # D55: 先落草稿; 仅当请求为 PUBLISHED 才走状态机 DRAFT→PUBLISHED,
    # publish_time / publisher_id 由状态机 publish 的副作用写入, 不再手写。
    a = Announcement(title=body.title, content=body.content, priority=body.priority,
                     publisher_id=user.id, status="DRAFT", expire_time=body.expire_time)
    db.add(a)
    db.flush()
    if body.status == "PUBLISHED":
        sm.transition(db, sm.ANNOUNCEMENT, a, "publish", user)
    audit.record(db, user, "ANNOUNCEMENT", "CREATE_ANNOUNCEMENT", commit=False,
                 detail={"announcement_id": a.id, "title": a.title, "status": a.status})
    db.commit()
    return ResponseUtil.success({"id": a.id},
                                message="公告已发布" if a.status == "PUBLISHED" else "公告草稿已保存")


@admin_router.put("/{announcement_id}")
def update_announcement(announcement_id: int, body: AnnouncementRequest, user: CurrentUser = Depends(require_admin),
                        db: Session = Depends(get_db)):
    a = db.get(Announcement, announcement_id)
    if a is None:
        raise ResourceNotFoundException("公告不存在")
    if "status" in body.model_fields_set and body.status != a.status:
        # 只有显式传 status 才算状态意图(默认值不该把"改标题"变成"重新发布");
        # 状态列只能经状态机改; 转移表里只有 DRAFT→PUBLISHED, 退回草稿不在表内
        if body.status != "PUBLISHED":
            raise BusinessException("公告已发布, 不能退回草稿(下线请调用下线接口)", sm.INVALID_TRANSITION)
        sm.transition(db, sm.ANNOUNCEMENT, a, "publish", user)
    a.title, a.content, a.priority, a.expire_time = body.title, body.content, body.priority, body.expire_time
    # D55: 更新必须留痕(audit 统一补 method/path/ip, 与业务字段同事务提交)
    audit.record(db, user, "ANNOUNCEMENT", "UPDATE_ANNOUNCEMENT", commit=False,
                 detail={"announcement_id": a.id, "title": a.title, "status": a.status,
                         "fields": ["title", "content", "priority", "expire_time"]})
    db.commit()
    return ResponseUtil.success(message="公告已更新")


@admin_router.delete("/{announcement_id}")
def delete_announcement(announcement_id: int, user: CurrentUser = Depends(require_admin), db: Session = Depends(get_db)):
    a = db.get(Announcement, announcement_id)
    if a is None:
        raise ResourceNotFoundException("公告不存在")
    # D53: 路径与函数名保留(前端调 delete), 语义是下线 → 状态机 ANNOUNCEMENT.offline 并留痕
    sm.transition(db, sm.ANNOUNCEMENT, a, "offline", user)
    audit.record(db, user, "ANNOUNCEMENT", "OFFLINE_ANNOUNCEMENT", commit=False,
                 detail={"announcement_id": a.id, "title": a.title})
    db.commit()
    return ResponseUtil.success(message="公告已下线")


# ---------- 通知中心 ----------

@notification_router.get("")
def my_notifications(page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100),
                     unread_only: bool = False, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    conds = [Notification.user_id == user.id]
    if unread_only:
        conds.append(Notification.is_read == 0)
    rows, total = paginate(db, select(Notification).order_by(Notification.id.desc()),
                           page=page, size=page_size, filters=conds)
    unread = db.execute(select(func.count(Notification.id)).where(Notification.user_id == user.id, Notification.is_read == 0)).scalar()
    # 通知保留任务书业务 ID，教师编辑器按流程 ID 定位。旧通知也只允许跳到本人名下的流程。
    book_ids = [n.business_id for n in rows if n.business_type == "TASK_BOOK" and n.business_id]
    cycles = dict(db.execute(select(TaskBook.id, TaskBook.cycle_id).where(
        TaskBook.id.in_(book_ids), TaskBook.teacher_id == user.profile_id,
    )).all()) if user.role == "TEACHER" and user.profile_id and book_ids else {}

    def target(n: Notification):
        # 旧版自拟题目误用了选题申请的业务类型。只修复已知的系统标题，避免同号申请串单。
        if n.business_type == "TOPIC_SELECTION" and (
            (user.role == "TEACHER" and n.title.startswith("学生自拟题目待审批: "))
            or (user.role == "STUDENT" and n.title.startswith("自拟题目已退回: "))
        ):
            return workflow_path(user.role, "TOPIC_PROPOSAL", n.business_id)
        if n.business_type == "TASK_BOOK" and n.business_id in cycles:
            return workflow_path(user.role, "TASK_BOOK_CYCLE", cycles[n.business_id])
        return workflow_path(user.role, n.business_type, n.business_id)

    items = [{
        "id": n.id, "type": n.type, "title": n.title, "content": n.content,
        "business_type": n.business_type, "business_id": n.business_id,
        "path": target(n)
                or ("/student/progress" if user.role == "STUDENT" and n.type == "REMINDER" and not n.business_type else None),
        "is_read": n.is_read, "created_at": n.created_at.isoformat() if n.created_at else None,
    } for n in rows]
    return ResponseUtil.success({"items": items, "page": page, "page_size": page_size, "total": total, "unread": unread})


@notification_router.post("/{notification_id}/read")
def mark_read(notification_id: int, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    n = db.get(Notification, notification_id)
    if n is None or n.user_id != user.id:
        raise ResourceNotFoundException("通知不存在")
    if n.is_read == 0:
        n.is_read = 1
        n.read_at = datetime.now()
        db.commit()
    return ResponseUtil.success(message="已标记为已读")


@notification_router.post("/read-all")
def mark_all_read(user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    # D56: 改用 ORM 语句式 update(默认同步策略会把已加载实例一起改成已读),
    # 不再用旧式 query().update(synchronize_session=False) —— 后者会让同一请求内再查仍是未读。
    db.execute(update(Notification)
               .where(Notification.user_id == user.id, Notification.is_read == 0)
               .values(is_read=1, read_at=datetime.now()))
    db.commit()
    return ResponseUtil.success(message="全部已读")
