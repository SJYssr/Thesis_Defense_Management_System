"""开题报告模块: 由统一阶段状态机引擎驱动."""
from urllib.parse import quote

from fastapi import APIRouter, Depends, Response
from sqlalchemy.orm import Session

from app.core.permissions import get_current_user
from app.db.session import get_db
from app.models.business import OpeningReport, OpeningReportVersion
from app.models.enums import BusinessType, ProcessStage
from app.modules.stages.engine import StageConfig
from app.modules.stages.router_factory import make_admin_router, make_student_router, make_teacher_router
from app.shared import sysconfig
from app.shared.doc_export import build_opening_template_docx

OPENING_CONFIG = StageConfig(
    stage=ProcessStage.OPENING,
    business_type=BusinessType.OPENING_REPORT,
    model=OpeningReport,
    version_model=OpeningReportVersion,
    version_fk="opening_report_id",
    label="开题报告",
    fields=[
        "title", "topic_source", "topic_category",
        "research_significance", "research_background", "literature_review",
        "technical_route", "research_method", "research_content", "expected_results",
        "schedule_plan", "references",
    ],
    required_fields=["title", "research_background", "research_content", "research_method", "schedule_plan"],
)

student_router = make_student_router(OPENING_CONFIG, "opening-report")
teacher_router = make_teacher_router(OPENING_CONFIG, "opening-reports")
admin_router = make_admin_router(OPENING_CONFIG, "opening-reports")
template_router = APIRouter(tags=["开题报告"])


@template_router.get("/opening-report/template", response_class=Response,
                     dependencies=[Depends(get_current_user)], summary="下载空白开题报告模板")
def download_opening_template(db: Session = Depends(get_db)) -> Response:
    school = sysconfig.get_all(db, use_cache=False).get("school_name", "")
    return Response(
        content=build_opening_template_docx(school),
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote('开题报告模板.docx')}",
            "Cache-Control": "private, no-store",
        },
    )
