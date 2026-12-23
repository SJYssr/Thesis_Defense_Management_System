"""P2.1 测试: Excel 批量导入用户(模板下载/预检/落库) + 归档包一键打包 ZIP(含过程材料与 SHA-256 清单)."""
import hashlib
import io
import json
import tempfile
import unittest
import zipfile
from datetime import date, datetime
from pathlib import Path
from unittest import mock

from openpyxl import Workbook, load_workbook
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session
from starlette.datastructures import UploadFile

from app.core.exceptions import BusinessException, FileException
from app.core.permissions import CurrentUser
from app.db.base import Base
from app.models import all as _all_models  # noqa: F401
from app.models.business import (
    GraduationCycle,
    GraduationTopic,
    GuidanceRecord,
    OpeningReport,
    TaskBook,
)
from app.models.defense import ArchiveDownloadLog, ArchiveFile, ArchivePackage
from app.models.system import OperationLog, SysFile
from app.models.user import College, Major, StudentProfile, SysUser, TeacherProfile
from app.modules.archive.router import export_archive_package_zip
from app.modules.file.router import get_upload_policy
from app.modules.user.router import batch_import_users, download_import_template

ADMIN = CurrentUser(id=99, username="admin", real_name="教务管理员", role="ADMIN", profile_id=None)


async def _read_stream(resp) -> bytes:
    chunks = []
    async for chunk in resp.body_iterator:
        chunks.append(chunk if isinstance(chunk, bytes) else chunk.encode("utf-8"))
    return b"".join(chunks)


class BatchImportAndArchiveZipTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        seq = [7000]

        @event.listens_for(self.db, "before_flush")
        def _assign_ids(session, *_):
            for obj in session.new:
                if getattr(obj, "id", None) is None and isinstance(
                    obj, (SysUser, StudentProfile, TeacherProfile, OperationLog, ArchiveDownloadLog)
                ):
                    obj.id = seq[0]
                    seq[0] += 1

        self.db.add(College(id=1, name="计算机学院", code="CS"))
        self.db.add(Major(id=1, name="软件工程", code="SE", college_id=1))
        self.db.add_all([
            SysUser(id=1, username="t001", real_name="张导师", password_hash="x", role="TEACHER", status=1),
            SysUser(id=2, username="s001", real_name="李同学", password_hash="x", role="STUDENT", status=1),
            SysUser(id=99, username="admin", real_name="教务管理员", password_hash="x", role="ADMIN", status=1),
        ])
        self.db.add(TeacherProfile(id=10, user_id=1, teacher_no="T001"))
        self.db.add(StudentProfile(id=20, user_id=2, student_no="2026001", college_id=1, major_id=1, grade="2026"))
        self.db.commit()

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def test_import_policy_applies_to_preview_and_creation(self):
        with mock.patch("app.shared.sysconfig.get_int", return_value=1):
            data = json.loads(get_upload_policy(user=ADMIN, db=self.db).body)["data"]["user_import"]
            self.assertEqual(data, {"extensions": [".xlsx"], "max_size_mb": 1, "max_rows": 1000})
            for dry_run in (True, False):
                upload = UploadFile(filename="students.XLSX", file=io.BytesIO(b"x" * (1024 * 1024 + 1)))
                with self.assertRaises(FileException):
                    batch_import_users(upload, request=None, role="STUDENT", dry_run=dry_run, current=ADMIN, db=self.db)
        with mock.patch("app.shared.sysconfig.get_int", return_value=10):
            data = json.loads(get_upload_policy(user=ADMIN, db=self.db).body)["data"]["user_import"]
            self.assertEqual(data["max_size_mb"], 5)
            upload = UploadFile(filename="teachers.xls", file=io.BytesIO(b"x"))
            with self.assertRaises(BusinessException):
                batch_import_users(upload, request=None, role="TEACHER", dry_run=True, current=ADMIN, db=self.db)
            with mock.patch("app.shared.upload_policy.used_today", return_value=10 * 1024 * 1024):
                upload = UploadFile(filename="teachers.xlsx", file=io.BytesIO(b"x"))
                with self.assertRaises(FileException) as error:
                    batch_import_users(upload, request=None, role="TEACHER", dry_run=True, current=ADMIN, db=self.db)
                self.assertEqual(error.exception.code, 40013)

    async def test_excel_template_and_batch_import(self):
        # 1. 下载模板
        tpl_resp = download_import_template(role="STUDENT", _=ADMIN, db=self.db)
        tpl_bytes = await _read_stream(tpl_resp)
        wb_tpl = load_workbook(io.BytesIO(tpl_bytes))
        self.assertEqual(wb_tpl.sheetnames, ["导入数据", "院系专业参考"])

        # 2. 构造含 2 条合法 + 2 条异常的导入表
        wb = Workbook()
        ws = wb.active
        ws.append(["登录名", "姓名", "初始密码", "学号", "学院", "专业", "年级", "手机", "邮箱"])
        ws.append(["20268001", "赵同学", "Pass2026!", "20268001", "计算机学院", "软件工程", "2026", "13800001111", "zhao@edu.cn"])
        ws.append(["20268002", "钱同学", "Pass2026!", "20268002", "计算机学院", "软件工程", "2026", "", ""])
        ws.append(["20268003", "孙同学", "12345", "20268003", "计算机学院", "软件工程", "2026", "", ""])  # 弱密码
        ws.append(["20268004", "周同学", "Pass2026!", "20268004", "计算机学院", "不存在专业", "2026", "", ""])  # 未知专业
        buf = io.BytesIO()
        wb.save(buf)

        # 3. 预检 dry_run=True
        buf.seek(0)
        up1 = UploadFile(filename="students.xlsx", file=io.BytesIO(buf.getvalue()))
        dry = json.loads(batch_import_users(up1, request=None, role="STUDENT", dry_run=True, current=ADMIN, db=self.db).body)
        self.assertEqual(dry["data"]["valid_count"], 2)
        self.assertEqual(dry["data"]["error_count"], 2)
        self.assertEqual(dry["data"]["created_count"], 0)
        self.assertIsNone(self.db.query(SysUser).filter_by(username="20268001").first())

        # 4. 正式导入 dry_run=False
        up2 = UploadFile(filename="students.xlsx", file=io.BytesIO(buf.getvalue()))
        real = json.loads(batch_import_users(up2, request=None, role="STUDENT", dry_run=False, current=ADMIN, db=self.db).body)
        self.assertEqual(real["data"]["created_count"], 2)
        u_zhao = self.db.query(SysUser).filter_by(username="20268001").one()
        self.assertTrue(u_zhao.must_change_password)
        sp_zhao = self.db.query(StudentProfile).filter_by(user_id=u_zhao.id).one()
        self.assertEqual(sp_zhao.major_id, 1)

    async def test_archive_package_export_zip_with_sha256(self):
        self.db.add(GraduationTopic(id=30, teacher_id=10, title="归档打包课题", max_students=1, status="CLOSED"))
        self.db.add(GraduationCycle(id=40, student_id=20, academic_year="2026", topic_id=30, teacher_id=10, status="ACTIVE"))
        self.db.add(TaskBook(id=41, cycle_id=40, student_id=20, teacher_id=10, topic_id=30,
                             main_tasks="完成系统研发", basic_requirements="文档齐全", status="ACKNOWLEDGED"))
        self.db.add(OpeningReport(id=42, student_id=20, cycle_id=40, topic_id=30, teacher_id=10,
                                  title="开题报告标题", research_background="背景说明", status="APPROVED", current_version=1))
        self.db.add(GuidanceRecord(id=43, cycle_id=40, student_id=20, teacher_id=10, week_no=1,
                                   guidance_date=date(2026, 3, 15), mode="ONLINE",
                                   student_summary="完成初版", teacher_feedback="良好", status="CONFIRMED"))

        pdf_bytes = b"%PDF-1.4 archive thesis content"
        pdf_sha = hashlib.sha256(pdf_bytes).hexdigest()
        self.db.add(SysFile(id=50, original_name="毕业论文终稿.pdf", stored_name="final.pdf", extension="pdf",
                            size=len(pdf_bytes), storage_path="final.pdf", sha256=pdf_sha, uploader_id=2))
        self.db.add(ArchivePackage(id=60, cycle_id=40, student_id=20, teacher_id=10, title="归档打包课题", abstract="摘要", keywords="归档,ZIP",
                                   status="ARCHIVED", archived_at=datetime(2026, 6, 1, 10, 0, 0)))
        self.db.add(ArchiveFile(id=61, package_id=60, file_id=50, file_role="THESIS", sha256=pdf_sha))
        self.db.commit()

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "final.pdf").write_bytes(pdf_bytes)
            with mock.patch("app.modules.archive.router.storage.abs_path", side_effect=lambda rel: root / rel):
                resp = export_archive_package_zip(60, user=ADMIN, db=self.db)
                zip_bytes = await _read_stream(resp)

        with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
            names = set(zf.namelist())
            self.assertIn("01_归档摘要与元数据.json", names)
            self.assertIn("02_过程材料/毕业设计任务书.docx", names)
            self.assertIn("02_过程材料/开题报告_v1.txt", names)
            self.assertIn("02_过程材料/过程指导记录汇总.txt", names)
            self.assertIn("03_归档原文件/01_THESIS_毕业论文终稿.pdf", names)
            self.assertIn("SHA256SUMS.txt", names)
            sums = zf.read("SHA256SUMS.txt").decode("utf-8")
            self.assertIn(pdf_sha, sums)
            self.assertIn("[校验一致]", sums)


if __name__ == "__main__":
    unittest.main()
