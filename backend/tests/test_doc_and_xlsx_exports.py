"""R2.1 测试: 全套规范 Word(.docx) 与教务台账 Excel(.xlsx) 导出、权限/盲审脱敏与审计留痕."""
import asyncio
import io
import unittest
from datetime import date, datetime, timedelta
from unittest.mock import patch

from docx import Document
from openpyxl import load_workbook
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session

from app.core.exceptions import PermissionDeniedException
from app.core.permissions import CurrentUser
from app.db.base import Base
from app.models import all as _all_models  # noqa: F401
from app.models.business import (
    GraduationCycle,
    GraduationMaterial,
    GraduationProcess,
    GraduationSchedule,
    GraduationTopic,
    GuidanceRecord,
    OpeningReport,
    TaskBook,
    TopicSelection,
)
from app.models.defense import (
    DefenseAssignment,
    DefenseExaminer,
    DefenseResult,
    DefenseSession,
    ExaminerScore,
)
from app.models.system import OperationLog
from app.models.user import College, Major, StudentProfile, SysUser, TeacherProfile
from app.modules.defense.router import export_result_docx, export_results_xlsx
from app.modules.guidance.router import student_export_guidance_docx, teacher_export_guidance_docx
from app.modules.opening.router import OPENING_CONFIG
from app.modules.progress.router import admin_export_progress_xlsx
from app.modules.stages.router_factory import _stage_docx_response


async def _read_stream(resp) -> bytes:
    chunks = []
    async for part in resp.body_iterator:
        chunks.append(part if isinstance(part, bytes) else part.encode("utf-8"))
    return b"".join(chunks)


def _docx_text(raw: bytes) -> str:
    doc = Document(io.BytesIO(raw))
    parts = [p.text for p in doc.paragraphs]
    for t in doc.tables:
        for row in t.rows:
            parts.extend(c.text for c in row.cells)
    return "\n".join(parts)


class DocAndXlsxExportTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        seq = [8000]

        @event.listens_for(self.db, "before_flush")
        def _assign_ids(session, *_):
            for obj in session.new:
                if getattr(obj, "id", None) is None and isinstance(obj, OperationLog):
                    obj.id = seq[0]
                    seq[0] += 1

        self.db.add(GraduationSchedule(id=1, academic_year="2026", is_active=1))
        self.db.add(College(id=1, name="计算机学院"))
        self.db.add(Major(id=1, college_id=1, name="软件工程"))
        self.db.add_all([
            SysUser(id=1, username="admin", real_name="教务管理员", password_hash="x", role="ADMIN", status=1),
            SysUser(id=2, username="t1", real_name="陈导师", password_hash="x", role="TEACHER", status=1),
            SysUser(id=3, username="t2", real_name="盲审评委王", password_hash="x", role="TEACHER", status=1),
            SysUser(id=4, username="s1", real_name="赵同学", password_hash="x", role="STUDENT", status=1),
        ])
        self.db.add_all([
            TeacherProfile(id=10, user_id=2, teacher_no="T01"),
            TeacherProfile(id=11, user_id=3, teacher_no="T02"),
        ])
        self.db.add(StudentProfile(id=20, user_id=4, student_no="2026099", college_id=1, major_id=1))
        self.db.add(GraduationTopic(id=30, teacher_id=10, title="基于 RAG 的毕业设计辅助平台", max_students=1, status="CLOSED"))
        self.db.add(GraduationCycle(id=40, student_id=20, academic_year="2026", topic_id=30, teacher_id=10, status="ACTIVE"))
        self.db.add(TopicSelection(id=50, student_id=20, cycle_id=40, topic_id=30, teacher_id=10, status="APPROVED", active_flag=1))
        self.db.add(GraduationProcess(
            id=55, student_id=20, cycle_id=40, topic_id=30, teacher_id=10,
            current_stage="FINAL", progress_percent=80, risk_level="NORMAL", updated_at=datetime.now(),
        ))
        self.db.add(TaskBook(id=56, cycle_id=40, student_id=20, teacher_id=10, topic_id=30, status="ACKNOWLEDGED"))
        self.db.add(OpeningReport(
            id=60, cycle_id=40, student_id=20, teacher_id=10, topic_id=30, status="APPROVED",
            title="RAG 辅助平台开题报告", research_background="随着高校毕设规模扩大...",
            research_content="设计与实现混合检索模块", research_method="对比实验法",
            schedule_plan="3月完成架构，4月完成编码",
        ))
        self.db.add(GuidanceRecord(
            id=65, cycle_id=40, student_id=20, teacher_id=10,
            week_no=2, guidance_date=date(2026, 3, 10), mode="ONLINE",
            student_summary="完成向量检索原型", teacher_feedback="思路清晰，建议补充召回率实验",
            status="CONFIRMED", confirmed_at=datetime.now(),
        ))
        self.db.add(GraduationMaterial(
            id=68, cycle_id=40, student_id=20, topic_id=30, teacher_id=10,
            status="APPROVED", plagiarism_rate=11.2, plagiarism_source="知网",
        ))
        now = datetime.now()
        self.db.add(DefenseSession(
            id=70, academic_year="2026", stage="FINAL", title="盲审终期一组",
            starts_at=now, ends_at=now + timedelta(hours=2),
            location="教三-201", status="FINISHED", is_blind=True,
        ))
        self.db.add(DefenseExaminer(id=71, session_id=70, teacher_id=11, examiner_role="CHAIR"))
        self.db.add(DefenseAssignment(id=72, session_id=70, cycle_id=40, seat_status="ATTENDED", anonymous_code="B2026-S70-001"))
        self.db.add(ExaminerScore(
            id=73, assignment_id=72, examiner_id=11, status="SUBMITTED", version=1,
            scores_json='{"报告质量": 90, "系统实现": 88}', comment="系统演示流畅", submitted_at=now,
        ))
        self.db.add(DefenseResult(
            id=74, assignment_id=72, cycle_id=40, stage="FINAL",
            score=89, decision="PASS", status="PUBLISHED", published_at=now,
        ))
        self.db.commit()

        self.admin = CurrentUser(id=1, username="admin", real_name="教务管理员", role="ADMIN", profile_id=None)
        self.teacher = CurrentUser(id=2, username="t1", real_name="陈导师", role="TEACHER", profile_id=10)
        self.blind_examiner = CurrentUser(id=3, username="t2", real_name="盲审评委王", role="TEACHER", profile_id=11)
        self.student = CurrentUser(id=4, username="s1", real_name="赵同学", role="STUDENT", profile_id=20)

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def test_word_exports_and_blind_masking(self):
        # 1. 开题报告 / 过程指导 / 答辩评审表 Word 统一读取系统设置中的学校名称作为抬头
        with patch("app.shared.sysconfig.get_all", return_value={"school_name": "测试理工学院"}):
            opening = self.db.get(OpeningReport, 60)
            raw_stage = asyncio.run(_read_stream(_stage_docx_response(self.db, OPENING_CONFIG, opening)))
            text_stage = _docx_text(raw_stage)
            self.assertIn("测试理工学院毕业论文（设计）开题报告", text_stage)
            self.assertIn("RAG 辅助平台开题报告", text_stage)
            self.assertIn("赵同学", text_stage)

            # 2. 过程指导记录表 Word + 跨导师越权拒绝
            raw_guidance = asyncio.run(_read_stream(student_export_guidance_docx(user=self.student, db=self.db)))
            text_guidance = _docx_text(raw_guidance)
            self.assertIn("测试理工学院本科毕业设计（论文）过程指导记录表", text_guidance)
            self.assertIn("完成向量检索原型", text_guidance)
            self.assertIn("建议补充召回率实验", text_guidance)
            with self.assertRaises(PermissionDeniedException):
                teacher_export_guidance_docx(40, user=self.blind_examiner, db=self.db)

            # 3. 正式答辩评审表 Word: 盲审评委导出必须隐藏真实姓名/学号, 管理员导出可见真实信息
            raw_blind = asyncio.run(_read_stream(export_result_docx(74, user=self.blind_examiner, db=self.db)))
            text_blind = _docx_text(raw_blind)
            self.assertIn("测试理工学院本科毕业设计（论文）终期答辩评审表", text_blind)
            self.assertIn("B2026-S70-001", text_blind)
            self.assertNotIn("赵同学", text_blind)
            self.assertNotIn("2026099", text_blind)

            raw_admin = asyncio.run(_read_stream(export_result_docx(74, user=self.admin, db=self.db)))
            text_admin = _docx_text(raw_admin)
            self.assertIn("测试理工学院本科毕业设计（论文）终期答辩评审表", text_admin)
            self.assertIn("赵同学", text_admin)
            self.assertIn("89", text_admin)

    def test_progress_export_applies_roster_filters_before_writing_rows(self):
        def exported_numbers(**filters):
            stream = admin_export_progress_xlsx(academic_year="2026", user=self.admin, db=self.db, **filters)
            wb = load_workbook(io.BytesIO(asyncio.run(_read_stream(stream))))
            return [row[1] for row in wb.active.iter_rows(min_row=2, values_only=True)]

        scope = dict(college_id=1, major_id=1, teacher_id=10, keyword="2026099", risk_level="NORMAL")
        self.assertEqual(exported_numbers(**scope), ["2026099"])
        for param, other in dict(college_id=2, major_id=2, teacher_id=11, keyword="其他学生",
                                 risk_level="COMPLETED", stage="OPENING").items():
            with self.subTest(param=param):
                self.assertEqual(exported_numbers(**{**scope, param: other}), [])

        # 兼容旧数据的阶段标签，已完成和正常推进必须互斥。
        self.db.get(GraduationProcess, 55).completed_at = datetime.now()
        self.db.flush()
        self.assertEqual(exported_numbers(risk_level="COMPLETED"), ["2026099"])
        self.assertEqual(exported_numbers(risk_level="NORMAL"), [])

    def test_excel_exports_and_audit_logs(self):
        # 1. 进度台账 Excel
        raw_prog = asyncio.run(_read_stream(admin_export_progress_xlsx(academic_year="2026", user=self.admin, db=self.db)))
        wb_prog = load_workbook(io.BytesIO(raw_prog))
        ws_prog = wb_prog.active
        self.assertEqual(ws_prog.max_row, 2)
        self.assertEqual(ws_prog.cell(2, 2).value, "2026099")
        self.assertEqual(ws_prog.cell(2, 11).value, "已签收")
        self.assertEqual(ws_prog.cell(2, 12).value, 1)
        self.assertEqual(ws_prog.cell(2, 13).value, "11.2")

        # 2. 答辩成绩总表 Excel
        raw_res = asyncio.run(_read_stream(export_results_xlsx(academic_year="2026", user=self.admin, db=self.db)))
        wb_res = load_workbook(io.BytesIO(raw_res))
        ws_res = wb_res.active
        self.assertEqual(ws_res.max_row, 2)
        self.assertEqual(ws_res.cell(2, 9).value, 89)
        self.assertEqual(ws_res.cell(2, 10).value, "良好")
        self.assertEqual(ws_res.cell(2, 11).value, "通过")

        # 3. 审计日志留痕
        actions = set(self.db.execute(select(OperationLog.action)).scalars().all())
        self.assertIn("EXPORT_PROGRESS_XLSX", actions)
        self.assertIn("EXPORT_RESULTS_XLSX", actions)


if __name__ == "__main__":
    unittest.main()
