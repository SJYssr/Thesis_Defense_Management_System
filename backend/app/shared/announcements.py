"""所有面向使用者的公告入口共用可见范围与排列顺序。"""
from datetime import datetime

from sqlalchemy import or_, select

from app.models.system import Announcement


def visible_announcements():
    return select(Announcement).where(
        Announcement.status == "PUBLISHED",
        or_(Announcement.expire_time.is_(None), Announcement.expire_time > datetime.now()),
    ).order_by(Announcement.publish_time.desc(), Announcement.id.desc())
