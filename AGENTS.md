# 仓库约定

## 提交纪律（强制）

- **每完成一次改动就提交**，不要在工作区积压多个批次。一次改动 = 一个可独立回退的 commit。
- **不留本地备份或回退镜像**：不产生 `.bak` / `.orig` / `.rej` / `*_old` / `*.copy` / `备份目录`。
  需要回退时用 `git revert` / `git checkout -- <path>`，回退能力由版本库提供，不由手抄文件提供。
- 临时调试脚本放 `/tmp`，不要落在仓库里。
- commit message 用中文，说明"改了什么 + 为什么"，不写"update"/"fix bug"。

## 建表纪律

- 建表只走 Alembic：`cd backend && .venv/bin/python -m alembic upgrade head`。
- `AUTO_CREATE_TABLES=true` 仅限本地临时库，会在启动时打 warning。
- 改模型必须配套迁移：`alembic revision --autogenerate -m "..."` 后再手工核对。

## 关键不变量（改业务代码前必读）

1. **状态只能经 `app/shared/state_machine.transition()` 变更**。业务层不得直接给 `status` 赋值；
   需要新动作就扩 `_RULES`，不要绕过。
2. **学生是否毕业只读 `app/shared/progress.py` 的 `ProgressService.compute()`**。正式成绩只读
   `DefenseResult.score`，按 `app/shared/cycle.py` 的 `latest_final_result()` 取最新终期结论再核对发布状态。
   学生的当前流程只读 `get_active_cycle()`，学校生效学年使用同模块的 `academic_year_for()`。不得另立口径。
3. 列表接口一律"先过滤后分页"：用 `app/shared/query.paginate()`，keyword/日期条件下推 SQL。
4. `ReviewRecord.student_id` 为 NOT NULL，无学生维度的实体走 `operation_log`。
5. **上传口径只经 `app/shared/upload_policy.py` + `app/shared/storage.py`**：扩展名白名单、
   单文件上限、日配额、业务归属全部单源；前端 `accept` 由 `GET /files/upload-policy` 生成，
   不得在前端或某个 router 里另写扩展名清单 / 默认上限。新增上传入口必须复用
   `read_upload(file, max_upload_size_mb(db))` + `ensure_daily_quota()`，且**先校验后迁移状态**。

6. **状态机的副作用列(`archived_at` / `reviewed_at` / `publish_time` 等)改完必须落库**，`transition()` 已在 `_apply_effects` 后 `db.flush()`；新增副作用不要只改内存对象——任何 `expire_all()` / refresh 都会丢弃它，归档率与时间轴会谎报。
7. **AI 配置只有一个来源：数据库**。供应商行在 `ai_provider` 表，能力绑定见 `app/ai/providers.py` 的 `SLOT_KEYS`。
   `chat`、`embedding`、`rerank`、`speech` 和 `transcription` 各用 `ai_<能力>_provider_id` 与
   `ai_<能力>_model`。唯一解析入口是 `app/ai/runtime_config.py` 的 `resolve_ai_config()`，能力实例
   只经 `LLMFactory`、`EmbeddingFactory`、`get_reranker()` 或 `SpeechFactory` 获取。**不要再引入任何 `LLM_*` / `EMBEDDING_*` / `OLLAMA_*` 环境变量**：
   唯一的环境开关是 `AI_TEST_MODE`（mock/hash 测试替身，`APP_ENV=prod` 启动即失败）。
   改配置写库后必须调 `invalidate_ai_config()`。密钥**只写不读**：`view_of()` 只回 `has_key`/`key_hint`，
   明文只经 `app/ai/crypto.encrypt_api_key()` 落库、只在构造客户端时 `decrypt_api_key()`。
   新增 AI 能力也走"供应商 + 绑定键"，不要开新的配置输入框。
8. **探测回环地址必须直连**（`app/ai/net.py`，`trust_env=False`）——系统代理会把"本地服务没起来"
   伪装成网关 502；**辅助动作**（索引、通知、指纹标记）失败只降级 + 记录，不 rollback 主事务
   （`seed.py` 曾因演示论文索引失败把整个种子数据流程打死）。
9. **迁移把列收紧成 NOT NULL 时，必须同步修正全部 ORM 构造点**(`seed.py`、router、测试辅助)，并为关键表加 AST 守卫测试(参见 `backend/tests/test_archive_owner_columns.py`)。原因：测试库按 ORM `create_all` 建表(可空)，单测会全绿而真库 INSERT 直接炸。

## 四套验收（提交前全绿）

命令按[运行与验收手册](docs/verification.md)分环境执行。以下每个代码块均从仓库根目录开始。

1. **后端全量单测**。按 CI 设置独立的 `TEST_POSTGRES_URL`，确保并发与恢复用例实际执行。单测使用独立配置，避免与其他测试共享 Redis 缓存。

```bash
cd backend && .venv/bin/python -m unittest discover -s tests
```

2. **真库 HTTP 冒烟**。仅使用可销毁的独立 PostgreSQL、Redis Search 和上传目录。全新环境按[空库步骤](docs/verification.md#隔离演示与冒烟)运行。复用一次性验收库时，先停止该环境的 API 和任务进程，确认测试目标，再按以下顺序重置。重置会清空当前 Redis 库并重建业务表。请在终端显式导出下列连接与路径变量，核对该实例只用于本次验收，避免误用日常 `.env` 中的默认连接。

```bash
# 先在终端配置专用测试环境并核对后端实际数据库、Redis 实例和上传目录。
cd backend &&
test "$APP_ENV" = test && test -z "$ALEMBIC_DATABASE_URL" &&
test -n "$POSTGRES_HOST" && test -n "$POSTGRES_PORT" && test -n "$POSTGRES_DB" &&
test -n "$REDIS_HOST" && test -n "$REDIS_PORT" && test -n "$REDIS_DB" && test -n "$UPLOAD_DIR" &&
export AI_TEST_MODE=mock CELERY_ENABLED=false &&
.venv/bin/python -m alembic upgrade head &&
.venv/bin/python -c 'from app.db.redis import redis_client; redis_client.flushdb()' &&
.venv/bin/python seed.py --force &&
.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 18080
```

```bash
# 另开终端，在新种子上立即运行一次。冒烟会修改数据，不能直接重复执行。
cd backend && test "$APP_ENV" = test && AI_TEST_MODE=mock CELERY_ENABLED=false \
  SMOKE_BASE_URL=http://127.0.0.1:18080/api/v1 .venv/bin/python smoke_test.py
```

演示论文索引由种子同步写入，顺序不能交换。API、种子和冒烟使用相同的隔离配置与显式替身。真实模型验收关闭替身，在管理端绑定供应商。生产环境禁止开启替身。

3. **前端构建**。安装依赖后执行 `cd frontend && npm run build`。
4. **前端契约与 401 恢复**。执行 `cd frontend && npm run check:contract && npm run verify:401`。

[CI](.github/workflows/ci.yml) 另含 Ruff、离线语音、自动提示、流程导航、教师提醒、录音和环境提醒检查。真库冒烟独立执行。
