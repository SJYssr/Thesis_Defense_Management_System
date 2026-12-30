# 智能毕业设计管理系统

学生从选题、任务书和过程材料一路办理到正式答辩与归档。教师指导学生、批阅材料，受指派后担任评委。教务管理员负责排期、成绩复核发布、归档和推优。系统提供基于本人材料的问答与视频模拟答辩，练习结果不计入正式成绩。

已有站点可直接按[三角色操作与验收](docs/three-role-workflow.md)办理业务。排查退回、迟交、旧窗口冲突时看[流程说明](docs/workflow.md)。**日常使用已有站点无需重新部署、初始化账号或装入演示数据。**

| 我想做什么 | 从这里开始 |
| --- | --- |
| 了解项目范围、进度和后续验收工作 | [路线图](roadmap.md) |
| 上传、预览和重交报告，核对签收或批阅 | [原件上传与预览](docs/import-export.md#上传与预览原件) |
| 批量导入师生、导出成绩和 Word 表格、检查归档 ZIP | [导入导出操作手册](docs/import-export.md) |
| 录入学校排版规范、检查原件、核对问答出处 | [校内问答与排版检查](docs/knowledge-verification.md) · [问题意图微调](docs/question-analysis.md) |
| 核查流程状态、数据表、权限和接口 | [系统设计与实现](docs/project-design.md) |
| 配置中文朗读、语音转写，检查练习报告 | [语音服务与学生端验收](services/practice_voice/README.md) |
| 在隔离环境跑回归、验证索引与评测 | [开发与验收手册](docs/verification.md) · [仓库约定](AGENTS.md) · [本地验收记录](docs/verification.md#2026-12-22-隔离验收记录) |
| 迁入旧库、备份或恢复文件与数据库 | [PostgreSQL 迁移与恢复](docs/postgresql-migration.md) |
| 查阅历史测试结果及复现条件 | [全项目审查](docs/project-audit-2026-12-03.md) · [两千名学生压测](docs/cohort-load-test.md) |

## 业务怎样交接

| 阶段 | 学生 | 教师与评委 | 管理员 |
| --- | --- | --- | --- |
| 选题 | 从题库申请或自拟，必要时申请换题 | 审批申请，满额后其他待审申请自动释放 | 管理课题、调配未选题学生、终审换题 |
| 过程管理 | 预览并签收任务书，上传周报、开题、中期和终期原件，按意见替换后重交 | 上传并下发任务书、批阅周报、核对历次原件并复审 | 设定学年、任务和门槛，查询审核记录 |
| 毕业材料 | 提交论文、作品及所需附件，登记查重信息 | 审核本次提交的文件与查重信息 | 复核材料，查看符合排期条件的学生 |
| 正式答辩 | 确认排期和改期，申请缓答辩，查看已发布结论 | 受指派后查看材料、提交评分，按要求复核 | 安排场次、登记到场、核对汇总、发布或撤回 |
| 归档和推优 | 确认文件、提交归档、选择或撤回公开范围 | 核对推优资格并提名 | 确认或退回归档，终审提名、处理撤奖 |

**准备开题报告**时可[下载开题模板](docs/import-export.md#下载开题报告模板)。Word 文件只包含按学校设置生成的抬头和七个一级标题。在 Word 或 WPS 中填写并保存，已有完整报告可直接上传。

**准备周报**时，学生可在「过程指导周报」[下载周报模板](docs/import-export.md#下载周报模板)。一份 Word 模板提供两组空白指导记录。要汇总已提交的记录，请使用「导出指导记录」。

**提交文件**时直接选择原始 Word。浏览器读取本站的原件，支持 DOCX 分页和 DOC 连续阅读，无需先转成 PDF。DOCX 预览会先加载文档内嵌字体或本机可用字体，再计算中文换行和表格分页。上传后先预览，再下发或提交。替换草稿不会覆盖已送审的历史文件。字体、换行和复杂对象可能随设备变化，定稿时请下载原件核对。

**何时算毕业**由 [`ProgressService.compute()`](backend/app/shared/progress.py) 按同一个毕业流程判断。毕业材料审核通过、最新终期正式结论已发布且通过、归档包已归档，三者同时满足才计 100%。其他情况下最高 90%。撤回最新结论后，系统不会回退使用更早的通过记录。

**谁能看到成果**取决于对象权限和作者授权。归档默认私有。校内展馆可列出经核验的获奖课题名、学年和奖项。公开题录后可查看摘要与关键词，公开全文还会显示身份信息并开放相应下载。展馆下载只取核验过的论文，归档包的全文授权范围更广，确认前应核对包内文件。任务书、周报和阶段报告等过程材料只向有权下载的本人、导师和管理员打包。

## 代码和运行组件

| 组件 | 作用与入口 |
| --- | --- |
| Vue 3、TypeScript、Vite、Element Plus | [路由与角色](frontend/src/router/index.ts)控制页面入口，Pinia 管理会话，ECharts 展示统计。接口由 [Axios 封装](frontend/src/api/request.ts)和 [SSE 客户端](frontend/src/api/sse.ts)访问 |
| FastAPI、SQLAlchemy、Alembic | [应用入口](backend/app/main.py)装配路由。[业务模块](backend/app/modules)处理请求，[共享规则](backend/app/shared)负责状态转移、进度、数据权限和上传校验 |
| PostgreSQL 16 | 保存业务记录、评审版本、AI 供应商配置、文档片段、向量和补建任务。上传文件放在 `UPLOAD_DIR`，数据库保存路径、归属和摘要 |
| Redis Search、BM25 | Redis 提供会话、缓存、限流、向量检索和 Celery 通信。[混合检索](backend/app/ai/rag/retriever.py)合并向量和关键词结果，按排名融合，再按配置精排 |
| Super-Agent、Agent-RAG | [角色路由](backend/app/ai/agent/super_agent.py)按问题选择知识检索、流程查询或答辩辅导。[工具循环](backend/app/ai/agent/loop.py)限制调用步数、检索轮数和时长，按权限读取证据 |
| Celery Worker 与 Beat | [队列和调度](backend/app/tasks/celery_app.py)负责索引、补建、答辩报告、逾期风险扫描和孤儿文件清理。现场练习的异步报告需要可用的后台消费者 |

## 使用已部署的系统

打开站点即可登录。输入学校分配的学号、工号或管理账号及密码，系统根据账号权限进入相应工作台。「记住账号」只保存账号名。使用公用电脑时请取消勾选，结束后退出登录。需要修改初始密码时，登录后会先打开个人中心。

1. **教务初始化。** 在「用户与组织」维护学院、专业和班级，创建或[批量导入教师、学生](docs/import-export.md#批量导入师生)。学生导入后补选班级。设置学年与阶段时间，核对任务书签收、指导次数和查重要求。为相应学年、阶段及学院启用评分表。
2. **配置 AI。** 在「系统设置 → AI 服务」添加供应商、刷新模型、保存能力绑定。密钥加密写入数据库，页面只读掩码提示。会话和向量分别用于生成与检索，精排可选。答辩语音负责朗读，回答转写负责把录音转成文字。更换向量模型后要重新索引材料。

   学校有正式格式文件时，在「系统设置 → 基本信息 → 排版规范」按材料类型录入并启用条款。默认留空，只展示结构和实测值。

3. **准备练习。** 已通过选题的学生在「知识准备」上传报告或源码 ZIP，也可同步当前课题已审核且支持解析的阶段报告和符合条件的正式附件。「模拟答辩」自动跟踪索引，至少一份材料符合练习条件才可新开一场。学生主动点击开始并授权摄像头和麦克风。
4. **查看结果。** 练习结束后从记录打开报告，查看逐轮回答、依据和建议。正式成绩在「正式答辩」查看。评委提交评分后由教务核对并发布。

在其他设备上使用摄像头和麦克风，需要可信 HTTPS。画面在本机处理，录音会发送给绑定的转写服务，相关材料与转写文字用于模型评阅。语音服务、浏览器回退和权限故障见[语音说明](services/practice_voice/README.md)。

## 本地开发

以下命令供独立开发环境使用。准备 Python 3.12、Node.js 22、PostgreSQL 16、启用 Search 的 Redis 和可写上传目录。只调试前端时可跳过数据库初始化，确认 Vite 的 `/api` 代理指向获准使用的开发后端。

### 第一次配置后端

在仓库根目录执行。已有虚拟环境或配置时沿用现有文件。

```bash
cd backend
test -x .venv/bin/python || python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
test -f .env || cp .env.example .env
```

按 [`backend/.env.example`](backend/.env.example) 填写本机配置。`SECRET_KEY` 使用独立随机值，至少 32 个字符。核对 `POSTGRES_*` 与 `REDIS_*`，将 `UPLOAD_DIR` 中的示例路径换成真实可写目录。默认连接本机 PostgreSQL 的 5432 端口和 Redis 的 6380 端口。`ALEMBIC_DATABASE_URL` 可单独覆盖迁移目标，开发时应避免它指向另一套数据库。

确认目标为独立开发库后，在 `backend/` 执行迁移并启动服务。

```bash
.venv/bin/python -m alembic upgrade head
.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

全新空库可在迁移后运行 `.venv/bin/python bootstrap_admin.py`，按终端提示创建首位管理员。已有管理员时命令会跳过。若需要演示账号，改用[隔离演示与冒烟流程](docs/verification.md)，在空的验收库中装入种子数据。

### 启动前端

另开终端，从仓库根目录执行。

```bash
cd frontend
npm ci
npm run dev
```

打开 [本地前端](http://127.0.0.1:5174)，以终端打印的端口为准。开发代理默认转发到 `127.0.0.1:8000`。[登录页](frontend/src/views/login/LoginView.vue)与学生工作台使用[校园插画](frontend/src/components/CampusArt.vue)和 [art](frontend/public/art) 下的本地图形。录音、镜头提醒和应急朗读需要 [public](frontend/public) 下的 `practice-*` 资源，发布时保留它们及许可说明。

### 接口与健康检查

业务 API 统一使用 `/api/v1` 前缀。普通业务响应通常包含 `code`、`message` 和 `data`，文件流、SSE 和健康检查按各自格式读取。

- [本地 OpenAPI 页面](http://127.0.0.1:8000/docs)展示当前请求参数和方法。[按操作查接口](docs/project-design.md#接口速查)可从页面定位到后端路由。
- `GET /api/v1/health` 检查数据库、Redis 及 AI 配置概况。数据库不可用时返回 HTTP 503。HTTP 200 仍需检查 `db`、`redis` 和 `ai`，此接口不发起模型推理。各状态的含义见[读懂健康检查](docs/verification.md#读懂健康检查)。
- `GET /api/v1/health/ai` 需要登录，使用带缓存的主动探测。核验实际生成效果还需真实请求和调用记录。

## 已有服务的维护

升级前按[恢复手册](docs/postgresql-migration.md#postgresql-备份恢复)核对数据库、上传目录和原应用密钥。升级使用 Alembic，现有站点不要运行演示重建。API、Worker 和 Beat 必须使用一致的数据库、Redis、上传目录与密钥。运行进程、前端发布、索引恢复和验收命令见[运行与验收手册](docs/verification.md)。

仓库也提供[生产编排示例](docker-compose.prod.yml)和[对应变量模板](.env.prod.example)，供采用该方式的环境对照。实际服务器的版本、服务名称、绑定地址和验收结果须在对应环境单独核查。
