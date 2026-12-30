"""RAGService: 统一入口 index / retrieve / answer(roadmap 三十七/九十四章).

文档入库流程(roadmap 三十二章):
文件解析 → 文本清洗 → 章节识别 → Chunk → Embedding → Redis Vector / PostgreSQL → 元数据落库.
"""
import logging
from collections.abc import Generator
from datetime import datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, defer

from app.ai.document.loader import Section, clean_text, parse_document, split_by_headings
from app.ai.document.source_archive import SourceArchiveError, parse_source_archive
from app.ai.document.splitter import search_preview, split_sections
from app.ai.embedding.factory import EmbeddingFactory
from app.ai.llm.factory import AIServiceUnavailable, LLMFactory
from app.ai.rag.index_diagnostics import IndexIssue, public_index_error
from app.ai.rag.practice_sources import (
    REPORTS,
    approved_report_files,
    cycle_documents,
    indexable_file,
    material_files,
    practice_documents,
    report_text,
)
from app.ai.rag.retriever import HybridRetriever, RetrievedChunk, readable_previews
from app.ai.rag.vector_projection import apply_projection, record_projection
from app.ai.vector.store import student_scope_filter, vec_to_b64, vector_store
from app.core.config import settings
from app.core.exceptions import AIServiceException, BusinessException, FileException
from app.models.ai import AIDocument, AIDocumentChunk, AIUsageLog
from app.models.system import SysFile
from app.shared.storage import storage

logger = logging.getLogger("app.ai.rag")

from app.ai.prompts import DOC_TYPE_CN  # noqa: E402 — 供本模块与外部继续从 rag_service 引用


def _next_attempt(attempts):
    delay = min(3600, 15 * (2 ** min(attempts - 1, 8)))
    return datetime.now() + timedelta(seconds=delay)


class RAGService:
    def __init__(self, db: Session):
        self.db = db

    # ---------- 索引 ----------

    def index_document(self, document_id: int, *, only_due: bool = False) -> dict:
        """Claim a durable input once; a dead worker's processing lease expires."""
        from app.tasks.dispatcher import INDEX_LEASE_SECONDS, index_due

        stmt = select(AIDocument).where(AIDocument.id == document_id)
        if only_due:
            stmt = stmt.where(index_due(datetime.now()))
        doc = self.db.scalar(stmt.with_for_update(skip_locked=only_due).execution_options(populate_existing=True))
        if doc is None:
            self.db.rollback()
            if only_due:
                return {"document_id": document_id, "status": "SKIPPED"}
            raise ValueError("文档不存在")
        doc.index_status = "PROCESSING"
        doc.index_attempts = (doc.index_attempts or 0) + 1
        doc.index_retry_at = datetime.now() + timedelta(seconds=INDEX_LEASE_SECONDS)
        self.db.commit()

        # Keep this outer lock across the savepoint rollback and the failure status write.
        doc = self.db.get(AIDocument, document_id, with_for_update=True, populate_existing=True)
        if doc is None:
            raise FileException("文档已移除")
        try:
            with self.db.begin_nested():
                old_ids, count, keyword_only = self._replace_chunks(doc)
                job_id = None if keyword_only else record_projection(self.db, doc.id, old_ids)
                doc.index_status = "PARTIAL"
                doc.indexed_at = datetime.now()
                doc.chunk_count = count
                doc.index_retry_at = _next_attempt(doc.index_attempts) if keyword_only else None
                doc.error_message = IndexIssue.KEYWORD_ONLY.value if keyword_only else None
                if not keyword_only:
                    doc.index_attempts = 0
        except Exception as exc:
            if isinstance(exc, (FileException, AIServiceUnavailable)):
                error = exc
            else:
                error = AIServiceException(IndexIssue.UNKNOWN.value)
            doc.index_status = "FAILED"
            doc.index_retry_at = None
            if isinstance(exc, AIServiceUnavailable):
                doc.index_retry_at = _next_attempt(doc.index_attempts)
            doc.error_message = error.message
            self.db.commit()
            logger.warning("文档 %s 索引失败 (%s)", document_id, type(exc).__name__)
            raise error from None
        self.db.commit()

        if keyword_only:
            return {"document_id": document_id, "chunk_count": count, "status": "PARTIAL",
                    "message": IndexIssue.KEYWORD_ONLY.value}

        # A crash after the SQL commit leaves a retryable job, including obsolete keys.
        synced = apply_projection(self.db, job_id, vector_store)
        if synced:
            try:
                from app.ai.health import mark_embedding_indexed
                mark_embedding_indexed(self.db)
            except Exception:
                logger.warning("embedding 指纹标记失败", exc_info=True)
        return {"document_id": document_id, "chunk_count": count, "status": "SUCCESS" if synced else "PARTIAL"}

    def _read_sections(self, doc: AIDocument) -> list[Section]:
        if (doc.scope, doc.student_id is None) not in {("GLOBAL", True), ("STUDENT", False)}:
            raise FileException(IndexIssue.FILE_MISSING.value)
        if doc.file_id is None:
            return [Section(title=t, content=c) for t, c in split_by_headings(clean_text(doc.content_text or ""))]
        file = self.db.get(SysFile, doc.file_id)
        if file is None or file.deleted_at is not None or not indexable_file(self.db, doc, file):
            raise FileException(IndexIssue.FILE_MISSING.value)
        try:
            path = str(storage.abs_path(file.storage_path))
            sections = parse_source_archive(path) if doc.document_type == "SOURCE_CODE" else parse_document(path)
        except SourceArchiveError as exc:
            raise FileException(str(exc)) from None
        except Exception:
            raise FileException(IndexIssue.FILE_UNREADABLE.value) from None
        preview = "\n\n".join(f"# {section.title}\n{section.content}" for section in sections)
        doc.content_text = preview.encode("utf-8")[:65000].decode("utf-8", errors="ignore")
        return sections

    def _replace_chunks(self, doc: AIDocument):
        chunks = split_sections(self._read_sections(doc))
        if not chunks:
            raise FileException(IndexIssue.NO_TEXT.value)
        keyword_only = False
        try:
            embedder = EmbeddingFactory.get()
            embeddings = []
            for start in range(0, len(chunks), 32):
                batch = chunks[start:start + 32]
                vectors = embedder.embed([chunk["content"] for chunk in batch])
                dimension = len(embeddings[0]) if embeddings else embedder.dim
                if not dimension or len(vectors) != len(batch) or any(len(v) != dimension for v in vectors):
                    raise ValueError("unexpected embedding shape")
                embeddings.extend(vectors)
        except Exception as exc:
            if self._can_use_keywords(doc, exc):
                # 整批丢弃上游响应。仅以校内原件生成文本片段，不能写入部分向量、测试向量或假成功。
                keyword_only = True
                embeddings = [None] * len(chunks)
            elif isinstance(exc, BusinessException) and exc.code == 50303:
                raise AIServiceUnavailable(public_index_error(exc.message), exc.code) from None
            else:
                raise AIServiceUnavailable(IndexIssue.EMBEDDING.value) from None

        old_ids = list(self.db.scalars(select(AIDocumentChunk.id).where(AIDocumentChunk.document_id == doc.id)))
        if keyword_only and old_ids:
            prior = self.db.scalars(select(AIDocumentChunk).where(AIDocumentChunk.document_id == doc.id)
                                    .order_by(AIDocumentChunk.chunk_index)).all()
            if len(prior) == len(chunks) and all(
                row.content == chunk["content"] and row.section_title == chunk["section_title"]
                and row.chunk_index == chunk["chunk_index"] and row.student_id == doc.student_id
                and row.scope == doc.scope and row.topic_id == doc.topic_id and row.document_type == doc.document_type
                for row, chunk in zip(prior, chunks)
            ):
                return [], len(chunks), True  # 等待服务恢复期间不反复重排已可查询的片段编号。
        for chunk, emb in zip(chunks, embeddings):
            metadata = {
                "document_id": doc.id, "student_id": doc.student_id, "topic_id": doc.topic_id,
                "scope": doc.scope, "document_type": doc.document_type,
                "section_title": chunk["section_title"], "content": chunk["content"],
            }
            row = AIDocumentChunk(**metadata, chunk_index=chunk["chunk_index"], token_count=chunk["token_count"],
                                  embedding=None if emb is None else vec_to_b64(emb))
            self.db.add(row)
        self.db.flush()
        if old_ids:
            self.db.execute(delete(AIDocumentChunk).where(AIDocumentChunk.id.in_(old_ids)))
        return old_ids, len(chunks), keyword_only

    def _can_use_keywords(self, doc, error) -> bool:
        from app.ai.runtime_config import resolve_ai_config

        if not settings.bm25_enabled or not isinstance(error, (BusinessException, OSError)):
            return False
        if not resolve_ai_config(self.db).embedding_enabled:
            return False
        # 重建失败时沿用原保存点回退机制，不以空向量覆盖已有的投影和向量副本。
        existing = self.db.scalar(select(AIDocumentChunk.id).where(
            AIDocumentChunk.document_id == doc.id,
            AIDocumentChunk.embedding.is_not(None) | AIDocumentChunk.vector_key.is_not(None)).limit(1))
        return existing is None

    def index_stage_reports(self, student_id: int) -> dict:
        """Synchronize current uploads and approved stage reports; failed documents remain retryable."""
        from app.models.business import GraduationCycle
        from app.shared.cycle import get_active_cycle

        cycle = get_active_cycle(self.db, student_id)
        cycle_id = cycle.id if cycle else None
        pending = []
        if cycle:
            self.db.get(GraduationCycle, cycle.id, with_for_update=True)
            for row in material_files(self.db, cycle) + approved_report_files(self.db, cycle):
                doc = self.db.scalar(select(AIDocument).where(
                    AIDocument.student_id == student_id, AIDocument.cycle_id == cycle_id,
                    AIDocument.file_id == row.id, AIDocument.document_type == row.material_type,
                ).order_by(AIDocument.id.desc()).limit(1).with_for_update())
                if doc is None:
                    doc = AIDocument(student_id=student_id, cycle_id=cycle_id, topic_id=cycle.topic_id,
                                     document_type=row.material_type, file_id=row.id, document_name=row.original_name,
                                     scope="STUDENT", index_status="WAITING", version=1)
                    self.db.add(doc)
                if doc.index_status in ("WAITING", "FAILED"):
                    pending.append(doc)

        for doc_type, (model, fields) in REPORTS.items():
            stmt = select(model).where(model.student_id == student_id, model.status == "APPROVED",
                                        model.cycle_id == cycle_id)
            report = self.db.scalar(stmt.order_by(model.id.desc()).limit(1))
            if report is None or report.file_id:
                continue
            content = report_text(report, fields)
            if not content:
                continue
            doc = self.db.scalar(select(AIDocument).where(
                AIDocument.student_id == student_id, AIDocument.cycle_id == cycle_id,
                AIDocument.document_type == doc_type, AIDocument.file_id.is_(None),
            ).order_by(AIDocument.id.desc()).limit(1).with_for_update())
            if doc is None:
                doc = AIDocument(student_id=student_id, cycle_id=cycle_id, topic_id=report.topic_id,
                                 document_type=doc_type, document_name=DOC_TYPE_CN[doc_type],
                                 scope="STUDENT", version=1)
                self.db.add(doc)
            elif doc.content_text == content and doc.index_status in ("SUCCESS", "PARTIAL", "PROCESSING"):
                continue
            elif doc.content_text != content:
                doc.version += 1
            doc.topic_id = report.topic_id
            doc.content_text = content
            doc.index_status = "WAITING"
            pending.append(doc)
        self.db.flush()
        ids = [doc.id for doc in pending]
        self.db.commit()
        from app.tasks.celery_app import CELERY_ENABLED
        from app.tasks.dispatcher import dispatch_index_task

        failed = []
        queued = []
        partial = []
        for doc_id in ids:
            try:
                result = dispatch_index_task(doc_id) if CELERY_ENABLED else self.index_document(doc_id)
                if result is None:
                    queued.append(doc_id)
                elif result["status"] == "PARTIAL":
                    partial.append(doc_id)
            except Exception:
                # The document retains its reason; a bad archive must not skip the remaining reports.
                failed.append(doc_id)
        return {"indexed": len(ids) - len(failed) - len(partial) - len(queued), "failed_document_ids": failed,
                "partial_document_ids": partial, "queued_document_ids": queued}

    def practice_documents(self, student_id: int) -> list[AIDocument]:
        return practice_documents(self.db, student_id)

    def retrieve_practice(self, query: str, student_id: int, document_types: list[str] | None = None,
                          top_k: int = 6, *, document_ids: list[int] | None = None) -> list[RetrievedChunk]:
        docs = {d.id: d for d in self.practice_documents(student_id)
                if (document_ids is None or d.id in document_ids)
                and (document_types is None or d.document_type in document_types)}
        if not docs:
            return []
        hits = HybridRetriever(self.db, document_ids=list(docs)).retrieve(query, student_id, document_types, top_k=top_k)
        for hit in hits:
            hit.extra["document_name"] = docs[hit.document_id].document_name
        return hits

    def practice_chunks(self, student_id: int, chunk_ids: list[int], *, historical: bool = False) -> list[RetrievedChunk]:
        if not chunk_ids:
            return []
        if historical:
            from app.models.business import GraduationCycle

            # A finished report may legitimately cite the same student's earlier cycle.
            cycle_ids = select(AIDocument.cycle_id).join(AIDocumentChunk).where(
                AIDocumentChunk.id.in_(chunk_ids), AIDocument.student_id == student_id,
                AIDocument.scope == "STUDENT", AIDocumentChunk.student_id == student_id, AIDocumentChunk.scope == "STUDENT")
            cycles = self.db.scalars(select(GraduationCycle).where(
                GraduationCycle.student_id == student_id, GraduationCycle.id.in_(cycle_ids)))
            docs = {d.id: d for cycle in cycles for d in cycle_documents(self.db, cycle)}
        else:
            docs = {d.id: d for d in self.practice_documents(student_id)}
        if not docs:
            return []
        rows = self.db.scalars(select(AIDocumentChunk).options(defer(AIDocumentChunk.embedding)).where(
            AIDocumentChunk.id.in_(chunk_ids), AIDocumentChunk.document_id.in_(list(docs)),
            AIDocumentChunk.scope == "STUDENT", student_scope_filter(student_id))).all()
        # 历史练习按当时保存的原件记录回查，不能更改已归档的来源。
        previews = ({c.id: search_preview(c.content) for c in rows} if historical
                    else readable_previews(self.db, rows, student_id))
        chunks = {c.id: RetrievedChunk(c.id, c.document_id, c.document_type, c.section_title, previews[c.id],
                                       score=0, source="citation", extra={"document_name": docs[c.document_id].document_name})
                  for c in rows if previews[c.id]}
        return [chunks[cid] for cid in chunk_ids if cid in chunks]

    # ---------- 检索 ----------

    def retrieve(self, query: str, student_id: int | None, document_types: list[str] | None = None,
                 top_k: int = 6, history: list[dict] | None = None) -> list[RetrievedChunk]:
        retriever = HybridRetriever(self.db, current_only=True)
        return retriever.retrieve(query, student_id, document_types, top_k=top_k,
                                  rewrite=bool(history), history=history)

    def build_context(self, chunks: list[RetrievedChunk]) -> str:
        if not chunks:
            return "(未检索到相关材料)"
        parts = []
        for i, c in enumerate(chunks, 1):
            label = f"{DOC_TYPE_CN.get(c.document_type, c.document_type)}·{c.section_title or '正文'}"
            parts.append(f"[{i}] {label}\n{c.content}")
        return "\n\n".join(parts)

    # ---------- 回答与用量记录 ----------

    def _write_usage_log(self, *, user_id: int | None, scene: str, model: str, input_tokens: int,
                         output_tokens: int, latency_ms: int, status: str) -> None:
        """写 AI 用量记录(D47): 由调用方在 finally 中调用, 异常与客户端断连都不能丢计费.

        兼容说明: ai_usage_log 目前没有 status 列(models 层不在本模块边界内), 存在该列时
        以 SUCCESS/FAILED 落库; 不存在时把状态写进日志, 便于计费侧按日志对账。
        """
        try:
            log = AIUsageLog(user_id=user_id, scene=scene, model=model,
                             input_tokens=input_tokens, output_tokens=output_tokens,
                             latency_ms=latency_ms)
            if "status" in AIUsageLog.__mapper__.columns:
                log.status = status
            self.db.add(log)
            self.db.commit()
            logger.info("AI usage 记录: scene=%s model=%s in=%d out=%d %dms status=%s",
                        scene, model, input_tokens, output_tokens, latency_ms, status)
        except Exception:  # noqa: BLE001 — 计费落库失败不得影响已出的回答
            try:
                self.db.rollback()
            except Exception:  # noqa: BLE001
                pass
            logger.exception("AI 用量记录写入失败(scene=%s status=%s)", scene, status)

    def answer_stream(self, query: str, student_id: int | None, history: list[dict] | None = None,
                      user_id: int | None = None, scene: str = "QA") -> Generator[dict, None, None]:
        """单轮问答与多步助手共用证据校验。模型中途失败时完全丢弃草稿。"""
        from app.ai.inference import internal_history, requests_external_retrieval
        from app.ai.prompts import resolve_system_prompt, untrusted_note
        from app.ai.rag.evidence import append_sources, direct_sources, document_source, render_source
        from app.ai.rag.grounding import ANSWER_CONTRACT, check_answer, confirm_documents

        started = datetime.now()
        model_name = "internal"
        sources, llm = [], None
        status, full_text, prompt, system = "FAILED", "", "", ""
        try:
            history = internal_history(history)
            direct = [] if requests_external_retrieval(query) else direct_sources(self.db, query, student_id, user_id=user_id)
            if direct is not None:
                append_sources(sources, direct)
            else:
                chunks = self.retrieve(query, student_id, top_k=6, history=history)
                append_sources(sources, (document_source(c) for c in chunks))
            yield {"event": "meta", "data": {"sources": [], "grounding": True}}
            draft = ""
            if sources and direct is None:
                context = "\n\n".join(render_source(s) for s in sources)
                system = resolve_system_prompt(self.db, "RAG_ANSWER")
                prompt = (f"{untrusted_note()}\n【检索上下文】\n{context}\n\n"
                          f"【用户问题】{query}\n{ANSWER_CONTRACT}")
                try:
                    llm = LLMFactory.get()
                    model_name = llm.name
                    draft = "".join(llm.stream(system, prompt, history))
                except Exception:
                    logger.warning("单轮生成未完成，改用校内原文")
                    llm = None
            yield {"event": "step", "data": {"index": 1, "kind": "verify", "thought": "正在逐句核对原文与数据"}}
            answer = check_answer(query, draft, sources, llm=llm)
            answer = confirm_documents(self.db, student_id, answer)
            full_text = answer.text
            status = "DEGRADED" if answer.citations["rejected"] or (sources and direct is None and llm is None) else "SUCCESS"
            yield from answer.events()
        except GeneratorExit:
            status = "CANCELLED"
            raise
        except Exception:
            logger.exception("校内资料问答失败")
            status = "FAILED"
            yield {"event": "error", "data": {"message": "校内资料暂时无法核对，请稍后重试"}}
        finally:
            self._write_usage_log(user_id=user_id, scene=scene, model=model_name, input_tokens=len(system) + len(prompt),
                                  output_tokens=len(full_text), latency_ms=int((datetime.now() - started).total_seconds() * 1000),
                                  status=status)
        yield {"event": "done", "data": {"length": len(full_text), "status": status, "degraded": status == "DEGRADED"}}

    def _regenerate_for_citations(self, query: str, runner, invalid: list[int],
                                  history: list[dict] | None) -> str:
        """引用越界后重生成一次: 把"引用了不存在的来源"作为追加约束再问一遍."""
        from app.ai.prompts import resolve_system_prompt
        from app.ai.rag.grounding import ANSWER_CONTRACT

        system = (
            resolve_system_prompt(self.db, "AGENT_CITATION_CHECK").rstrip()
            + "\n\n"
            + resolve_system_prompt(self.db, "RAG_ANSWER") + "\n" + ANSWER_CONTRACT
        )
        bad = ", ".join(f"[{n}]" for n in invalid)
        user = (
            runner.answer_user_prompt()
            + f"\n\n【上一次回答的引用错误】你引用了不存在的来源: {bad}; "
              f"本次只允许引用 [1]..[{max(1, len(runner.sources))}] 之间真实存在的编号, "
              f"不得保留错误编号。"
        )
        try:
            return "".join(runner.llm.stream(system, user, history))
        except Exception:
            logger.warning("引用重试失败，原草稿仍须通过逐句核验")
            return runner.answer_text

    def answer_agent_stream(self, query: str, student_id: int | None,
                            history: list[dict] | None = None, user_id: int | None = None,
                            scene: str = "QA") -> Generator[dict, None, None]:
        """兼容学生旧入口，所有多步问答走同一执行和核验流程。"""
        from app.ai.agent.super_agent import SuperAgentOrchestrator
        from app.core.permissions import CurrentUser

        actor = CurrentUser(id=user_id, username="", real_name="", role="STUDENT", profile_id=student_id)
        yield from SuperAgentOrchestrator(self.db).stream(query, user=actor, history=history, scene=scene, show_route=False)
