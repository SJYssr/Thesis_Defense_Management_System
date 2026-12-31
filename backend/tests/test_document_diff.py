"""材料对比的文本对齐、退化路径及长文限制。"""
import unittest

from app.shared.report_preview import TEXT_LIMIT
from app.shared.version_diff import compare_fields


def lines(before, after):
    return compare_fields({"file_text": before}, {"file_text": after})["fields"][0]["lines"]


class DocumentDiffTests(unittest.TestCase):
    def test_multiple_edits_preserve_offsets_including_unicode(self):
        before, after = "📄原文是第一版，末尾待删。", "📄原文是第二版，末尾。"
        result = lines(before, after)[0]
        self.assertEqual(result["op"], "modify")
        self.assertEqual([(before[a:b], after[c:d]) for a, b, c, d in result["edits"]], [("一", "二"), ("待删", "")])
        self.assertEqual(lines("开题报告", "开题答辩报告")[0]["edits"], [(2, 2, 2, 4)])

    def test_mixed_insert_delete_surrounding_modified_paragraph(self):
        before = "标题\n\n旧段落\n测试十名学生\n其他内容"
        after = "标题\r\n测试百名学生\n补充结果\n其他内容"
        result = lines(before, after)
        self.assertEqual([line["op"] for line in result], ["equal", "remove", "modify", "add", "equal"])
        self.assertEqual(result[1]["text"], "旧段落")
        self.assertEqual(result[3]["text"], "补充结果")
        self.assertEqual(lines(after, after)[0]["op"], "equal")

    def test_missing_text_never_treated_as_deleted_or_identical(self):
        for before, after in [("", ""), ("正文", ""), ("", "正文")]:
            data = compare_fields({"file_name": "甲.pdf", "file_text": before}, {"file_name": "乙.pdf", "file_text": after})
            self.assertIn("无法核对", data["warning"])
            self.assertEqual([f["field"] for f in data["fields"]], ["file_name"])
            self.assertEqual(data["fields"][0]["lines"][0]["op"], "modify")

    def test_long_paragraph_and_repeated_lines(self):
        same = "内容" * 100_000
        row = lines(same + "旧" + same, same + "新" + same)[0]
        self.assertEqual(row["edits"], [(len(same), len(same) + 1, len(same), len(same) + 1)])
        self.assertEqual(lines("甲" * 5000, "乙" * 5000)[0]["edits"], [(0, 5000, 0, 5000)])
        data = compare_fields({"file_text": "甲" * TEXT_LIMIT}, {"file_text": "乙"})
        self.assertIn("已提取", data["warning"])
        self.assertLessEqual(len(lines("甲\n" * 50000, "乙\n" * 50000)), 12000)

    def test_old_form_and_raw_html_are_plain_data(self):
        payload = compare_fields({"title": "旧题", "empty": ""}, {"title": "新题", "empty": "<b>原样</b>"})
        self.assertEqual(payload["changed_fields_count"], 2)
        self.assertEqual(payload["fields"][1]["lines"], [{"op": "add", "text": "<b>原样</b>"}])

    def test_repeated_rows_keep_their_position_after_deletion_and_insertion(self):
        before = "一致\n" * 800 + "这一行将改写\n" + "一致\n" * 650
        after = "一致\n" * 800 + "前面补充一行\n这一行已改写\n" + "一致\n" * 650
        result = lines(before, after)
        self.assertEqual([row["op"] for row in result if row["op"] != "equal"], ["add", "modify"])
        self.assertEqual(len(result), 1452)

    def test_mixed_form_and_document_keep_the_whole_body_on_both_sides(self):
        data = compare_fields({"plan": "预期结果", "method": "调查", "title": "目标"},
                              {"file_text": "目标\n访谈\n预期结果", "file_name": "报告.docx"},
                              fields=["title", "method", "plan"])
        self.assertIn("在线表单", data["warning"])
        self.assertEqual([line["op"] for line in data["fields"][0]["lines"]], ["equal", "modify", "equal"])
        self.assertEqual(data["fields"][0]["lines"][1]["before"], "调查")
