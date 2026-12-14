"""展馆、公开全文和 AI 导览共用的可见内容。按最新终期结论核对奖项，授权只取作者当前授予的范围。"""
from sqlalchemy import and_, case, func, select
from sqlalchemy.orm import Bundle, aliased

from app.models.business import GraduationCycle, GraduationTopic
from app.models.defense import ArchiveConsent, ArchiveFile, ArchivePackage, DefenseResult, ExcellenceNomination
from app.models.enums import ArchiveStatus, ResultStatus
from app.models.system import SysFile
from app.models.user import College, Major, StudentProfile, SysUser, TeacherProfile
from app.shared.cycle import latest_final_result_ids

AWARD_LEVEL_CN = {"COLLEGE": "院级优秀", "UNIVERSITY": "校级优秀"}


def verified_awards():
    """重新核分期间暂停展出及导出。不能先筛已发布再取最新，否则旧成绩会复活。"""
    award, result = ExcellenceNomination, DefenseResult
    return (select(award).select_from(award)
            .join(GraduationCycle, GraduationCycle.id == award.cycle_id)
            .join(result, result.cycle_id == award.cycle_id)
            .where(award.status == "APPROVED", award.student_id == GraduationCycle.student_id,
                   award.teacher_id == GraduationCycle.teacher_id, result.id.in_(latest_final_result_ids()),
                   result.status == ResultStatus.PUBLISHED.value, result.decision == "PASS",
                   result.score.is_not(None), result.score == award.final_score))


def showcase():
    """未公开时仅展示题名、学年和奖项。元数据授权不公开身份，全文授权也不公开学号、成绩与内部评语。"""
    award, pkg, consent, af = ExcellenceNomination, ArchivePackage, ArchiveConsent, ArchiveFile
    author, teacher = aliased(SysUser), aliased(SysUser)
    current = (select(func.max(consent.id)).where(consent.package_id == pkg.id, consent.revoked_at.is_(None))
               .correlate(pkg).scalar_subquery())
    thesis = (select(af.id).where(af.package_id == pkg.id, af.file_role == "THESIS")
              .order_by(af.version.desc(), af.id.desc()).limit(1).correlate(pkg).scalar_subquery())
    full = consent.visibility == "FULL_TEXT"
    meta = consent.visibility.in_(["METADATA", "FULL_TEXT"])
    return (verified_awards()
            .join(GraduationTopic, GraduationTopic.id == GraduationCycle.topic_id)
            .join(StudentProfile, StudentProfile.id == award.student_id)
            .join(author, author.id == StudentProfile.user_id)
            .outerjoin(TeacherProfile, TeacherProfile.id == award.teacher_id)
            .outerjoin(teacher, teacher.id == TeacherProfile.user_id)
            .outerjoin(College, College.id == StudentProfile.college_id)
            .outerjoin(Major, Major.id == StudentProfile.major_id)
            .outerjoin(pkg, and_(pkg.cycle_id == award.cycle_id, pkg.student_id == award.student_id,
                                 pkg.result_id == DefenseResult.id, pkg.status == ArchiveStatus.ARCHIVED.value))
            .outerjoin(consent, and_(consent.id == current, consent.student_user_id == author.id))
            .outerjoin(af, and_(af.id == thesis, full))
            .outerjoin(SysFile, and_(SysFile.id == af.file_id, SysFile.deleted_at.is_(None),
                                     SysFile.uploader_id == author.id))
            .with_only_columns(
                award.id, award.academic_year, award.award_level, GraduationTopic.title.label("topic_title"),
                case((meta, func.coalesce(pkg.title, GraduationTopic.title)),
                     else_=GraduationTopic.title).label("archive_title"),
                case((meta, pkg.abstract)).label("abstract"), case((meta, pkg.keywords)).label("keywords"),
                case((full, author.real_name)).label("student_name"), case((full, teacher.real_name)).label("teacher_name"),
                case((full, College.name)).label("college_name"), case((full, Major.name)).label("major_name"),
                consent.visibility.label("consent_visibility"), SysFile.original_name.label("public_file_name"),
                pkg.id.label("package_id"), SysFile.id.label("file_id"), af.sha256.label("expected_hash"),
            ).subquery())


def public_item(row) -> dict:
    fields = ("id", "academic_year", "award_level", "topic_title", "archive_title", "abstract", "keywords",
              "student_name", "teacher_name", "college_name", "major_name", "consent_visibility", "public_file_name")
    return {
        **{key: getattr(row, key) for key in fields},
        "award_level_cn": AWARD_LEVEL_CN.get(row.award_level, row.award_level),
        "full_text_allowed": row.file_id is not None,
    }


def showcase_rows():
    public = showcase()
    return select(Bundle("work", *public.c)), public.c
