# 运行与验收手册

已有部署出现故障时，先查[服务与队列](#服务与队列)和[常见现象](#常见现象)。要复现业务流程或验证改动，请另建一次性环境。**演示初始化和冒烟测试会写入数据，不能指向正在使用的站点。**

## 服务与队列

后端命令从 `backend/` 执行，前端命令从 `frontend/` 执行。下例使用 Python 3.12 和 Node.js 22。安装依赖和首次配置见 [README](../README.md#本地开发)。

| 进程或资源 | 如何检查 |
| --- | --- |
| API | 对实际入口请求 `GET /api/v1/health`，分别检查 `db`、`redis` 和 `ai`。登录后通过 `GET /api/v1/health/ai` 或管理员的「AI 服务」核对能力探测 |
| PostgreSQL | 在同一套后端配置下比较 `.venv/bin/python -m alembic current` 与 `.venv/bin/python -m alembic heads`。先排除 `ALEMBIC_DATABASE_URL` 指向别库的情况 |
| Redis Search | 在对应实例和数据库上执行 `PING`。已有索引时执行 `FT.INFO idx:graduation_chunks`，核对文档数量、维度与索引错误。刚创建的空环境可能尚未建索引 |
| 文件 | 核对 API 与 Worker 实际访问同一个 `UPLOAD_DIR`。相对路径按 `backend/` 解析。通过有权限的账号下载一份材料，核对内容与文件名 |
| 前端 | 发布 `npm run build` 生成的整个 `dist/`。深层路由刷新应回到 `index.html`，`/api/` 转发到实际后端并关闭 SSE 代理缓冲。检查 `practice-audio`、`practice-voice`、`practice-detector` 资源能加载。打开一份 Word，确认 Office 预览所需的异步脚本和 Worker 来自本站，返回的是脚本而非首页 HTML |
| 语音 | 从**业务后端所在环境**访问供应商模型清单。按[语音服务说明](../services/practice_voice/README.md)分别实测朗读与转写，再测浏览器设备 |

### 读懂健康检查

[`GET /api/v1/health`](../backend/app/main.py) 返回裸 JSON。先看 `db` 和 `redis`，再看 `ai.llm.status` 和 `ai.embedding.status`。数据库连接失败时返回 HTTP 503 和 `status=down`。数据库正常时，即使 Redis 不可用也可能收到 HTTP 200。

| 顶层 `status` | 数据库正常时的含义 |
| --- | --- |
| `ok` | 会话与向量均启用且已配置。这里没有验证推理或 Redis Search |
| `not_configured` | 两项都报告尚未配置 |
| `degraded` | 其他组合，包括只配置一项、关闭 AI 或启用离线测试替身 |

例如用 `AI_TEST_MODE=mock` 验收时，两个子项都显示 `disabled`，顶层为 `degraded`。检查真实服务时，登录后请求 [`GET /api/v1/health/ai`](../backend/app/ai/health.py)，查看会话、向量、精排、向量库和 Ollama 探测结果。该接口可复用 60 秒内的结果，主动探测可能调用已绑定的供应商。学生端语音能力另查 `GET /api/v1/ai/defense/speech-capabilities`，并按[语音检查步骤](../services/practice_voice/README.md#检查模型)验证实际音频。

### 后台工作进程

API、Worker 和 Beat 应使用相同的数据库、上传目录、应用密钥和 Redis 设置。在进程环境中显式设置 `CELERY_ENABLED=true`，该开关由 [Celery 模块](../backend/app/tasks/celery_app.py) 直接从进程环境读取。`REDIS_DB` 为业务库号，消息代理和任务结果分别使用其后两个库号。三者均需可用。

以下为**独立验收环境**的启动示例，每条常驻命令分别在一个终端运行。已有服务先检查进程管理器，避免重复启动 Beat。用虚拟环境的 Python 运行模块，可避免命令脚本残留旧项目路径。

```bash
CELERY_ENABLED=true .venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
CELERY_ENABLED=true .venv/bin/python -m celery -A app.tasks.celery_app.celery_app worker -Q index,reports,maintenance --loglevel=info --concurrency=2
CELERY_ENABLED=true .venv/bin/python -m celery -A app.tasks.celery_app.celery_app beat --loglevel=info --schedule=/tmp/thesis-test-celerybeat-schedule
```

| 队列 | 工作 | 如何确认已经处理 |
| --- | --- | --- |
| `index` | 文档解析、生成向量、投影到 Redis、清理旧键 | 查看文档状态、实际片段和检索结果。`PARTIAL` 需核对补建任务 |
| `reports` | 逐轮评阅、生成练习报告 | 查看结束会话的 `report_status` 是否从 `pending` 到 `ready`，失败时查看 `failed` 和重试入口 |
| `maintenance` | 补发到期索引和报告任务、逾期风险扫描、孤儿文件清理 | 对照 Beat 调度、Worker 接收日志和任务处理后的业务记录 |

Beat 按上海时区调度，每 5 秒检查待处理报告，每 15 秒检查索引重试和向量补建。每天 01:00 扫描逾期风险，02:30 执行[孤儿文件清理](../backend/app/tasks/file_gc.py)。自动清理会实际删除超过保留期、没有业务类型且无引用的候选文件，默认保留 7 天。管理员可先用 `POST /api/v1/admin/files/gc?dry_run=true` 查看候选统计。

未启用 Celery 时，[索引分发器](../backend/app/tasks/dispatcher.py)可在当前进程处理索引。[现场练习报告](../backend/app/tasks/practice_reports.py)另有待处理记录和消费流程，验证异步报告时应启用队列。生产编排示例把三类队列分给独立 Worker 和一个 Beat，具体进程数以实际部署为准。

## 单元测试与前端回归

[GitHub CI](../.github/workflows/ci.yml) 的后端单测使用独立 PostgreSQL 测试库，不依赖运行中的 Redis。单测里的多个业务夹具使用不同数据库，若共享 Redis，系统配置缓存可能跨用例残留。单测和真库冒烟分别运行。

1. 准备一套测试用的后端配置。使用独立 `backend/.env` 中的测试密钥。不要在单测进程中导出 `SECRET_KEY`，缺失密钥测试需要观察未配置环境。
2. 将 `TEST_POSTGRES_URL` 指向专用空库，使用 `postgresql+psycopg://` 格式。测试账号需可在该库创建和删除独立 schema。未设置此变量时会跳过相应并发和恢复测试。
3. 下例在子进程中把常规数据库和 Redis 连接指向本机未监听端口，避免读取日常环境。并发用例通过 `TEST_POSTGRES_URL` 单独连接。Ruff 是开发检查工具，CI 单独安装。

```bash
# 从仓库根目录执行
(
  cd backend || exit 1
  unset SECRET_KEY ALEMBIC_DATABASE_URL
  export APP_ENV=test PYTHONDONTWRITEBYTECODE=1 CELERY_ENABLED=false AI_TEST_MODE=
  export REDIS_HOST=127.0.0.1 REDIS_PORT=1 POSTGRES_HOST=127.0.0.1 POSTGRES_PORT=1
  ruff check . &&
  .venv/bin/python -m unittest discover -s tests &&
  .venv/bin/python -m unittest discover -s ../services/practice_voice -p test_voice.py
)
```

```bash
# 从仓库根目录执行，先按锁文件安装前端依赖
(
  cd frontend || exit 1
  npm run build &&
  npm run check:contract &&
  npm run verify:401 &&
  node scripts/verify-auto-suggestion.mjs &&
  node scripts/verify-workflow-navigation.mjs &&
  node scripts/verify-teacher-progress-reminder.mjs &&
  node scripts/verify-practice-recorder.mjs &&
  node scripts/verify-practice-reminders.mjs &&
  node scripts/verify-admin-progress-csv.mjs
)
```

构建含 Vue 类型检查。契约脚本对照前端调用、后端路由和响应形状，动态拼接的路径仍需人工核对。[文件下载](../frontend/src/components/FileDownload.vue)会在普通文件与归档文件之间切换，[答辩音频](../frontend/src/components/PracticeMedia.vue)按会话编号和轮次拼接朗读与转写地址，见[接口速查](project-design.md#接口速查)。

在 `frontend/` 设置 `CHROMIUM_BINARY` 指向本机 Chrome 或 Chromium，再运行以下浏览器检查。

- `node scripts/verify-login-browser.mjs` 使用隔离的 Vite 缓存和本地接口替身，检查根路径打开空登录表单、账号帮助、手机布局、受保护链接跳转、记住账号与初始密码改密。
- 完成构建后运行 `node scripts/verify-live-defense-browser.mjs`。脚本使用合成设备、测试账号和本地 HTTP 替身，运行时保持 `dist/` 内容不变。再用 `PRACTICE_CONTROLS=1 node scripts/verify-live-defense-browser.mjs` 检查题目字幕、暂停恢复与主动结束回答。其他语音场景见[脚本说明](../frontend/scripts/verify-live-defense-browser.mjs)。

### 文件上传与浏览器预览

从 `frontend/` 运行下列命令。将浏览器路径替换为本机已安装的 Chromium 或 Chrome。默认从 `../backend/.venv/bin/python` 读取后端依赖，也可用 `PYTHON_BINARY` 指定解释器。

```bash
CHROMIUM_BINARY=/path/to/chromium npm run verify:office
node node_modules/playwright-core/cli.js install webkit
npm run verify:office -- --webkit
```

GitHub CI 在前端作业中使用 Chrome 和 WebKit 执行同一套[浏览器脚本](../frontend/scripts/verify-office-browser.mjs)。脚本在内存生成 Word 和演示文稿，通过本地 Vite 验证中文标点压缩、连字符单词、按字符缩进、文档网格行距和组合图的框线与箭头。混排样本覆盖新旧东亚换行设置、中文子段字号、粗体、显式字距、自动空格与连续引号。固定网格样本分别检查列宽、最小行高、固定行高和空白签字行。另用 26 行单格长表检查各页行数、文字顺序和续页上下框线，并覆盖日期栏、跨页合并表头、空白签字格、末页空段、图片、外链隔离、缩放、窄屏、翻页和损坏文件后的恢复。滚轮会逐页滚到第 7 页再滚回首页，核对工具栏页码和正文位置，同时保持预览沙箱禁用脚本。macOS 若有 `textutil`，还会生成旧版 DOC 检查连续阅读。此脚本无需业务账号，文件归属、提交和退回另用真实 API 核对。

1. 导师上传任务书。签收前撤回换件，核实学生在未下发时无法打开，重新下发后可以预览和签收。
2. 学生上传周报，刷新后继续提交。检查导师批阅前后指导次数，批阅前不得计次。
3. 学生上传开题报告。先检查导师无法打开草稿，再提交、退回，用同名文件重交。逐版下载并核对摘要。继续检查中期和终期的时间限制和前置条件。
4. 分别用学生、导师、管理员和其他账号测试 `/preview`、`/inline`、`/download` 和归档 ZIP，检查直接访问旧地址时仍验证权限。排版核对见[显示效果](import-export.md#核对显示效果)。

## 隔离演示与冒烟

[冒烟脚本](../backend/smoke_test.py)会创建和修改业务数据。为每次验收准备独立空 PostgreSQL 库、独立空 Redis Search 实例和临时上传目录。API、迁移、种子和冒烟使用同一组配置。不要把生产库、已有站点、共享 Redis 或日常上传目录用于这些步骤。

在两个终端的 `backend/` 目录设置相同的 `POSTGRES_*`、`REDIS_*`、`UPLOAD_DIR` 和测试密钥。下面使用本机端口 18080。显式将 `APP_ENV` 设为 `test`，清除遗留的迁移地址。`AI_TEST_MODE=mock` 只验证业务流程与接口，不能据此评判模型质量。

冒烟会连续模拟多轮答辩。在一次性测试环境中沿用 [`.env.example`](../backend/.env.example) 的每分钟 30 次 AI 调用额度。未设置时的默认值 10 可能在第 4 轮返回 HTTP 429。已有站点保留自身限流设置。

**终端一**在新建的空环境执行迁移，确认目标库中没有用户和 Redis 键后装入种子，再启动 API。

```bash
set -e
unset ALEMBIC_DATABASE_URL
export APP_ENV=test AI_TEST_MODE=mock CELERY_ENABLED=false AI_RATE_LIMIT_PER_MINUTE=30
.venv/bin/python -m alembic upgrade head
.venv/bin/python - <<'PY'
from sqlalchemy import text
from app.db.redis import redis_client
from app.db.session import engine

with engine.connect() as conn:
    if conn.scalar(text("SELECT count(*) FROM sys_user")) or redis_client.dbsize():
        raise SystemExit("请改用新的专用空库和空 Redis 实例")
PY
.venv/bin/python seed.py
.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 18080
```

**终端二**等服务就绪后直接运行一次冒烟。不要先登录修改演示数据。

```bash
unset ALEMBIC_DATABASE_URL
export APP_ENV=test AI_TEST_MODE=mock CELERY_ENABLED=false
export SMOKE_BASE_URL=http://127.0.0.1:18080/api/v1
curl --fail --silent --show-error "$SMOKE_BASE_URL/health" &&
.venv/bin/python smoke_test.py
```

若要复用可销毁的专用测试环境，须先停止测试 API 和后台任务，确认连接、上传目录和 Redis 实例后再按[仓库验收约定](../AGENTS.md)重置。`seed.py --force` 会删除并重建业务表。**清空测试 Redis 必须在装入种子前完成**，种子会同步写入演示论文索引。测试结束后只回收本次验收创建的资源。

### 演示账号

下表来自 [seed.py](../backend/seed.py)，描述刚完成初始化时的状态。演示学年固定为 `2025-2026`，选题窗口等时间相对初始化时刻设置。脚本默认发现登录名 `admin` 就跳过，无法靠这个判断验收库是否干净。人工演示另开一套新种子，避免和非幂等冒烟互相影响。

演示论文保留了早期设计描述，供[评测题集](../backend/eval_datasets/demo_thesis.json)引用。判断现有技术栈和可用入口请查[实现说明](project-design.md)。业务种子提交后才尝试索引，索引失败时仍会看到账号清单。请登录「知识准备」核对材料，必要时为单份文档选择「重建索引」，批量同步则用「同步并索引本期材料」。

| 账号 | 演示密码 | 可观察的流程 |
| --- | --- | --- |
| `admin` | `admin123` | 学年、排期、成绩复核和归档 |
| `teacher01`、`teacher02` | `123456` | 指导及评委分工 |
| `20230001` | `123456` | 终期正式成绩 87 分，已发布通过且成果已归档。历史材料评分 88 分不能用于正式成绩或推优判断 |
| `20230002` 至 `20230004` | `123456` | 已选题，其中 03、04 已排入中期场次 |
| `20230005` | `123456` | 选题待审核 |
| `20230006`、`20230007` | `123456` | 从选题开始办理 |

### 检索实验

演示论文已成功索引后，在 `backend/` 执行以下命令。输入是 [24 题标注集](../backend/eval_datasets/demo_thesis.json)，默认比较向量、关键词和混合检索，输出 Recall@K、MRR、命中率和平均延迟。`--save` 生成的是本次实验报告，应与题集分开保存。

```bash
report_dir="$(mktemp -d)"
AI_TEST_MODE=mock .venv/bin/python rag_experiment.py --save "$report_dir/report.json"
```

加 `--audit-citations` 可同时对照标注，分别检查是否漏引及是否多引。该模式不调用对话模型。使用 `mock` 只能验收流程，语义检索需要真实的向量模型。题集、跨章节测试、五类学校规范和三角色检查见[校内问答与排版检查](knowledge-verification.md)。

`--with-answers` 另做回答与裁判实验，需要关闭测试替身并配置真实会话和向量模型。向量模型改变后，先对测试材料重新索引。整届数据隔离和负载复测使用[另一套空环境](cohort-load-test.md#环境与复测)。

## 常见现象

| 现象 | 先查什么 |
| --- | --- |
| 登录正常，AI 功能不可用 | 核对全局开关、供应商启用状态、相应能力的模型绑定和调用日志。`mock` 替代会话和向量，`hash` 只替代向量，两种模式在生产环境均禁止 |
| 上传成功，练习仍不可用 | 在「知识准备」查看索引和失败原因。对照 `practice_state` 与 `practice_eligible`，核对当前学年、课题、原件和可用片段 |
| 材料显示向量待补建 | 核对 `index`、Beat、Redis Search 和向量维度。若仅 Redis 索引丢失，按[补建步骤](postgresql-migration.md#恢复检索索引)处理 |
| 练习结束后报告一直等待 | 查 `reports` 消费者、`maintenance` 补发和模型配置。报告进入 `failed` 后可由学生重试 |
| 已交材料仍显示 90% | 核对最新终期正式结论是否发布通过、当前归档是否获批，检查是否有撤回或复核 |
| 页面提示记录已更新 | 重新读取详情，对照本地草稿和新版本。保留原评语，核对后再提交 |

## 2026-12-23 Word 原件排版核对

在同一台 Mac 上以 WPS 打印版式为对照，分别用 Chromium 和 WebKit 直接预览 DOCX。按段落将对照页识别结果与原文对齐，人工核对识别不清的标点、连续破折号和签字线。忽略排版空白后逐行比对起止字符和页码。两种浏览器均在设备像素比 1、1.25、1.5、2 和 3 下复查。

| 样本 | WPS 页数 | 每页纳入比对的行数 | 两种浏览器的结果 |
| --- | --- | --- | --- |
| 开题报告 | 7 | 38、37、30、39、18、23、35 | 220 行和分页一致 |
| 表格开题报告，旧版东亚换行设置 | 6 | 20、30、30、30、30、22 | 162 行和分页一致 |
| 表格开题报告，中英文混排 | 7 | 20、29、30、29、29、29、19 | 185 行和分页一致 |
| 已填写的指导日志 | 1 | 两处指导内容各 8 行 | 16 行一致 |
| 从页面下载的周报模板 | 1 | 两组空白四行表格 | 表头、列宽和填写区域已核对 |

三份报告合计 20 页、567 行。表格报告的抬头及表头另按字段核对，每份 35 个单行片段，包含学号、专业和班级的分行。页脚、图内文字和签名图片不计入行数。另查两份任务书的页数与各页文字，仍分别为 3 页和 4 页。

同轮验收使用独立的 PostgreSQL、Redis Search 和上传目录。后端 Ruff、844 项单元测试、4 项离线语音测试、605 项冒烟检查均通过。冒烟检查使用 `AI_TEST_MODE=mock`。前端构建、300 处调用与 33 条响应形状断言、62 条会话恢复断言和两种浏览器的原件回归通过。还用真实 HTTP 接口核对了师生下载周报模板、切换学校名称、上传与替换、原件字节一致性、提交、批阅和记录表导出。

这组结果只覆盖所测文件和环境。替代字体的字形、抗锯齿和边框取整仍有细微差异。对照页只用于本地验收，项目预览直接读取原件。自动化回归使用合成文档，仓库不存个人样本或对照图。

## 2026-12-22 隔离验收记录

### 原件上传与预览回归

使用独立 PostgreSQL、Redis Search、上传目录和真实 HTTP 接口，AI 使用 `AI_TEST_MODE=mock`。后端 Ruff、842 项单测、4 项离线语音测试和 598 项冒烟检查通过。前端构建、299 处静态路由调用、33 条响应断言和 62 条会话断言通过。6 处动态调用另行核对文件下载、预览、原件流、朗读和转写。空库升级至 `0027_task_and_weekly`，并核对新增迁移的降级和重升。

- 浏览器核对了导师下发、学生签收、周报草稿恢复与批阅计次、开题退回同名换件、历史原件、管理端复核、中期提交和终期截止拦截。
- 对一份 7 页开题报告，在同一台 Mac 上逐页核对 WPS 打印版式、Chromium 和 WebKit。将 WPS 的识别结果与原文按段对齐，去除排版空白后，标题、正文与参考文献共 220 行，各页分别为 38、37、30、39、18、23、35 行。两个浏览器的各行结束位置和分页位置均与对照一致。页脚和图内文字不计入行数，另核对了 7 个页码及两张组合图的 60 条连线、13 个箭头。此结果仅适用于该样本和本机字体环境。
- 本地使用 6 份 DOCX、2 份 PPTX 和 3 份 PDF 核对原件。6 份 DOCX 在本机 WPS 和浏览器的页数逐份相符，共 28 页。两份任务书分别为 4 页和 3 页，三份报告分别为 6 页、7 页和 7 页，指导记录为 1 页。按原单元格合并跨页标题、去掉排版空白后核对正文，未发现漏字。字形与部分换行仍有差异，页数一致不等于不同设备逐像素一致。两份 PPTX 共 53 页，另用合成 DOC 验证旧格式。真实样本未纳入仓库。

### 同日较早的综合验收

下表保留原件上传改造前的验收数据。本次使用本机临时 PostgreSQL 16.16、Redis 7.4.7 与 Search、独立上传目录、Python 3.12.14 和 Node.js 26.13.0。CI 的 Node.js 版本为 22。业务冒烟使用真实 HTTP 服务，模型使用 `AI_TEST_MODE=mock`。浏览器回归单独使用合成摄像头、麦克风及本机 HTTP 替身。

| 项目 | 本次结果 |
| --- | --- |
| 后端 | Ruff 通过。827 项单测和 4 项离线语音测试通过，启用了独立 PostgreSQL 并发与恢复用例 |
| 业务冒烟 | 空库初始化与重置后各执行一轮，每轮通过 533 项。24 题检索实验完成向量、关键词和混合三组检索，向量模式为 Redis |
| 前端 | 构建通过。303 处静态调用匹配注册路由，33 条响应断言和 62 条会话恢复断言通过。另核对 3 处动态调用的下载、朗读和转写路径 |
| 浏览器 | 默认流程、8 种语音切换与离场场景、4 种播放异常与离场场景通过。覆盖报告等待、失败、重试和设备释放 |
| 队列 | 单进程 Worker 和 Beat 处理 4 份文档的向量补建。PostgreSQL 与 Redis 各有 20 个片段，待补建作业归零 |
| 小规模材料隔离 | 6 名学生分别上传同名报告和源码，共 12 份文档、252 个片段。生成 9 道题，3 场现场模拟答辩共评阅 12 轮，其中 3 轮追问。另用无模型绑定的库副本和空 Redis 逐条核对 252 个恢复向量 |
| 数据恢复 | 使用演示数据运行备份与恢复示例，62 张表、112 行记录、59 个序列和 1 个上传文件全部匹配，无失效文件引用 |
| [师生导入](import-export.md#批量导入师生) | 通过 HTTP 下载两种模板，核对活动工作表、5 MiB 和 1,000 行限制、合格与重复行混合导入、班级留空及改密后旧令牌失效 |
| [开题模板](import-export.md#下载开题报告模板) | 检查登录限制和学生、教师、管理员三端下载。在独立测试库修改学校名称，重新下载并解包核对抬头、七个一级标题、无正文与无表格。中期和终期页不展示此入口 |
| [周报模板](import-export.md#下载周报模板) | 以未选题学生、已有周报的学生和导师身份下载。核对校名、两组四行空表、文件属性不含个人信息。填写后上传并只读预览，核对草稿、提交、批阅和导出记录表仍可用。匿名访问应返回 401 |
| [导出与归档](import-export.md#下载并核对归档包) | 读取生成的 Word、Excel、CSV 和 ZIP。核对待批周报与已确认次数、正式成绩 87 分和未汇总席位。用管理员、导师、评委、本人和另一名学生验证私有、题录、全文和撤回授权后的下载权限，逐项核对包内文件摘要 |

这次小样本用于核实操作步骤，历史 2,000 人压测数据保留在[原报告](cohort-load-test.md)。本次未接入现有站点、真实模型和实体音视频设备，也未执行旧 MySQL 跨库切换。
