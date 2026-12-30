"""推理工件可复训，域外输入不强套意图，多个子问题分开分析。"""
import unittest
from unittest.mock import patch

import numpy as np

from app.ai.rag.question import _weights, analyze_query
from train_questions import DATA, train


class QueryAnalysisTest(unittest.TestCase):
    def test_training_and_published_weights(self):
        trained, stats = train(DATA)
        self.assertEqual(stats["counts"], {"base": 120, "tune": 240, "test": 80})
        self.assertGreater(stats["fine_tuned"]["correct"], stats["base"]["correct"])
        self.assertGreaterEqual(stats["fine_tuned"]["correct"], 60)
        self.assertGreaterEqual(stats["fine_tuned"]["expanded"], 30)
        self.assertGreaterEqual(stats["fine_tuned"]["expanded_correct"] / stats["fine_tuned"]["expanded"], 0.85)
        np.testing.assert_allclose(_weights(), trained.astype(np.float32), rtol=0.002, atol=0.0001)

    def test_multiple_intents_and_focus_terms(self):
        result = analyze_query("论文实验结果如何，后续改进方向是什么？")
        self.assertEqual(result.intents, ("metrics", "limits"))
        self.assertIn("实验", result.keywords)
        self.assertNotIn("如何", result.keywords)
        self.assertIn("展望", result.terms)
        self.assertEqual(analyze_query("老师为什么退回我的开题报告").intents, ("revision",))
        self.assertEqual(analyze_query("毕业设计的正文用多大字号").intents, ("layout",))

    def test_schema_and_groups_are_explicit_constraints(self):
        for query in ("审批意见保存在哪张表中", "列出这些表的主键", "答辩材料存在哪些表中？"):
            self.assertTrue(analyze_query(query).schema)
            self.assertIn("数据库", analyze_query(query).terms)
        for query in ("表中数据是什么意思", "实验数据表明了什么", "请比较表格中的数据"):
            self.assertFalse(analyze_query(query).schema)
        self.assertEqual(analyze_query("第三组、3组和第３组").groups, {"3"})
        self.assertEqual(analyze_query("第十一组与第12组和第二十一组").groups, {"11", "12", "21"})
        self.assertEqual(analyze_query("A组和ｂ组的结果").groups, {"a", "b"})
        self.assertEqual(analyze_query("实验组与对照组的成绩如何").groups, {"实验", "对照"})
        self.assertFalse(analyze_query("A组件如何与B组件组合").groups)

    def test_uncertain_or_missing_weights_do_not_expand(self):
        self.assertEqual(analyze_query("zzdfgqwe").terms, ())
        self.assertEqual(analyze_query("").intents, ())
        with patch("app.ai.rag.question._weights", return_value=None):
            result = analyze_query("毕业论文选题的研究背景")
            self.assertIn("研究", result.keywords)
            self.assertFalse(result.terms)
