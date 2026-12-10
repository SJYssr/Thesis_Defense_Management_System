"""A0 单元测试: 专业术语及英文大小写规范校验 + 校标开题报告(8章)与任务书(9阶段进度表)导出."""
from __future__ import annotations

import io
import unittest

from docx import Document
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.base import Base
from app.models import all as _models  # noqa: F401
from app.models.business import GraduationCycle, GraduationSchedule, GraduationTopic, TaskBook
from app.models.system import SystemConfig
from app.models.user import ClassInfo, College, Major, StudentProfile, SysUser, TeacherProfile
from app.modules.taskbook.router import build_task_book_docx
from app.shared.doc_export import build_stage_report_docx
from app.shared.terminology import DEFAULT_TASK_BOOK_SCHEDULE_ITEMS, lint_terminology


class TemplatesAndTerminologyTests(unittest.TestCase):
    def test_terminology_linter_catches_casing_and_concepts(self) -> None:
        res = lint_terminology(
            {
                "main_tasks": "本系统基于 springboot 和 vue.js，结合 python 与 mysql 数据库，采用 b/s 架构和 JSP开发语言，前端用 H5标签 与 nodejs。",
                "url_safe": "访问 https://example.com/mysql/python/app.vue 或 app.py 不应误报。",
            },
            {"main_tasks": "主要任务与内容"},
        )
        self.assertFalse(res["passed"])
        self.assertGreaterEqual(res["issue_count"], 7)
        fixed = res["fixed_fields"]["main_tasks"]
        self.assertIn("Spring Boot", fixed)
        self.assertIn("Vue.js", fixed)
        self.assertIn("Python", fixed)
        self.assertIn("MySQL", fixed)
        self.assertIn("B/S", fixed)
        self.assertIn("JSP 技术", fixed)
        self.assertIn("Node.js", fixed)
        # URL 和文件扩展名不应被误改
        self.assertEqual(res["fixed_fields"]["url_safe"], "访问 https://example.com/mysql/python/app.vue 或 app.py 不应误报。")
        # H5标签 概念提示应检出
        self.assertTrue(any(i["kind"] == "concept" and "H5" in i["original"] for i in res["issues"]))

    def test_official_opening_and_taskbook_docx_export(self) -> None:
        # 1. 官方 8 章开题报告 Word 导出
        opening_bytes = build_stage_report_docx(
            "OPENING",
            "开题报告",
            {
                "school_name": "郑州西亚斯学院",
                "academic_year": "2025-2026",
                "student_name": "程同学",
                "student_no": "2022140038053",
                "major_name": "数据科学与大数据技术",
                "class_name": "2022 数据科学与大数据技术 CY3 班",
                "teacher_name": "胡老师",
                "teacher_title": "硕士研究生",
                "topic_title": "基于 Spark 后端与微信小程序前端的餐厅个性化推荐系统设计与实现",
            },
            {
                "title": "基于 Spark 后端与微信小程序前端的餐厅个性化推荐系统设计与实现",
                "topic_source": "自选课题",
                "topic_category": "工程实践",
                "research_significance": "理论意义与实践价值说明",
                "research_background": "设计目的说明",
                "literature_review": "国外研究现状与国内研究现状综述",
                "technical_route": "需求分析与系统设计思路",
                "research_method": "案例分析法与实验法",
                "research_content": "系统需求分析与架构设计",
                "expected_results": "完成可运行的原型系统与论文撰写",
                "schedule_plan": "2025年10月至2026年5月时间安排",
                "references": "[1] 示例文献[J]. 现代食品, 2024(20).",
            },
            "已通过",
        )
        doc = Document(io.BytesIO(opening_bytes))
        all_text = "\n".join([p.text for p in doc.paragraphs] + [c.text for t in doc.tables for r in t.rows for c in r.cells])
        self.assertIn("郑州西亚斯学院毕业论文（设计）开题报告", all_text)
        self.assertIn("☑ 自选课题", all_text)
        self.assertIn("☑ 工程实践", all_text)
        self.assertIn("三、文献综述（或设计资料的准备情况）", all_text)
        self.assertIn("【预期成果】", all_text)
        self.assertIn("指导教师签名：", all_text)

        # 2. 官方 9 阶段任务书 Word 导出
        engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(engine)
        SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
        seq = [100]

        @event.listens_for(Session, "before_flush")
        def _ids(session, *_):
            if session.get_bind() is not engine:
                return
            for obj in session.new:
                if hasattr(obj, "id") and getattr(obj, "id", None) is None:
                    obj.id = seq[0]
                    seq[0] += 1

        db = SessionLocal()
        try:
            db.add(GraduationSchedule(id=1, academic_year="2025-2026", is_active=1))
            db.add(SystemConfig(key="school_name", value="郑州西亚斯学院"))
            col = College(name="计算机学院", code="CS")
            db.add(col)
            db.flush()
            maj = Major(college_id=col.id, name="数据科学与大数据技术", code="DS")
            db.add(maj)
            db.flush()
            cls = ClassInfo(major_id=maj.id, name="2022数据科学CY3班", grade="2022")
            db.add(cls)
            db.flush()
            u_t = SysUser(username="t1", password_hash="x", real_name="张导师", role="TEACHER", status=1)
            u_s = SysUser(username="s1", password_hash="x", real_name="胡同学", role="STUDENT", status=1)
            db.add_all([u_t, u_s])
            db.flush()
            tp = TeacherProfile(user_id=u_t.id, teacher_no="T01", title="副教授")
            sp = StudentProfile(user_id=u_s.id, student_no="2022140038054", college_id=col.id, major_id=maj.id, class_id=cls.id)
            db.add_all([tp, sp])
            db.flush()
            topic = GraduationTopic(title="融合深度学习的协同过滤电影推荐系统设计与实现", teacher_id=tp.id, status="PUBLISHED")
            db.add(topic)
            db.flush()
            cycle = GraduationCycle(student_id=sp.id, academic_year="2025-2026", teacher_id=tp.id, topic_id=topic.id, status="ACTIVE")
            db.add(cycle)
            db.flush()
            import json
            tb = TaskBook(
                cycle_id=cycle.id, student_id=sp.id, teacher_id=tp.id, topic_id=topic.id,
                main_tasks="一、研究目的\n构建智能电影推荐平台。",
                basic_requirements="采用 Python、Vue 与 MySQL 完成系统研发。",
                schedule_items_json=json.dumps(DEFAULT_TASK_BOOK_SCHEDULE_ITEMS, ensure_ascii=False),
                status="ISSUED",
            )
            db.add(tb)
            db.commit()

            tb_bytes = build_task_book_docx(db, cycle, tb)
            tb_doc = Document(io.BytesIO(tb_bytes))
            tb_text = "\n".join([p.text for p in tb_doc.paragraphs] + [c.text for t in tb_doc.tables for r in t.rows for c in r.cells])
            self.assertIn("郑州西亚斯学院毕业论文（设计）任务书", tb_text)
            self.assertIn("研究（设计）目的与任务：", tb_text)
            self.assertIn("基本要求：", tb_text)
            self.assertIn("起止日期", tb_text)
            self.assertIn("第 19-20 周", tb_text)
        finally:
            db.close()
            engine.dispose()


if __name__ == "__main__":
    unittest.main()
