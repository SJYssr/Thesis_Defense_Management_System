"""User 模块: 管理员对教师/学生/管理员的管理及院系-专业-班级维护.

D21: 新建账号必须显式给出强密码(>=8 位且含字母+数字), 并打上 must_change_password 标记;
D22: create/update/password/status/delete 全部写入操作日志(成功 SUCCESS / 失败 FAIL);
D25: 删除死代码 _user_list_query, 列表 items 与 total 复用同一个条件构造器.
"""
import io
from datetime import datetime
from itertools import islice
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query, Request, UploadFile
from fastapi.responses import StreamingResponse
from openpyxl import Workbook, load_workbook
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.exceptions import BusinessException, ConflictException, ResourceNotFoundException
from app.core.permissions import CurrentUser, get_current_user, require_admin, require_teacher_or_admin
from app.core.response import ResponseUtil
from app.core.security import hash_password
from app.db.session import get_db
from app.models.user import AdminProfile, ClassInfo, College, Major, StudentProfile, SysUser, TeacherProfile
from app.shared import audit
from app.shared.storage import pathlib_suffix, read_upload
from app.shared.upload_policy import ensure_daily_quota, max_upload_size_mb, user_import_policy

router = APIRouter(prefix="/admin/users", tags=["User-Admin"])
org_router = APIRouter(prefix="/org", tags=["Org"])

PASSWORD_MIN_LENGTH = 8


def _validate_password_strength(value: str) -> str:
    """D21: 密码必须同时包含字母与数字, 避免弱口令批量下发."""
    if not any(ch.isalpha() for ch in value) or not any(ch.isdigit() for ch in value):
        raise ValueError("密码必须同时包含字母和数字")
    return value


# ---------- schema ----------

class UserCreateRequest(BaseModel):
    username: str = Field(min_length=2, max_length=64)
    # D21: 去掉默认值 "123456", 必填且强约束
    password: str = Field(min_length=PASSWORD_MIN_LENGTH, max_length=64)
    real_name: str = Field(min_length=1, max_length=64)
    role: str = Field(pattern="^(ADMIN|TEACHER|STUDENT)$")
    phone: str | None = None
    email: str | None = None
    # 教师/学生扩展
    teacher_no: str | None = None
    title: str | None = None
    department: str | None = None
    research_direction: str | None = None
    max_students: int = 8
    student_no: str | None = None
    college_id: int | None = None
    major_id: int | None = None
    class_id: int | None = None
    grade: str | None = None

    @field_validator("password")
    @classmethod
    def _check_password(cls, value: str) -> str:
        return _validate_password_strength(value)


class UserUpdateRequest(BaseModel):
    real_name: str | None = None
    phone: str | None = None
    email: str | None = None
    status: int | None = Field(default=None, ge=0, le=1)
    password: str | None = Field(default=None, min_length=PASSWORD_MIN_LENGTH, max_length=64)
    title: str | None = None
    department: str | None = None
    research_direction: str | None = None
    max_students: int | None = None
    college_id: int | None = None
    major_id: int | None = None
    class_id: int | None = None
    grade: str | None = None

    @field_validator("password")
    @classmethod
    def _check_password(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _validate_password_strength(value)


# ---------- 用户管理 ----------

def _user_conditions(role: str, keyword: str | None, status: int | None,
                     college_id: int | None = None, major_id: int | None = None,
                     class_id: int | None = None) -> list:
    """D25: 列表 items 与 total 的唯一条件来源, 避免两处条件漂移."""
    if role not in ("ADMIN", "TEACHER", "STUDENT"):
        raise BusinessException("角色类型错误")
    conds = [SysUser.role == role, SysUser.deleted_at.is_(None)]
    if keyword:
        fields = [SysUser.username.icontains(keyword), SysUser.real_name.icontains(keyword)]
        if role == "TEACHER":
            fields.append(SysUser.id.in_(select(TeacherProfile.user_id).where(TeacherProfile.teacher_no.icontains(keyword))))
        elif role == "STUDENT":
            fields.append(SysUser.id.in_(select(StudentProfile.user_id).where(StudentProfile.student_no.icontains(keyword))))
        conds.append(or_(*fields))
    if status is not None:
        conds.append(SysUser.status == status)
    if role == "STUDENT" and (college_id is not None or major_id is not None or class_id is not None):
        sp_stmt = select(StudentProfile.user_id)
        if college_id is not None:
            sp_stmt = sp_stmt.where(StudentProfile.college_id == college_id)
        if major_id is not None:
            sp_stmt = sp_stmt.where(StudentProfile.major_id == major_id)
        if class_id is not None:
            sp_stmt = sp_stmt.where(StudentProfile.class_id == class_id)
        conds.append(SysUser.id.in_(sp_stmt))
    return conds


@router.get("/import-template")
def download_import_template(
    role: str = Query("STUDENT", pattern="^(STUDENT|TEACHER)$"),
    _: CurrentUser = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """管理员按角色下载师生导入模板，默认学生。

    请替换或删除第二行示例，保留原列序，保存前选中「导入数据」工作表。
    学院与专业按名称匹配，可查「院系专业参考」。学生班级需在导入后另行设置。
    """
    wb = Workbook()
    ws = wb.active
    ws.title = "导入数据"
    if role == "STUDENT":
        ws.append(["登录名(必填)", "姓名(必填)", "初始密码(必填,>=8位含字母数字)", "学号(必填)", "学院名称", "专业名称", "年级", "手机号", "邮箱"])
        ws.append(["20269001", "示例学生", "Student2026!", "20269001", "计算机学院", "软件工程", "2026", "13800000001", "stu@example.edu.cn"])
    else:
        ws.append(["登录名(必填)", "姓名(必填)", "初始密码(必填,>=8位含字母数字)", "工号(必填)", "职称", "院系/部门", "研究方向", "最大指导人数", "手机号", "邮箱"])
        ws.append(["t202601", "示例教师", "Teacher2026!", "T202601", "副教授", "计算机学院", "分布式系统", 8, "13800000002", "tea@example.edu.cn"])

    ref = wb.create_sheet("院系专业参考")
    ref.append(["学院ID", "学院名称", "专业ID", "专业名称"])
    colleges = {c.id: c.name for c in db.execute(select(College).order_by(College.id)).scalars().all()}
    for m in db.execute(select(Major).order_by(Major.id)).scalars().all():
        ref.append([m.college_id, colleges.get(m.college_id, ""), m.id, m.name])

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    filename = f"{'学生' if role == 'STUDENT' else '教师'}批量导入模板.xlsx"
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"},
    )


@router.post("/batch-import")
def batch_import_users(
    file: UploadFile,
    request: Request,
    role: str = Query("STUDENT", pattern="^(STUDENT|TEACHER)$"),
    dry_run: bool = Query(True, description="true=仅预检不落库, false=正式导入有效行"),
    current: CurrentUser = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """管理员上传师生 .xlsx 文件，单次不超过 5 MiB、表头后最多 1,000 行。

    从活动工作表第二行按列位置读取。默认 `dry_run=true` 只预检。
    传 `false` 会重新校验并创建合格行对应的账号，跳过异常行。已有账号不会被更新。
    `preview` 最多返回 20 条，`errors` 最多返回 100 条。实际创建数见 `created_count`。
    """
    policy = user_import_policy(max_upload_size_mb(db))
    if pathlib_suffix(file.filename or "") not in policy["extensions"]:
        raise BusinessException("请使用下载的 Excel 模板文件")
    raw_bytes, _, _, size, _ = read_upload(file, policy["max_size_mb"])
    ensure_daily_quota(db, current.id, size)
    try:
        wb = load_workbook(io.BytesIO(raw_bytes), read_only=True, data_only=True)
        try:
            rows = list(islice(wb.active.iter_rows(min_row=2, values_only=True), policy["max_rows"] + 1))
        finally:
            wb.close()
    except Exception as exc:  # noqa: BLE001
        raise BusinessException("无法解析 Excel 文件，请核对模板和活动工作表") from exc
    if len(rows) > policy["max_rows"]:
        raise BusinessException(f"单次批量导入最多支持 {policy['max_rows']} 行")

    existing_usernames = set(db.scalars(select(SysUser.username)).all())
    existing_stu_nos = set(db.scalars(select(StudentProfile.student_no)).all())
    existing_tea_nos = set(db.scalars(select(TeacherProfile.teacher_no)).all())
    college_by_name = {c.name.strip(): c.id for c in db.execute(select(College)).scalars().all()}
    major_by_name = {m.name.strip(): (m.id, m.college_id) for m in db.execute(select(Major)).scalars().all()}

    seen_usernames: set[str] = set()
    seen_nos: set[str] = set()
    valid_records: list[dict] = []
    errors: list[dict] = []

    def _cell(row, idx: int) -> str:
        if idx >= len(row) or row[idx] is None:
            return ""
        return str(row[idx]).strip()

    for offset, row in enumerate(rows, start=2):
        if not row or not any(str(x or "").strip() for x in row):
            continue
        username = _cell(row, 0)
        real_name = _cell(row, 1)
        password = _cell(row, 2)
        code_no = _cell(row, 3)

        row_errs: list[str] = []
        if len(username) < 2 or len(username) > 64:
            row_errs.append("登录名长度须在 2~64 之间")
        elif username in existing_usernames or username in seen_usernames:
            row_errs.append(f"登录名「{username}」已存在或重复")
        if not real_name:
            row_errs.append("姓名不能为空")
        if len(password) < PASSWORD_MIN_LENGTH:
            row_errs.append(f"密码长度至少 {PASSWORD_MIN_LENGTH} 位")
        else:
            try:
                _validate_password_strength(password)
            except ValueError as exc:
                row_errs.append(str(exc))
        if not code_no:
            row_errs.append("学号/工号不能为空")
        elif role == "STUDENT" and (code_no in existing_stu_nos or code_no in seen_nos):
            row_errs.append(f"学号「{code_no}」已存在或重复")
        elif role == "TEACHER" and (code_no in existing_tea_nos or code_no in seen_nos):
            row_errs.append(f"工号「{code_no}」已存在或重复")

        item: dict = {
            "row": offset,
            "username": username,
            "real_name": real_name,
            "password": password,
            "code_no": code_no,
        }
        if role == "STUDENT":
            c_name = _cell(row, 4)
            m_name = _cell(row, 5)
            grade = _cell(row, 6) or None
            phone = _cell(row, 7) or None
            email = _cell(row, 8) or None
            college_id = college_by_name.get(c_name) if c_name else None
            major_id = None
            if m_name:
                m_hit = major_by_name.get(m_name)
                if m_hit:
                    major_id, inferred_college = m_hit
                    college_id = college_id or inferred_college
                else:
                    row_errs.append(f"未找到专业「{m_name}」")
            if c_name and college_id is None:
                row_errs.append(f"未找到学院「{c_name}」")
            item.update({"college_id": college_id, "major_id": major_id, "grade": grade, "phone": phone, "email": email})
        else:
            title = _cell(row, 4) or None
            department = _cell(row, 5) or None
            research = _cell(row, 6) or None
            max_stu_raw = _cell(row, 7) or "8"
            try:
                max_stu = int(float(max_stu_raw))
                if max_stu < 1 or max_stu > 100:
                    raise ValueError
            except ValueError:
                row_errs.append("最大指导人数须为 1~100 的整数")
                max_stu = 8
            phone = _cell(row, 8) or None
            email = _cell(row, 9) or None
            item.update({
                "title": title, "department": department, "research_direction": research,
                "max_students": max_stu, "phone": phone, "email": email,
            })

        if row_errs:
            errors.append({"row": offset, "username": username or "—", "real_name": real_name or "—", "reason": "；".join(row_errs)})
        else:
            seen_usernames.add(username)
            seen_nos.add(code_no)
            valid_records.append(item)

    created_count = 0
    if not dry_run and valid_records:
        try:
            for rec in valid_records:
                u = SysUser(
                    username=rec["username"],
                    password_hash=hash_password(rec["password"]),
                    real_name=rec["real_name"],
                    role=role,
                    phone=rec["phone"],
                    email=rec["email"],
                    status=1,
                    must_change_password=True,
                )
                db.add(u)
                db.flush()
                if role == "STUDENT":
                    db.add(StudentProfile(
                        user_id=u.id,
                        student_no=rec["code_no"],
                        college_id=rec["college_id"],
                        major_id=rec["major_id"],
                        grade=rec["grade"],
                    ))
                else:
                    db.add(TeacherProfile(
                        user_id=u.id,
                        teacher_no=rec["code_no"],
                        title=rec["title"],
                        department=rec["department"],
                        research_direction=rec["research_direction"],
                        max_students=rec["max_students"],
                    ))
                created_count += 1
            db.commit()
            audit.record(
                db, current, "USER", "BATCH_IMPORT_USERS", audit.RESULT_SUCCESS, request=request,
                detail={"role": role, "created": created_count, "errors": len(errors)},
            )
        except Exception as exc:
            db.rollback()
            audit.record(
                db, current, "USER", "BATCH_IMPORT_USERS", audit.RESULT_FAIL, request=request,
                detail={"role": role, "reason": str(exc)},
            )
            raise BusinessException(f"批量导入失败，已整体回滚: {exc}") from exc

    return ResponseUtil.success({
        "role": role,
        "dry_run": dry_run,
        "total_rows": len(valid_records) + len(errors),
        "valid_count": len(valid_records),
        "error_count": len(errors),
        "created_count": created_count,
        "errors": errors[:100],
        "preview": [
            {"row": r["row"], "username": r["username"], "real_name": r["real_name"], "code_no": r["code_no"]}
            for r in valid_records[:20]
        ],
    }, message=("预检完成" if dry_run else f"批量导入完成，成功创建 {created_count} 个账号"))


@router.get("/{role}")
def list_users(role: str, page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100),
               keyword: str | None = None, status: int | None = None,
               _: CurrentUser = Depends(require_admin), db: Session = Depends(get_db),
               college_id: int | None = None, major_id: int | None = None, class_id: int | None = None):
    conds = _user_conditions(role, keyword, status, college_id=college_id, major_id=major_id, class_id=class_id)
    total = db.execute(select(func.count(SysUser.id)).where(*conds)).scalar()
    users = db.execute(
        select(SysUser).where(*conds).order_by(SysUser.id.desc()).offset((page - 1) * page_size).limit(page_size)
    ).scalars().all()

    user_ids = [u.id for u in users]
    admins: dict[int, AdminProfile] = {}
    teachers: dict[int, TeacherProfile] = {}
    students: dict[int, StudentProfile] = {}
    college_names: dict[int, str] = {}
    major_names: dict[int, str] = {}
    class_names: dict[int, str] = {}
    if user_ids:
        if role == "ADMIN":
            admins = {ap.user_id: ap for ap in db.execute(
                select(AdminProfile).where(AdminProfile.user_id.in_(user_ids))
            ).scalars().all()}
        elif role == "TEACHER":
            teachers = {tp.user_id: tp for tp in db.execute(
                select(TeacherProfile).where(TeacherProfile.user_id.in_(user_ids))
            ).scalars().all()}
        elif role == "STUDENT":
            students = {sp.user_id: sp for sp in db.execute(
                select(StudentProfile).where(StudentProfile.user_id.in_(user_ids))
            ).scalars().all()}
            cids = {sp.college_id for sp in students.values() if sp.college_id}
            mids = {sp.major_id for sp in students.values() if sp.major_id}
            clids = {sp.class_id for sp in students.values() if sp.class_id}
            if cids:
                college_names = dict(db.execute(select(College.id, College.name).where(College.id.in_(cids))).all())
            if mids:
                major_names = dict(db.execute(select(Major.id, Major.name).where(Major.id.in_(mids))).all())
            if clids:
                class_names = dict(db.execute(select(ClassInfo.id, ClassInfo.name).where(ClassInfo.id.in_(clids))).all())

    items = []
    for u in users:
        item = {"id": u.id, "username": u.username, "real_name": u.real_name, "role": u.role,
                "phone": u.phone, "email": u.email, "status": u.status,
                "must_change_password": bool(u.must_change_password),
                "last_login_time": u.last_login_time.isoformat() if u.last_login_time else None,
                "created_at": u.created_at.isoformat() if u.created_at else None}
        if role == "ADMIN":
            ap = admins.get(u.id)
            if ap:
                item.update({"profile_id": ap.id, "department": ap.department})
        elif role == "TEACHER":
            tp = teachers.get(u.id)
            if tp:
                item.update({"profile_id": tp.id, "teacher_no": tp.teacher_no, "title": tp.title,
                             "department": tp.department, "research_direction": tp.research_direction,
                             "max_students": tp.max_students})
        elif role == "STUDENT":
            sp = students.get(u.id)
            if sp:
                item.update({"profile_id": sp.id, "student_no": sp.student_no, "grade": sp.grade,
                             "college_id": sp.college_id, "major_id": sp.major_id, "class_id": sp.class_id,
                             "college_name": college_names.get(sp.college_id) if sp.college_id else None,
                             "major_name": major_names.get(sp.major_id) if sp.major_id else None,
                             "class_name": class_names.get(sp.class_id) if sp.class_id else None})
        items.append(item)
    return ResponseUtil.page(items, total, page, page_size)


@router.get("/{role}/summary")
def user_summary(role: str, _: CurrentUser = Depends(require_admin), db: Session = Depends(get_db)):
    counts = dict(db.execute(
        select(SysUser.status, func.count(SysUser.id))
        .where(*_user_conditions(role, None, None))
        .group_by(SysUser.status)
    ).all())
    return ResponseUtil.success({"total": sum(counts.values()), "active": counts.get(1, 0), "disabled": counts.get(0, 0)})


@router.post("/{role}")
def create_user(role: str, body: UserCreateRequest, request: Request,
                current: CurrentUser = Depends(require_admin), db: Session = Depends(get_db)):
    if role != body.role:
        audit.record(db, current, "USER", "CREATE_USER", audit.RESULT_FAIL, request=request,
                     detail={"role": role, "username": body.username, "reason": "路径角色与请求体不一致"})
        raise BusinessException("路径角色与请求体不一致")
    exists = db.execute(select(SysUser.id).where(SysUser.matches_username(body.username))).scalar_one_or_none()
    if exists:
        audit.record(db, current, "USER", "CREATE_USER", audit.RESULT_FAIL, request=request,
                     detail={"role": role, "username": body.username, "reason": "用户名已存在"})
        raise BusinessException("用户名已存在")

    try:
        user = SysUser(username=body.username, password_hash=hash_password(body.password),
                       real_name=body.real_name, role=body.role, phone=body.phone, email=body.email,
                       must_change_password=True)
        db.add(user)
        db.flush()
        if body.role == "TEACHER":
            if not body.teacher_no:
                raise BusinessException("教师工号不能为空")
            dup_no = db.execute(select(TeacherProfile.id).where(
                func.lower(TeacherProfile.teacher_no) == body.teacher_no.lower()
            )).scalar_one_or_none()
            if dup_no:
                raise ConflictException("教师工号已存在")
            db.add(TeacherProfile(user_id=user.id, teacher_no=body.teacher_no, title=body.title,
                                  department=body.department, research_direction=body.research_direction,
                                  max_students=body.max_students))
        elif body.role == "STUDENT":
            if not body.student_no:
                raise BusinessException("学生学号不能为空")
            dup_no = db.execute(select(StudentProfile.id).where(
                func.lower(StudentProfile.student_no) == body.student_no.lower()
            )).scalar_one_or_none()
            if dup_no:
                raise ConflictException("学生学号已存在")
            db.add(StudentProfile(user_id=user.id, student_no=body.student_no, college_id=body.college_id,
                                  major_id=body.major_id, class_id=body.class_id, grade=body.grade))
        elif body.role == "ADMIN":
            db.add(AdminProfile(user_id=user.id, department=body.department))
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        audit.record(db, current, "USER", "CREATE_USER", audit.RESULT_FAIL, request=request,
                     detail={"role": role, "username": body.username, "reason": str(exc.orig)})
        raise ConflictException("用户名、学号/工号重复或院系/专业/班级信息无效") from exc
    except Exception as exc:
        db.rollback()
        audit.record(db, current, "USER", "CREATE_USER", audit.RESULT_FAIL, request=request,
                     detail={"role": role, "username": body.username, "reason": str(exc)})
        raise

    audit.record(db, current, "USER", "CREATE_USER", audit.RESULT_SUCCESS, request=request,
                 detail={"user_id": user.id, "username": body.username, "role": body.role})
    return ResponseUtil.success({"id": user.id, "must_change_password": True}, message="创建成功")


@router.put("/{role}/{user_id}")
def update_user(role: str, user_id: int, body: UserUpdateRequest, request: Request,
                current: CurrentUser = Depends(require_admin), db: Session = Depends(get_db)):
    if role == "ADMIN" and body.status == 0:
        _protect_last_admin(db, user_id, current, request, "UPDATE_USER")
    user = db.get(SysUser, user_id, with_for_update=True, populate_existing=True)
    if user is None or user.role != role or user.deleted_at is not None:
        audit.record(db, current, "USER", "UPDATE_USER", audit.RESULT_FAIL, request=request,
                     detail={"user_id": user_id, "role": role, "reason": "用户不存在"})
        raise ResourceNotFoundException("用户不存在")

    data = body.model_dump(exclude_unset=True)
    password = data.pop("password", None)
    status_changed = "status" in data and data["status"] != user.status
    try:
        for field in ("real_name", "phone", "email", "status"):
            if field in data:
                setattr(user, field, data[field])
        if password:
            user.password_hash = hash_password(password)
            # 管理员重置口令: 旧会话立即失效, 并要求用户下次登录后修改
            user.token_version = int(user.token_version or 0) + 1
            user.must_change_password = True
        if role == "ADMIN" and "department" in data:
            profile = db.execute(select(AdminProfile).where(AdminProfile.user_id == user_id)).scalar_one_or_none()
            if profile is not None:
                profile.department = data["department"]
            elif data["department"] is not None:
                db.add(AdminProfile(user_id=user_id, department=data["department"]))
        elif role == "TEACHER":
            tp = db.execute(select(TeacherProfile).where(TeacherProfile.user_id == user_id)).scalar_one_or_none()
            if tp:
                for field in ("title", "department", "research_direction", "max_students"):
                    if field in data:
                        setattr(tp, field, data[field])
        elif role == "STUDENT":
            sp = db.execute(select(StudentProfile).where(StudentProfile.user_id == user_id)).scalar_one_or_none()
            if sp:
                for field in ("college_id", "major_id", "class_id", "grade"):
                    if field in data:
                        setattr(sp, field, data[field])
        db.commit()
    except Exception as exc:
        db.rollback()
        audit.record(db, current, "USER", "UPDATE_USER", audit.RESULT_FAIL, request=request,
                     detail={"user_id": user_id, "role": role, "reason": str(exc)})
        raise

    audit.record(db, current, "USER", "UPDATE_USER", audit.RESULT_SUCCESS, request=request,
                 detail={"user_id": user_id, "role": role, "fields": sorted(data.keys())})
    if password:
        audit.record(db, current, "USER", "RESET_PASSWORD", audit.RESULT_SUCCESS, request=request,
                     detail={"user_id": user_id, "username": user.username})
    if status_changed:
        audit.record(db, current, "USER", "UPDATE_STATUS", audit.RESULT_SUCCESS, request=request,
                     detail={"user_id": user_id, "username": user.username, "status": user.status})
    return ResponseUtil.success(message="更新成功")


def _protect_last_admin(db: Session, user_id: int, actor: CurrentUser, request: Request, action: str) -> None:
    # Acquire the same ordered row locks before locking the target of either operation.
    # Under PostgreSQL READ COMMITTED a waiting request then sees the committed survivors.
    active = db.scalars(select(SysUser.id).where(
        SysUser.role == "ADMIN", SysUser.status == 1, SysUser.deleted_at.is_(None)
    ).order_by(SysUser.id).with_for_update()).all()
    if active == [user_id]:
        reason = "系统必须至少保留一位启用的管理员"
        audit.record(db, actor, "USER", action, audit.RESULT_FAIL, request=request,
                     detail={"user_id": user_id, "role": "ADMIN", "reason": reason})
        raise ConflictException(reason)


@router.delete("/{role}/{user_id}")
def delete_user(role: str, user_id: int, request: Request,
                current: CurrentUser = Depends(require_admin), db: Session = Depends(get_db)):
    if user_id == current.id:
        audit.record(db, current, "USER", "DELETE_USER", audit.RESULT_FAIL, request=request,
                     detail={"user_id": user_id, "reason": "不能删除自己"})
        raise BusinessException("不能删除自己")
    if role == "ADMIN":
        _protect_last_admin(db, user_id, current, request, "DELETE_USER")
    user = db.get(SysUser, user_id, with_for_update=True, populate_existing=True)
    if user is None or user.role != role or user.deleted_at is not None:
        audit.record(db, current, "USER", "DELETE_USER", audit.RESULT_FAIL, request=request,
                     detail={"user_id": user_id, "role": role, "reason": "用户不存在"})
        raise ResourceNotFoundException("用户不存在")
    try:
        now_ts = datetime.now()
        user.deleted_at = now_ts  # 软删除
        # 已注销账号的令牌立即失效
        user.token_version = int(user.token_version or 0) + 1
        if user.role == "STUDENT":
            sp = db.execute(select(StudentProfile).where(StudentProfile.user_id == user_id)).scalar_one_or_none()
            if sp is not None and sp.deleted_at is None:
                sp.deleted_at = now_ts
        db.commit()
    except Exception as exc:
        db.rollback()
        audit.record(db, current, "USER", "DELETE_USER", audit.RESULT_FAIL, request=request,
                     detail={"user_id": user_id, "reason": str(exc)})
        raise
    audit.record(db, current, "USER", "DELETE_USER", audit.RESULT_SUCCESS, request=request,
                 detail={"user_id": user_id, "username": user.username, "role": role})
    return ResponseUtil.success(message="删除成功")


# ---------- 院系/专业/班级 ----------

@org_router.get("/colleges")
def list_colleges(_: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    rows = db.execute(select(College).order_by(College.id)).scalars().all()
    return ResponseUtil.success([{"id": c.id, "name": c.name, "code": c.code} for c in rows])


@org_router.get("/majors")
def list_majors(college_id: int | None = None, _: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    conds = []
    if college_id:
        conds.append(Major.college_id == college_id)
    rows = db.execute(select(Major).where(*conds).order_by(Major.id)).scalars().all()
    return ResponseUtil.success([{"id": m.id, "name": m.name, "code": m.code, "college_id": m.college_id} for m in rows])


@org_router.get("/classes")
def list_classes(major_id: int | None = None, user: CurrentUser = Depends(require_teacher_or_admin),
                 db: Session = Depends(get_db)):
    from app.models.business import GraduationCycle

    conds = []
    if user.role == "TEACHER":
        taught_classes = select(StudentProfile.class_id).join(
            GraduationCycle, GraduationCycle.student_id == StudentProfile.id
        ).join(TeacherProfile, TeacherProfile.id == GraduationCycle.teacher_id).where(
            TeacherProfile.user_id == user.id, GraduationCycle.status == "ACTIVE")
        conds.append(ClassInfo.id.in_(taught_classes))
    if major_id:
        conds.append(ClassInfo.major_id == major_id)
    rows = db.execute(select(ClassInfo).where(*conds).order_by(ClassInfo.id)).scalars().all()
    return ResponseUtil.success([{"id": c.id, "name": c.name, "grade": c.grade, "major_id": c.major_id} for c in rows])


@org_router.get("/teachers")
def list_org_teachers(_: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """登录用户可读取的在职指导教师列表(用于学生自拟题目选择意向导师等场景)."""
    rows = db.execute(
        select(TeacherProfile, SysUser)
        .join(SysUser, SysUser.id == TeacherProfile.user_id)
        .where(SysUser.role == "TEACHER", SysUser.status == 1, SysUser.deleted_at.is_(None))
        .order_by(TeacherProfile.id)
    ).all()
    return ResponseUtil.success([
        {
            "id": tp.id,
            "real_name": u.real_name,
            "title": tp.title,
            "department": tp.department,
            "research_direction": tp.research_direction,
        }
        for tp, u in rows
    ])


# ---------- 管理员组织架构三级 CRUD (G1) ----------

admin_org_router = APIRouter(prefix="/admin/org", tags=["Org-Admin"])


class CollegePayload(BaseModel):
    name: str = Field(min_length=2, max_length=128)
    code: str | None = Field(default=None, max_length=32)


class MajorPayload(BaseModel):
    college_id: int
    name: str = Field(min_length=2, max_length=128)
    code: str | None = Field(default=None, max_length=32)


class ClassPayload(BaseModel):
    major_id: int
    name: str = Field(min_length=2, max_length=128)
    grade: str | None = Field(default=None, max_length=16)


@admin_org_router.get("/tree")
def org_tree(_: CurrentUser = Depends(require_admin), db: Session = Depends(get_db)):
    """返回学院 -> 专业 -> 班级三级树形结构与在读学生/题目计数."""
    from app.models.business import GraduationTopic

    colleges = db.execute(select(College).order_by(College.id)).scalars().all()
    majors = db.execute(select(Major).order_by(Major.id)).scalars().all()
    classes = db.execute(select(ClassInfo).order_by(ClassInfo.id)).scalars().all()

    stu_by_college = dict(db.execute(
        select(StudentProfile.college_id, func.count(StudentProfile.id))
        .where(StudentProfile.deleted_at.is_(None), StudentProfile.college_id.is_not(None))
        .group_by(StudentProfile.college_id)
    ).all())
    stu_by_major = dict(db.execute(
        select(StudentProfile.major_id, func.count(StudentProfile.id))
        .where(StudentProfile.deleted_at.is_(None), StudentProfile.major_id.is_not(None))
        .group_by(StudentProfile.major_id)
    ).all())
    stu_by_class = dict(db.execute(
        select(StudentProfile.class_id, func.count(StudentProfile.id))
        .where(StudentProfile.deleted_at.is_(None), StudentProfile.class_id.is_not(None))
        .group_by(StudentProfile.class_id)
    ).all())
    topics_by_major = dict(db.execute(
        select(GraduationTopic.major_id, func.count(GraduationTopic.id))
        .where(GraduationTopic.deleted_at.is_(None), GraduationTopic.major_id.is_not(None))
        .group_by(GraduationTopic.major_id)
    ).all())

    classes_by_major: dict[int, list[dict]] = {}
    for cl in classes:
        classes_by_major.setdefault(cl.major_id, []).append({
            "id": cl.id, "major_id": cl.major_id, "name": cl.name, "grade": cl.grade,
            "student_count": int(stu_by_class.get(cl.id, 0) or 0),
        })

    majors_by_college: dict[int, list[dict]] = {}
    for m in majors:
        majors_by_college.setdefault(m.college_id, []).append({
            "id": m.id, "college_id": m.college_id, "name": m.name, "code": m.code,
            "student_count": int(stu_by_major.get(m.id, 0) or 0),
            "topic_count": int(topics_by_major.get(m.id, 0) or 0),
            "classes": classes_by_major.get(m.id, []),
        })

    tree = [
        {
            "id": c.id, "name": c.name, "code": c.code,
            "student_count": int(stu_by_college.get(c.id, 0) or 0),
            "majors": majors_by_college.get(c.id, []),
        }
        for c in colleges
    ]
    return ResponseUtil.success(tree)


@admin_org_router.post("/colleges")
def create_college(body: CollegePayload, user: CurrentUser = Depends(require_admin), db: Session = Depends(get_db)):
    name = body.name.strip()
    if db.execute(select(College.id).where(College.name == name)).first():
        raise BusinessException("该学院名称已存在")
    c = College(name=name, code=(body.code or "").strip() or None)
    db.add(c)
    db.flush()
    audit.record(db, user, "ORG", "CREATE_COLLEGE", commit=False, detail={"id": c.id, "name": name})
    db.commit()
    return ResponseUtil.success({"id": c.id, "name": c.name, "code": c.code}, message="学院已创建")


@admin_org_router.put("/colleges/{college_id}")
def update_college(college_id: int, body: CollegePayload, user: CurrentUser = Depends(require_admin), db: Session = Depends(get_db)):
    c = db.get(College, college_id)
    if c is None:
        raise ResourceNotFoundException("学院不存在")
    name = body.name.strip()
    if db.execute(select(College.id).where(College.name == name, College.id != college_id)).first():
        raise BusinessException("该学院名称已被占用")
    c.name = name
    c.code = (body.code or "").strip() or None
    audit.record(db, user, "ORG", "UPDATE_COLLEGE", commit=False, detail={"id": c.id, "name": name})
    db.commit()
    return ResponseUtil.success({"id": c.id, "name": c.name, "code": c.code}, message="学院信息已更新")


@admin_org_router.delete("/colleges/{college_id}")
def delete_college(college_id: int, user: CurrentUser = Depends(require_admin), db: Session = Depends(get_db)):
    c = db.get(College, college_id)
    if c is None:
        raise ResourceNotFoundException("学院不存在")
    if db.scalar(select(func.count(Major.id)).where(Major.college_id == college_id)):
        raise BusinessException("该学院下仍有专业，请先删除或转移其下属专业")
    if db.scalar(select(func.count(StudentProfile.id)).where(StudentProfile.college_id == college_id, StudentProfile.deleted_at.is_(None))):
        raise BusinessException("该学院下仍有在读学生，不可删除")
    name = c.name
    db.delete(c)
    audit.record(db, user, "ORG", "DELETE_COLLEGE", commit=False, detail={"id": college_id, "name": name})
    db.commit()
    return ResponseUtil.success(message="学院已删除")


@admin_org_router.post("/majors")
def create_major(body: MajorPayload, user: CurrentUser = Depends(require_admin), db: Session = Depends(get_db)):
    if db.get(College, body.college_id) is None:
        raise ResourceNotFoundException("所属学院不存在")
    name = body.name.strip()
    if db.execute(select(Major.id).where(Major.college_id == body.college_id, Major.name == name)).first():
        raise BusinessException("该学院下已存在同名专业")
    m = Major(college_id=body.college_id, name=name, code=(body.code or "").strip() or None)
    db.add(m)
    db.flush()
    audit.record(db, user, "ORG", "CREATE_MAJOR", commit=False, detail={"id": m.id, "college_id": m.college_id, "name": name})
    db.commit()
    return ResponseUtil.success({"id": m.id, "college_id": m.college_id, "name": m.name, "code": m.code}, message="专业已创建")


@admin_org_router.put("/majors/{major_id}")
def update_major(major_id: int, body: MajorPayload, user: CurrentUser = Depends(require_admin), db: Session = Depends(get_db)):
    m = db.get(Major, major_id)
    if m is None:
        raise ResourceNotFoundException("专业不存在")
    if db.get(College, body.college_id) is None:
        raise ResourceNotFoundException("所属学院不存在")
    name = body.name.strip()
    if db.execute(select(Major.id).where(Major.college_id == body.college_id, Major.name == name, Major.id != major_id)).first():
        raise BusinessException("该学院下已存在同名专业")
    m.college_id = body.college_id
    m.name = name
    m.code = (body.code or "").strip() or None
    audit.record(db, user, "ORG", "UPDATE_MAJOR", commit=False, detail={"id": m.id, "name": name})
    db.commit()
    return ResponseUtil.success({"id": m.id, "college_id": m.college_id, "name": m.name, "code": m.code}, message="专业信息已更新")


@admin_org_router.delete("/majors/{major_id}")
def delete_major(major_id: int, user: CurrentUser = Depends(require_admin), db: Session = Depends(get_db)):
    from app.models.business import GraduationTopic

    m = db.get(Major, major_id)
    if m is None:
        raise ResourceNotFoundException("专业不存在")
    if db.scalar(select(func.count(ClassInfo.id)).where(ClassInfo.major_id == major_id)):
        raise BusinessException("该专业下仍有班级，请先删除其下属班级")
    if db.scalar(select(func.count(StudentProfile.id)).where(StudentProfile.major_id == major_id, StudentProfile.deleted_at.is_(None))):
        raise BusinessException("该专业下仍有在读学生，不可删除")
    if db.scalar(select(func.count(GraduationTopic.id)).where(GraduationTopic.major_id == major_id, GraduationTopic.deleted_at.is_(None))):
        raise BusinessException("该专业已关联毕设题目，不可删除")
    name = m.name
    db.delete(m)
    audit.record(db, user, "ORG", "DELETE_MAJOR", commit=False, detail={"id": major_id, "name": name})
    db.commit()
    return ResponseUtil.success(message="专业已删除")


@admin_org_router.post("/classes")
def create_class(body: ClassPayload, user: CurrentUser = Depends(require_admin), db: Session = Depends(get_db)):
    if db.get(Major, body.major_id) is None:
        raise ResourceNotFoundException("所属专业不存在")
    name = body.name.strip()
    if db.execute(select(ClassInfo.id).where(ClassInfo.major_id == body.major_id, ClassInfo.name == name)).first():
        raise BusinessException("该专业下已存在同名班级")
    cl = ClassInfo(major_id=body.major_id, name=name, grade=(body.grade or "").strip() or None)
    db.add(cl)
    db.flush()
    audit.record(db, user, "ORG", "CREATE_CLASS", commit=False, detail={"id": cl.id, "major_id": cl.major_id, "name": name})
    db.commit()
    return ResponseUtil.success({"id": cl.id, "major_id": cl.major_id, "name": cl.name, "grade": cl.grade}, message="班级已创建")


@admin_org_router.put("/classes/{class_id}")
def update_class(class_id: int, body: ClassPayload, user: CurrentUser = Depends(require_admin), db: Session = Depends(get_db)):
    cl = db.get(ClassInfo, class_id)
    if cl is None:
        raise ResourceNotFoundException("班级不存在")
    if db.get(Major, body.major_id) is None:
        raise ResourceNotFoundException("所属专业不存在")
    name = body.name.strip()
    if db.execute(select(ClassInfo.id).where(ClassInfo.major_id == body.major_id, ClassInfo.name == name, ClassInfo.id != class_id)).first():
        raise BusinessException("该专业下已存在同名班级")
    cl.major_id = body.major_id
    cl.name = name
    cl.grade = (body.grade or "").strip() or None
    audit.record(db, user, "ORG", "UPDATE_CLASS", commit=False, detail={"id": cl.id, "name": name})
    db.commit()
    return ResponseUtil.success({"id": cl.id, "major_id": cl.major_id, "name": cl.name, "grade": cl.grade}, message="班级信息已更新")


@admin_org_router.delete("/classes/{class_id}")
def delete_class(class_id: int, user: CurrentUser = Depends(require_admin), db: Session = Depends(get_db)):
    cl = db.get(ClassInfo, class_id)
    if cl is None:
        raise ResourceNotFoundException("班级不存在")
    if db.scalar(select(func.count(StudentProfile.id)).where(StudentProfile.class_id == class_id, StudentProfile.deleted_at.is_(None))):
        raise BusinessException("该班级下仍有在读学生，不可删除")
    name = cl.name
    db.delete(cl)
    audit.record(db, user, "ORG", "DELETE_CLASS", commit=False, detail={"id": class_id, "name": name})
    db.commit()
    return ResponseUtil.success(message="班级已删除")
