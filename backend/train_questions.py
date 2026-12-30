"""离线训练问题意图分类器，使用隔离的基础、微调和评测集合。只接受人工整理的本地样本。"""
import argparse
import json
from pathlib import Path

import numpy as np

from app.ai.rag.question import DIM, INTENTS, confident, features, predict

DATA = Path(__file__).parent / "eval_datasets" / "query_intents.json"


def datasets(path):
    raw = json.loads(path.read_text(encoding="utf-8"))
    if set(raw) != set(INTENTS):
        raise ValueError("样本必须覆盖所有检索意图")
    splits = {}
    seen = set()
    for name in ("base", "tune", "test"):
        rows = []
        for label in INTENTS:
            if not raw[label][name]:
                raise ValueError(f"缺少 {label} 的 {name} 样本")
            for question in raw[label][name]:
                normalized = "".join(question.lower().split()).strip("。?？")
                if not normalized or normalized in seen:
                    raise ValueError("存在重复、空白或跨集合样本")
                seen.add(normalized)
                rows.append((question, label))
        splits[name] = rows
    return splits


def fit(rows, initial, steps, lr):
    """对归一化特征训练多分类 softmax。微调以上一阶段权重为起点。"""
    w = initial.copy()
    samples = [features(q) for q, _ in rows]
    cols = np.concatenate([idx for idx, _ in samples])
    indices, inverse = np.unique(cols, return_inverse=True)
    x = np.zeros((len(rows), len(indices)), dtype=np.float32)
    x[np.repeat(np.arange(len(rows)), [len(i) for i, _ in samples]), inverse] = np.concatenate([v for _, v in samples])
    y = np.eye(len(INTENTS), dtype=np.float32)[[list(INTENTS).index(label) for _, label in rows]]
    # 仅更新当前阶段出现的特征，保留其余已学权重。
    learned = w[indices]
    for _ in range(steps):
        logits = np.einsum("ij,jk->ik", x, learned)
        p = np.exp(logits - logits.max(axis=1, keepdims=True))
        p /= p.sum(axis=1, keepdims=True)
        gradient = np.einsum("ij,ik->jk", x, p - y) / len(rows)
        learned -= lr * (gradient + 0.00015 * learned)
    if not np.isfinite(learned).all():
        raise ValueError("训练结果包含非有限数值")
    w[indices] = learned
    return w


def evaluate(w, rows):
    correct = accepted = accepted_correct = 0
    for text, truth in rows:
        label, score, margin = predict(text, w)
        correct += label == truth
        if confident(score, margin) and label != "other":
            accepted += 1
            accepted_correct += label == truth
    return {"correct": correct, "total": len(rows), "expanded": accepted, "expanded_correct": accepted_correct}


def train(path):
    data = datasets(path)
    initial = np.zeros((DIM, len(INTENTS)), dtype=np.float32)
    base = fit(data["base"], initial, 90, 32)
    tuned = fit(data["tune"], base, 110, 24).astype(np.float16)
    stats = {"counts": {k: len(v) for k, v in data.items()},
             "base": evaluate(base, data["test"]), "fine_tuned": evaluate(tuned.astype(np.float32), data["test"])}
    return tuned, stats


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--data", type=Path, default=DATA)
    cli.add_argument("--output", type=Path, help="指定 .npz 时写入复训结果，默认仅报告隔离评测")
    args = cli.parse_args()
    weights, metrics = train(args.data)
    if args.output:
        if args.output.suffix != ".npz":
            cli.error("输出文件需使用 .npz 扩展名")
        np.savez_compressed(args.output, weights=weights, classes=np.array(list(INTENTS)))
    print(json.dumps(metrics, ensure_ascii=False, indent=2))
