"""RAG 评测指标与相关性解析单测(roadmap 九十一章)."""
import unittest

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.ai.rag.evaluation import (
    AIDocumentChunk_student_filter,
    _resolve_relevant,
    recall_at_k,
    reciprocal_rank,
)
from app.db.base import Base
from app.models import all as _all_models  # noqa: F401
from app.models.ai import AIDocument, AIDocumentChunk


class MetricTest(unittest.TestCase):
    def test_reader_trial_is_independent_and_every_label_matches_a_parsed_section(self):
        from pathlib import Path

        from app.ai.document.loader import parse_document
        from app.ai.document.splitter import split_sections
        from app.ai.rag.evaluation import load_dataset_file

        folder = Path(__file__).resolve().parents[1] / "eval_datasets"
        dataset = load_dataset_file(str(folder / "reader_trial.json"))
        sections = parse_document(str(folder / "reader_trial.md"))
        titles = [chunk["section_title"] for chunk in split_sections(sections)]
        self.assertEqual(len(set(titles)), 15)
        questions = dataset["questions"]
        self.assertEqual(len({row["question"] for row in questions}), 18)
        self.assertEqual({s for row in questions for s in row["expected_sections"]}, set(titles))
        self.assertEqual(sum(len(row["expected_sections"]) == 2 for row in questions), 3)
        other = set()
        for name in ("demo_thesis", "knowledge_holdout"):
            other.update(q["question"] for q in load_dataset_file(str(folder / f"{name}.json"))["questions"])
        self.assertFalse(other.intersection(q["question"] for q in questions))

    def test_recall_at_k(self):
        relevant = {1, 2, 3}
        self.assertEqual(recall_at_k([1, 2, 9, 4], relevant, 4), 2 / 3)
        self.assertEqual(recall_at_k([1, 2, 3], relevant, 5), 1.0)
        self.assertEqual(recall_at_k([9, 1], relevant, 1), 0.0, "只看 top-1")
        self.assertEqual(recall_at_k([1, 2], relevant, 2), 2 / 3)
        self.assertEqual(recall_at_k([1], set(), 5), 0.0, "无相关集返回 0")

    def test_reciprocal_rank(self):
        relevant = {7, 9}
        self.assertEqual(reciprocal_rank([3, 7, 5], relevant), 0.5)
        self.assertEqual(reciprocal_rank([9, 7], relevant), 1.0)
        self.assertEqual(reciprocal_rank([1, 2, 3], relevant), 0.0, "无命中")


class RelevantResolveTest(unittest.TestCase):
    def test_resolve_by_section_and_content(self):
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        with Session(engine) as db:
            db.add_all([
                AIDocument(id=1, student_id=21, scope="STUDENT", document_type="THESIS", document_name="本人论文"),
                AIDocument(id=2, student_id=None, scope="GLOBAL", document_type="DEFENSE_RULE", document_name="规范"),
                AIDocumentChunk(id=1, document_id=1, student_id=21, scope="STUDENT",
                                document_type="THESIS", chunk_index=0,
                                section_title="3.2 毕业设计状态机", content="选题→开题→中期→终期→毕业材料 五阶段"),
                AIDocumentChunk(id=2, document_id=1, student_id=21, scope="STUDENT",
                                document_type="THESIS", chunk_index=1,
                                section_title="3.3 数据库设计", content="核心表包括 sys_user 用户表"),
                AIDocumentChunk(id=3, document_id=2, student_id=None, scope="GLOBAL",
                                document_type="DEFENSE_RULE", chunk_index=0,
                                section_title="答辩纪律", content="迟到 10 分钟视为缺席"),
            ])
            db.flush()

            by_section = _resolve_relevant(db, 21, {"expected_sections": ["3.2 毕业设计状态机"]})
            self.assertEqual(by_section, {1})

            by_content = _resolve_relevant(db, 21, {"expected_content": ["sys_user 用户表"]})
            self.assertEqual(by_content, {2})

            explicit = _resolve_relevant(db, 21, {"expected_chunk_ids": [3]})
            self.assertEqual(explicit, {3}, "显式标注可跨 scope 指定")

            none = _resolve_relevant(db, 21, {"question": "无标注"})
            self.assertEqual(none, set())

    def test_student_filter_includes_global_chunks(self):
        cond = AIDocumentChunk_student_filter(21)
        self.assertIn("IN", str(cond))
        cond_global = AIDocumentChunk_student_filter(None)
        self.assertIn("IS NULL", str(cond_global))


if __name__ == "__main__":
    unittest.main()


class CitationAuditTest(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite:///:memory:")
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        self.db = Session(engine)
        self.addCleanup(self.db.close)
        for i, section, body, status in [(1, "测试", "命中率为80%。", "SUCCESS"),
                                          (2, None, "温度为24度。", "SUCCESS"),
                                          (3, "测试", "命中率为19%。", "WAITING")]:
            self.db.add(AIDocument(id=i, scope="GLOBAL", document_type="REFERENCE", document_name=f"材料{i}",
                                   index_status=status, chunk_count=1))
            self.db.add(AIDocumentChunk(id=i, document_id=i, scope="GLOBAL", document_type="REFERENCE",
                                        chunk_index=0, section_title=section, content=body))
        self.db.commit()
        self.data = {"name": "核验标注", "questions": [
            {"question": "命中率是多少", "expected_sections": ["测试"]},
            {"question": "命中率是多少", "expected_chunk_ids": [3]},
            {"question": "温度是多少", "expected_chunk_ids": [1]},
        ]}

    def test_excerpts_are_scored_against_independent_current_labels(self):
        from app.ai.rag.evaluation import evaluate_dataset

        result = evaluate_dataset(self.db, self.data, ("keyword",), audit_citations=True)
        self.assertEqual(result["questions"], 2)
        self.assertEqual(result["skipped_unlabeled"], 1)
        stats = result["strategies"]["keyword"]
        self.assertEqual(stats["per_question"][0]["relevant_count"], 1)
        self.assertEqual(stats["excerpts"]["answered"], 2)
        self.assertEqual(stats["excerpts"]["with_labeled_source"], 1)
        self.assertEqual(stats["excerpts"]["labeled_sources"], 1)
        self.assertEqual(stats["excerpts"]["sources"], 2)
        self.assertNotIn("80%", str(result))

    def test_precision_and_complete_coverage_are_independent_on_compound_queries(self):
        from app.ai.rag.evaluation import evaluate_dataset

        data = {"questions": [
            {"question": "命中率是多少", "expected_chunk_ids": [1, 2]},
            {"question": "温度和命中率分别是多少", "expected_chunk_ids": [1]},
            {"question": "温度和命中率分别是多少", "expected_chunk_ids": [1, 2]},
            {"question": "规模是多少", "expected_chunk_ids": [1]},
        ]}
        report = evaluate_dataset(self.db, data, ("keyword",), audit_citations=True)
        stats = report["strategies"]["keyword"]
        self.assertEqual([q["excerpts"]["covers_all_labels"] for q in stats["per_question"]],
                         [False, True, True, False])
        self.assertEqual([q["excerpts"]["exact_set"] for q in stats["per_question"]], [False, False, True, False])
        self.assertEqual(stats["excerpts"]["all_sources_labeled"], 2)
        self.assertEqual(stats["excerpts"]["covers_all_labels"], 2)
        self.assertEqual(stats["excerpts"]["exact_set"], 1)

    def test_judge_sees_marked_evidence_and_checked_output_and_rejects_string_booleans(self):
        from unittest.mock import Mock, patch

        from app.ai.embedding.factory import EmbeddingFactory
        from app.ai.llm.factory import LLMFactory
        from rag_experiment import answer_arm

        llm = Mock()
        llm.name = "scripted"
        llm.complete.side_effect = ["不确定", "温度为99度[1]。",
                                    '{"correct":"false","hallucinated":"true"}',
                                    '{"correct":false,"hallucinated":false}']
        with patch.object(LLMFactory, "get", return_value=llm), patch.object(EmbeddingFactory, "get", side_effect=OSError()):
            report = answer_arm(self.db, {"questions": self.data["questions"][-1:]}, 1)
        self.assertEqual(report["plain"]["judged"], 0)
        self.assertIsNone(report["plain"]["correct_rate"])
        self.assertEqual(report["rag"]["judged"], 1)
        self.assertEqual(report["rag"]["hallucination_rate"], 0)
        self.assertEqual(report["details"][0]["cited_chunk_ids"], [2])
        self.assertEqual(report["details"][0]["expected_chunk_ids"], [1])
        judge = llm.complete.call_args_list[-1].args[1]
        self.assertIn("80%", judge.split("【问题】")[0])
        self.assertIn("24度", judge.split("【回答】")[1])
        self.assertNotIn("99度", judge)


class FtSearchParseTest(unittest.TestCase):
    """Redis 不同版本 FT.SEARCH 应答格式解析(修复: 扁平格式曾被静默丢弃)."""

    def test_flat_format(self):
        from app.ai.vector.store import _parse_ftsearch_rows

        rows = [2, b"rag:chunk:7", [b"__score", b"0.31", b"student_id", b"1"],
                b"rag:chunk:3", [b"__score", b"0.66", b"student_id", b"1"]]
        parsed = _parse_ftsearch_rows(rows)
        self.assertEqual([(k, f[1]) for k, f in parsed],
                         [(b"rag:chunk:7", b"0.31"), (b"rag:chunk:3", b"0.66")])

    def test_nested_format(self):
        from app.ai.vector.store import _parse_ftsearch_rows

        rows = [1, [b"rag:chunk:7", [b"__score", b"0.31"]]]
        parsed = _parse_ftsearch_rows(rows)
        self.assertEqual(parsed, [(b"rag:chunk:7", [b"__score", b"0.31"])])

    def test_empty(self):
        from app.ai.vector.store import _parse_ftsearch_rows

        self.assertEqual(_parse_ftsearch_rows([0]), [])
