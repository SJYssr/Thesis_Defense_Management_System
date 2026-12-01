"""Exercise student uploads, retrieval and scored live defenses against a disposable local stack."""
import argparse
import asyncio
import base64
import io
import json
import math
import re
import time
import zipfile
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
from sqlalchemy import func, insert, select

from app.core.config import settings
from app.core.security import create_access_token
from app.db.redis import RedisKeys, redis_client
from app.db.session import SessionLocal
from app.models.ai import AIDocument, AIDocumentChunk, VectorProjectionJob
from app.models.business import GraduationCycle, GraduationTopic, TopicSelection
from app.models.user import StudentProfile, SysUser, TeacherProfile

PREFIX = "cohort-bench-"
MARKERS = re.compile(r"COHORT\d{5}")
FACTS = [
    ("权限缓存", "权限变更后，服务清除Redis缓存中的旧权限。"),
    ("任务重试", "任务队列在重试前核对业务编号，避免重复执行。"),
    ("令牌校验", "审批令牌只能用一次，过期后会拒绝请求。"),
    ("审批流程", "发起审批后，系统将申请交给负责人确认。"),
    ("排队策略", "同一窗口的预约按{order}分配名额。"),
    ("恢复流程", "断电重启后，系统根据提交日志恢复最后一次确认的预约。"),
]


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def seed(count):
    with SessionLocal.begin() as db:
        require(not db.scalar(select(func.count()).select_from(SysUser)), "prepare needs a fresh, migrated database")
        teacher = SysUser(username=PREFIX + "teacher", real_name="压测教师", password_hash="!", role="TEACHER")
        db.add(teacher)
        db.flush()
        profile = TeacherProfile(user_id=teacher.id, teacher_no="BENCH", max_students=count)
        db.add(profile)
        db.flush()
        topic = GraduationTopic(title="预约审批与权限管理系统", teacher_id=profile.id, max_students=count,
                                status="PUBLISHED")
        db.add(topic)
        db.flush()
        accounts = list(db.execute(insert(SysUser).returning(SysUser.id, SysUser.username), [
            dict(username=PREFIX + str(i), password_hash="!", real_name="压测学生", role="STUDENT")
            for i in range(1, count + 1)]))
        students = list(db.scalars(insert(StudentProfile).returning(StudentProfile.id), [
            dict(user_id=user_id, student_no=name) for user_id, name in accounts]))
        cycles = db.execute(insert(GraduationCycle).returning(GraduationCycle.id, GraduationCycle.student_id), [
            dict(student_id=s, teacher_id=profile.id, topic_id=topic.id, academic_year="2026-2027", status="ACTIVE")
            for s in students]).all()
        db.execute(insert(TopicSelection), [
            dict(student_id=s, cycle_id=c, teacher_id=profile.id, topic_id=topic.id, status="APPROVED", active_flag=1)
            for c, s in cycles])


def marker(student):
    return f"COHORT{student:05d}"


def materials(student, report_sections=6):
    order = "先到先得" if student % 2 else "最近提交优先"
    passages = [(name, fact.format(order=order) + f" 本材料的验证编号为{marker(student)}。") for name, fact in FACTS]
    sections = []
    for i in range(report_sections):
        name, body = passages[i % len(passages)]
        sections.append(f"## {name}场景{i + 1}\n{body} "
                        f"在第{i + 1}个窗口提交预约后，状态变更写入审计记录。"
                        f"验收时重新读取已提交的预约，按{order}检查处理结果及通知顺序。")
    report = "\n\n".join(sections)
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
        for i, (_, body) in enumerate(passages):
            z.writestr(f"app/unit_{i}.py", f'def process(queue):\n    """{body}"""\n    return queue.pop({0 if student % 2 else -1})\n')
    return [("REPORT", "设计报告.md", report.encode()), ("SOURCE_CODE", "项目源码.zip", archive.getvalue())]


def students():
    with SessionLocal() as db:
        rows = db.execute(select(StudentProfile.id, SysUser.id).join(SysUser, StudentProfile.user_id == SysUser.id)
                          .where(SysUser.username.startswith(PREFIX)).order_by(StudentProfile.id))
        return [(s, {"Authorization": "Bearer " + create_access_token(u, "STUDENT")}) for s, u in rows]


def evidence():
    with SessionLocal() as db:
        rows = db.execute(select(AIDocumentChunk.id, AIDocument.id, AIDocument.student_id, AIDocumentChunk.content)
                          .join(AIDocument, AIDocument.id == AIDocumentChunk.document_id))
        result = {}
        for cid, doc, owner, content in rows:
            require(set(MARKERS.findall(content)) == {marker(owner)}, f"invalid SQL chunk {cid}")
            result[cid] = (doc, owner, content)
        return result


def redis_docs():
    info = iter(redis_client.execute_command("FT.INFO", RedisKeys.RAG_INDEX))
    return int(dict(zip(info, info))[b"num_docs"])


def search_stats():
    stat = redis_client.info("commandstats").get("cmdstat_FT.SEARCH", {})
    return stat.get("calls", 0), stat.get("failed_calls", 0) + stat.get("rejected_calls", 0)


async def wait_index(expected, timeout):
    start = time.perf_counter()
    while time.perf_counter() - start < timeout:
        with SessionLocal() as db:
            states = dict(db.execute(select(AIDocument.index_status, func.count()).group_by(AIDocument.index_status)).all())
            pending = db.scalar(select(func.count()).select_from(VectorProjectionJob))
        if states == {"SUCCESS": expected} and not pending:
            data = evidence()
            if redis_docs() == len(data):
                return data
        await asyncio.sleep(1)
    raise RuntimeError(f"index deadline exceeded: states={states} outstanding projections={pending}")


class Run:
    def __init__(self, client):
        self.client = client
        self.durations = defaultdict(list)
        self.counts = Counter()

    async def api(self, key, method, path, headers, **kwargs):
        start = time.perf_counter()
        r = await self.client.request(method, path, headers=headers, **kwargs)
        self.durations[key].append((time.perf_counter() - start) * 1000)
        require(r.status_code == 200, f"{key} HTTP {r.status_code} {r.text[:350]}")
        data = r.json()
        require(data["code"] == 0, f"{key}: {data['message']}")
        return data["data"]

    async def upload(self, student, headers, sections=6):
        for kind, name, content in materials(student, sections):
            await self.api("upload", "POST", "ai/defense/materials", headers,
                           params={"kind": kind}, files={"file": (name, content)})

    def sources(self, data, owner, sources):
        require(bool(sources), f"no evidence for {owner}")
        for hit in sources:
            cid = hit["chunk_id"]
            doc, student, content = data[cid]
            excerpt = hit.get("excerpt") or hit.get("content")
            require(student == owner and doc == hit["document_id"] and excerpt and excerpt in content,
                    f"source mismatch for student {owner}, chunk {cid}")
        self.counts["sources_checked"] += len(sources)

    async def search(self, data, student, headers):
        result = await self.api("search", "POST", "ai/rag/query", headers, json={"query": "权限缓存变更及预约策略"})
        self.sources(data, student, result["chunks"])
        require(any("vector" in hit["source"] for hit in result["chunks"]), "search returned no vector candidate")

    async def bank(self, data, student, headers):
        result = await self.api("question_bank", "POST", "ai/defense/questions/generate", headers,
                                json={"question_count": 3})
        require(len(result["questions"]) == 3, "question bank is incomplete")
        kinds = set()
        for question in result["questions"]:
            self.sources(data, student, question["sources"])
            kinds.update(s["document_type"] for s in question["sources"])
            require(not (set(MARKERS.findall(json.dumps(question, ensure_ascii=False))) - {marker(student)}),
                    "alien material in generated bank")
        require(kinds == {"SOURCE_CODE", "PRACTICE_REPORT"}, "bank missed report or source archive")
        self.counts["bank_questions"] += len(result["questions"])

    async def defense(self, data, student, headers, deadline):
        current = await self.api("start", "POST", "ai/defense/live/start", headers,
                                 json={"request_id": str(uuid4()), "question_count": 3})
        path = f"ai/defense/sessions/{current['session_id']}"
        while not current.get("finished"):
            self.sources(data, student, current["sources"])
            require(not (set(MARKERS.findall(current["question"])) - {marker(student)}), "alien question text")
            number = current["turn_no"]
            require(number <= 10, "unexpected defense length")
            answer = ("我用Redis做权限缓存", "权限变更时删缓存", "我负责做审批流", "按进度分配不同角色")
            current = await self.api("advance", "POST", path + "/live/advance", headers,
                                     json={"turn_no": number, "answer": answer[min(number - 1, 3)]})
        start = time.perf_counter()
        while time.perf_counter() - start < deadline:
            report = await self.api("report_read", "GET", path + "/report", headers)
            if report["report_status"] == "ready":
                break
            require(report["report_status"] != "failed", "report grading failed")
            await asyncio.sleep(1)
        else:
            raise RuntimeError("report grading timed out")
        self.durations["report_ready"].append((time.perf_counter() - start) * 1000)
        followups = 0
        for turn in report["turns"]:
            self.sources(data, student, turn["sources"])
            allowed = {s["chunk_id"] for s in turn["sources"]}
            require(turn["total_score"] is not None and turn["assessment"], "missing scored evidence")
            for point in turn["assessment"]:
                ids = point["source_ids"]
                require(ids and set(ids) <= allowed and any(point["expectation"] in data[i][2] for i in ids),
                        "score expectation not in authorized source")
            require(not (set(MARKERS.findall(json.dumps(turn, ensure_ascii=False))) - {marker(student)}),
                    "alien material in graded turn")
            followups += int(turn["is_follow_up"])
        require(followups >= 1, "defense did not exercise follow-up")
        self.counts.update(sessions=1, graded_turns=len(report["turns"]), followups=followups)


async def wave(rows, slots, action):
    sem = asyncio.Semaphore(slots)

    async def limited(row):
        async with sem:
            await action(*row)
    results = await asyncio.gather(*(limited(row) for row in rows), return_exceptions=True)
    errors = Counter(str(r) for r in results if isinstance(r, BaseException))
    return {"students": len(rows), "concurrency": min(slots, len(rows)), "errors": sum(errors.values()),
            "error_examples": dict(errors.most_common(4))}


def timing(values):
    ordered = sorted(values)
    return {"n": len(values), **{f"p{n}_ms": round(ordered[math.ceil(len(values) * n / 100) - 1], 1)
                                 for n in (50, 95, 99)}}


def save_result(result, path):
    report = json.dumps(result, ensure_ascii=False, indent=2)
    print(report)
    if path:
        path.write_text(report + "\n", encoding="utf-8")


async def rebuild(args):
    """Use a fresh Redis instance and a clone of the completed cohort database."""
    from app.models.ai import AIProvider
    from app.tasks.vector_repair import schedule_full_rebuild

    owners = {s for s, _ in students()}
    require(len(owners) == args.students and redis_client.dbsize() == 0, "expected cohort fixture and empty Redis")
    with SessionLocal() as db:
        require(not db.scalar(select(func.count()).select_from(AIProvider)), "rebuild test needs unbound AI")
        docs = db.execute(select(AIDocument.student_id, AIDocument.scope, AIDocument.index_status)).all()
        require(len(docs) == 2 * len(owners) and all(s in owners and scope == "STUDENT" and status == "SUCCESS"
                                                     for s, scope, status in docs), "unexpected source database")
    start = time.perf_counter()
    scheduled = schedule_full_rebuild()
    require(scheduled == len(docs), "not all documents scheduled")
    chunks = await wait_index(scheduled, args.timeout)
    elapsed = time.perf_counter() - start
    # Compare every persisted binary value and both relational identifiers on the newly built Redis instance.
    with SessionLocal() as db:
        stmt = select(AIDocumentChunk.id, AIDocumentChunk.document_id, AIDocumentChunk.student_id,
                      AIDocumentChunk.embedding).order_by(AIDocumentChunk.id).execution_options(yield_per=128)
        for rows in db.execute(stmt).partitions(128):
            batch = redis_client.pipeline(transaction=False)
            for cid, *_ in rows:
                batch.hmget(RedisKeys.RAG_CHUNK.format(chunk_id=cid), "document_id", "student_id", "embedding")
            for (cid, doc, student, embedding), (actual_doc, actual_owner, binary) in zip(rows, batch.execute(), strict=True):
                require((int(actual_doc), int(actual_owner), binary) == (doc, student, base64.b64decode(embedding)),
                        f"Redis rebuild mismatch at chunk {cid}")
    save_result(dict(phase="rebuild", students=len(owners), documents=scheduled, verified_vectors=len(chunks),
                     elapsed_s=round(elapsed, 2), ai_providers=0), args.output)


async def main(args):
    require(settings.app_env == "test" and settings.ai_test_mode == ("" if args.phase == "rebuild" else "mock") and
            all(h in ("localhost", "127.0.0.1", "::1") for h in
                (urlsplit(args.url).hostname, settings.postgres_host, settings.redis_host)), "local test stack required")
    require(0 < args.students <= 99999 and args.report_sections > 0 and args.timeout > 0
            and args.concurrency >= 1 and args.sessions >= 1 and 0 <= args.offset < args.students, "invalid workload size")
    if args.phase == "rebuild":
        return await rebuild(args)
    if args.phase == "prepare":
        seed(args.students)
    rows = students()
    require(len(rows) == args.students, "student count differs from fixture")
    async with httpx.AsyncClient(base_url=args.url.rstrip("/") + "/", timeout=120, trust_env=False,
                                 limits=httpx.Limits(max_connections=args.concurrency)) as client:
        run = Run(client)
        start = time.perf_counter()
        if args.phase == "prepare":
            result = await wave(rows, args.concurrency, lambda s, h: run.upload(s, h, args.report_sections))
            result["upload_elapsed_s"] = round(time.perf_counter() - start, 2)
            result["report_sections"] = args.report_sections
            require(not result["errors"], str(result))
            data = await wait_index(2 * len(rows), args.timeout)
        else:
            data = await wait_index(2 * len(rows), args.timeout)
            start = time.perf_counter()
            calls, failures = search_stats()
            if args.phase == "search":
                result = await wave(rows, args.concurrency, lambda s, h: run.search(data, s, h))
                after, after_failures = search_stats()
                result["redis_search_calls"] = after - calls
                result["redis_search_errors"] = after_failures - failures
                require(not result["redis_search_errors"], "Redis search command failed")
                require(result["redis_search_calls"] >= len(rows), "Redis vector search was not exercised for every request")
            elif args.phase == "bank":
                result = await wave(rows[-args.sessions:], args.concurrency, lambda s, h: run.bank(data, s, h))
            else:
                sample = rows[args.offset:args.offset + args.sessions]
                result = await wave(sample, args.concurrency, lambda s, h: run.defense(data, s, h, args.timeout))
                result["student_offset"] = args.offset
        result.update(phase=args.phase, elapsed_s=round(time.perf_counter()-start, 2), sql_chunks=len(data),
                      redis_vectors=redis_docs(), counts=dict(run.counts),
                      latency={key: timing(v) for key, v in run.durations.items()})
        save_result(result, args.output)
        require(not result["errors"], "benchmark had errors")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("phase", choices=["prepare", "search", "bank", "defense", "rebuild"])
    p.add_argument("--url", default="http://127.0.0.1:28080/api/v1/")
    p.add_argument("--students", type=int, default=2000)
    p.add_argument("--concurrency", type=int, default=50)
    p.add_argument("--report-sections", type=int, default=36)
    p.add_argument("--sessions", type=int, default=100)
    p.add_argument("--offset", type=int, default=0, help="first student for the live defense sample")
    p.add_argument("--timeout", type=float, default=600)
    p.add_argument("--output", type=Path)
    asyncio.run(main(p.parse_args()))
