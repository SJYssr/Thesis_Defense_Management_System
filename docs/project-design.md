# 智能毕业设计管理系统设计与实现

本文按当前页面、状态机、数据模型和 FastAPI 注册路由整理。操作步骤见[三角色流程](three-role-workflow.md)，开发和验收见[运行手册](verification.md)。学校的具体学年、评分表、模型绑定和实际部署版本需要在对应环境核对。

## 角色和入口

访问根路径时，未登录用户直接看到[登录页](../frontend/src/views/login/LoginView.vue)，会话有效的用户进入自己的工作台。登录后可返回本人有权查看的站内链接。账号需要更改初始密码时，系统优先打开改密页。

登录角色只有学生、教师、管理员。指导教师按指导关系访问学生记录，评委按场次指派获得评审权限。同一名教师可以承担不同职责。页面入口由 [Vue Router](../frontend/src/router/index.ts) 控制，服务端还会验证账号、角色、当前流程和对象归属。

| 角色 | 页面入口 | 关键操作 |
| --- | --- | --- |
| 学生 | 「题目中心」「我的选题」「任务书签收」「过程指导周报」 | 申请题目或自拟、申请换题、签收任务书、提交周报 |
| 学生 | 「我的任务」「全流程进度」「正式答辩」「成果归档」 | 检查门槛、提交版本、确认场次、查看正式结论、归档和授权 |
| 学生 | 「知识问答」「知识准备」「模拟答辩」「练习报告」 | 上传或同步材料、开始或恢复练习、查看证据及建议 |
| 教师 | 「我的题目」「选题审核」「任务书下发」「学生进度」 | 处理自拟与选题，跟进学生，核对材料、周报和提醒收件人 |
| 教师 | 「评阅与答辩」 | 受指派后查看材料、暂存或提交评分，处理指定复核 |
| 管理员 | 「用户与组织」「学年与阶段」「系统设置」 | 维护组织架构、导入师生、激活学年、设定业务门槛和 AI 绑定 |
| 管理员 | 「答辩排期」「成绩复核」「成果归档」「优秀论文评选」 | 核对资格、发布场次、复核并发布正式成绩、确认归档和评优 |
| 全部登录角色 | 「优秀展馆」、公告、个人中心、AI 助手 | 按当前身份和作者授权获取内容 |

[导航配置](../frontend/src/layouts/navigation.ts)定义各角色的菜单、页面标题和手机端快捷入口。[基础色板](../frontend/src/styles/palette.css)、[记录列表](../frontend/src/components/RecordTable.vue)和[状态筛选](../frontend/src/components/StatusFilters.vue)由三端共用。

## 流程与状态

### 学年和成绩归属

`graduation_cycle` 以学年和学生确定毕业流程，业务记录用 `cycle_id` 关联。学校生效学年由 `academic_year_for()` 读取，未配置时按 9 月切换学年。`get_active_cycle()` 查学生当前活动流程，历史查询应明确流程编号。`latest_final_result()` 先取该流程最新的 `FINAL` 结论，再检查是否发布，撤回后不会恢复旧成绩。见[流程归属代码](../backend/app/shared/cycle.py)。

选题、开题、中期、终期、毕业材料审核通过分别贡献 10、20、25、25、20 个百分点。[进度服务](../backend/app/shared/progress.py)单独计算是否毕业。毕业材料为 `APPROVED`、最新正式终期结论为 `PUBLISHED` 且决定为 `PASS`、归档包为 `ARCHIVED` 时，返回 `completed=true` 和 100%。其他情况最高 90%，通过 `blockers` 说明缺口。归档、正式成绩和 AI 练习分别存储。

### 可执行的状态变化

下表列出日常办理路径，完整的起点、目标、角色和副作用见[状态机](../backend/app/shared/state_machine.py)。预检、只读预览和通知本身都不会替用户批准业务。

| 对象 | 主要路径 | 边界 |
| --- | --- | --- |
| 选题 | `PENDING → APPROVED / REJECTED / CANCELLED` | 满额释放其他待审申请。自拟课题获批时同步建立已通过的选题 |
| 换题、缓答辩 | `PENDING_TEACHER → PENDING_ADMIN → APPROVED` | 审批可驳回，学生可在待审阶段撤回 |
| 任务书、周报 | `DRAFT → ISSUED → ACKNOWLEDGED`，`PENDING_FEEDBACK → CONFIRMED` | 上传任务书后由导师下发，签收前可撤回。周报草稿不创建指导记录，提交后等待批阅，确认后计次 |
| 报告和毕业材料 | `DRAFT → SUBMITTED → APPROVED` | 待审可撤回到草稿，驳回或要求修改分别记 `REJECTED`、`RESUBMIT_REQUIRED`，允许改后再交 |
| 正式场次 | `DRAFT → PUBLISHED → IN_PROGRESS → FINISHED` | 草稿、已发布或进行中场次可按规则取消。改期需重新确认 |
| 学生席位 | `SCHEDULED → ATTENDED / ABSENT / POSTPONED` | 缺席或延期可转为 `RETAKE`。确认安排与登记到场分别记录 |
| 评委评分 | `DRAFT → SUBMITTED → REOPENED → SUPERSEDED` | 提交即锁定。复核时旧版留存，由对应评委提交新版本 |
| 正式结论 | `PENDING → READY → PUBLISHED` | 撤回为 `WITHDRAWN`，重开评委评分可进入 `UNDER_REVIEW`，待复核时向学生隐藏旧分 |
| 归档包 | `PENDING → ARCHIVED` | 退回或撤销后为 `REVOKED`，重报复用原包。撤回公开授权只更新授权记录 |
| 推优 | `NOMINATED → APPROVED / REJECTED` | 退回后可重报，已评奖项需明确执行撤奖 |
| AI 练习 | `CREATED → RUNNING → FINISHED` | 现场练习结束后报告另有 `pending / ready / failed` 状态 |

### 正式答辩的四次核对

1. **资格核对。** 毕业材料已通过且尚无未取消终期席位的学生进入教务待排队列。[资格清单](../backend/app/modules/defense/eligibility.py)另行核对选题、任务书、已确认指导次数和阶段材料。开题场次要求开题已交，中期场次要求开题已通过且中期已交，终期场次要求开题和中期均通过、终期已交并核对查重。这里的已交包括已通过。待排移交入口写入时还会核对学生是否仍在队列内。缺席、延期和需要重答辩的记录走二辩候选。
2. **发布场次。** [场次预检](../backend/app/modules/defense/service.py)检查教师时间、学生时间、场地、容量和主席。缺评委或主席、存在冲突会阻止发布。没有学生、缺评分表或小组人数低于评分表要求时给出提示。发布时重新检查名单和冲突。盲审场次要求导师回避，面向盲审评委的视图使用匿名编号和替代文件名，文件正文仍需提交人自行检查。
3. **评委提交。** [待办查询](../backend/app/shared/defense_queue.py)按已到场席位区分评委本人待交和教务待核对。所有应交评分提交且无待重交时进入教务待办。评委只能写自己的评分，管理员可指定重开并填写原因。
4. **教务发布。** [成绩预览](../backend/app/modules/defense/score_workflow.py)返回 `publishable`、`context_key`、缺项和复核信息。正式发布要求场次进行中或已结束、学生到场、有效评委数达到评分表下限、分数可算且指定复核已重交。即使其他评委人数足够也不能跳过指定复核。服务端重新计算，预览变化时拒绝沿用旧确认。学生只在发布后看到正式分数。

### 评分怎么算

[评分服务](../backend/app/modules/defense/service.py)优先读取已固定的评分表版本，新评分按学年和阶段选择学院专用表或通用表。每位评委只取最新有效提交。非本场评委、席位未到场或缺评分项的记录在预览中列为排除样本，缺项不补零。

- 各项先求有效评分的平均值，保留两位小数，再按评分表权重汇总。启用去极值且至少三份有效评分时，**每个评分项**各去掉一个最高值和最低值。
- 默认按答辩组汇总。启用三方总评时只对终期生效，默认权重为导师 30%、交叉评阅人 20%、答辩组 50%。总权重须为 100%，正权重的论文评阅缺分会阻止发布。
- 从原始总分分别计算一位小数的精确分和整数发布分，使用 `ROUND_HALF_UP`。当前按整数发布分与评分表及格线比较。举例，原始总分 59.49 的一位小数显示值为 59.5，整数发布分为 59，及格线 60 时未通过。

## 材料与 AI

### 文件归属与提交

以下路径省略 `/api/v1`。页面通过 [ReportDocument](../frontend/src/components/ReportDocument.vue) 读取上传策略的 `stage_report`，选取原件后以 `multipart/form-data` 发送。用业务接口上传才能建立正确的归属。[文件服务](../backend/app/shared/report_files.py)检查格式、单文件大小和日配额，在关键操作前重新校验文件归属及摘要。上传成功与正式提交分开处理。

| 业务 | 保存原件 | 确认与校验 |
| --- | --- | --- |
| [阶段报告](../backend/app/modules/stages/router_factory.py) | `GET /student/{stage}` 读取 `draft_key`。`POST` 同一路径，发送 `file` 和 `expected_draft`。`stage` 取 `opening-report`、`midterm` 或 `final-defense` | 用最新键作为查询参数 `expected_draft` 调用 `POST …/submit` 或 `POST …/withdraw`。`GET …/versions` 查看每次提交的原件。复审回传 `expected_version` |
| [任务书](../backend/app/modules/taskbook/router.py) | `GET /teacher/task-books/{cycle_id}` 读取 `version_key`。`PUT` 同一路径，发送 `file` 和 `expected_version` | 下发和撤回修改分别用 `POST …/issue`、`POST …/revise`，查询参数为最新 `expected_version`。学生用 `POST /student/task-book/acknowledge` 在 JSON 中提交当前版本和可选签收意见 |
| [周报](../backend/app/modules/guidance/router.py) | [`GET /guidance-records/template`](import-export.md#下载周报模板) 按当前校名生成两组空白指导记录。`GET /student/guidance-records` 返回 `draft_file`。`POST /student/guidance-records/file` 发送 `file`、`expected_cycle_id`、`expected_file_id`。无草稿时后者为 0 | `POST /student/guidance-records` 用 JSON 发送 `expected_cycle_id`、`file_id`、`week_no`、`guidance_date`、`mode`。提交成功后草稿转为这条周报的原件。保留导师手工登记指导、单独和批量批阅 |

[权限检查](../backend/app/shared/fileperm.py)覆盖预览、原件流和下载。学生只能查看已经下发给自己的任务书。导师只能通过审核流程查看本人指导的学生已送审的文件，学生新上传的草稿仍由学生保管。受指派的非盲审评委可按流程查看已送审的阶段原件。仅有盲审席位不会取得这项权限。管理员保留管理权限。[归档下载](import-export.md#谁可以打包)单独检查身份和授权范围。

[预览组件](../frontend/src/components/FilePreviewContent.vue)从 `GET /files/{id}/preview` 取得预览类型，按需从 `/inline` 获取原件。归档改走 `/archive-files/{archive_file_id}` 下的对应接口。Word 和 PPTX 由本站打包的浏览器组件读取，在禁用脚本的隔离框架中显示，阻止外链资源加载。[辅助正文](../backend/app/shared/report_preview.py)供文字对比和建议使用，排版始终来自原件。支持范围见[核对显示效果](import-export.md#核对显示效果)。

[DOCX 排版](../frontend/src/components/office/word.ts)在浏览器内完成。预览只读，教师批阅和学生换件仍走各自的业务流程。

- [字体加载](../frontend/src/components/office/wordFonts.ts)在测量行宽之前完成。文档内嵌字体优先，其次查找本机字体。只对实际选中的 macOS 宋体、黑体替代字体补偿字宽或字重。系统不提供第三方字库下载。
- [中西文混排](../frontend/src/components/office/eastAsian.ts)区分文档兼容设置、字号、字符缩进和自动间隔。启用标点压缩时优先收紧行末句读和相邻标点。禁用压缩时保留标点原宽，拆分出的中文子段沿用原字号。
- [表格](../frontend/src/components/office/tables.ts)按网格计算行高和固定列宽，区分最小行高与固定行高。长单元格可按行跨页，续页补齐表框。空白签名行保留行高。组合图按原件的线宽和箭头方向绘制。
- [分页与定位](../frontend/src/components/office/layout.ts)保留原字符和链接结构，消除上一页段后距对页首的影响。宿主页根据阅读位置同步工具栏页码，缩放只改变显示比例。

### 检索和角色助手

1. [上传策略](../backend/app/shared/upload_policy.py)与[文件存储](../backend/app/shared/storage.py)统一校验文件。页面从 `GET /files/upload-policy` 获取限制。练习上传记录归属 `AI_PRACTICE`，与正式毕业材料分开。
2. 解析器提取正文、章节或源码行段。[源码 ZIP 解析器](../backend/app/ai/document/source_archive.py)跳过依赖、构建产物及部分敏感文件，只在额度内提取代码片段。上传前应自行移除密钥和隐私数据。PostgreSQL 保存片段、嵌入和 [Redis 投影任务](../backend/app/ai/rag/vector_projection.py)。写入 Redis 失败可按已保存向量补建，替换向量模型则需重新嵌入。
3. [本地意图分类器](question-analysis.md)分析问题。[混合检索器](../backend/app/ai/rag/retriever.py)在授权范围内分路召回原词、扩展词与向量候选，通过加权倒数排名融合（RRF）、短语和章节线索排序。可用时再精排。向量查询有 PostgreSQL 余弦降级路径。新材料可在向量服务不可用时先建立关键词索引，暂不满足练习就绪条件。
4. [学生问答页](../frontend/src/views/student/AiChat.vue)可切换多步检索。教师、管理员助手和[侧栏助手](../frontend/src/components/AiCopilotDrawer.vue)使用 Super-Agent 流式入口。服务端按角色裁剪工具，根据问题选择流程、检索或备考方向。Agent-RAG 通过 JSON 动作调用只读校内工具，受总步数、检索轮数、超时和上下文预算限制。服务端暂存草稿，[逐句核验依据](../backend/app/ai/rag/grounding.py)并复查所用文档，先发送来源事件，再发送带编号的完整结论。写入审批结果、发送提醒等操作仍需本人确认。
5. 五类能力的供应商和模型由 [运行时配置](../backend/app/ai/runtime_config.py)解析。供应商位于 `ai_provider`，绑定键在 `system_config`，会话、向量、精排、答辩语音、回答转写分别解析。调用失败时在对应页面查看原因，业务审批仍可手动办理。

管理员从「系统设置 → 基本信息 → 排版规范」按材料类型维护正式条款。未启用时仅展示结构及实测值。详见[校内问答与排版检查](knowledge-verification.md)，其中包括推理范围、原件回查、引文限制和逐题评测记录。

### 学生练习材料何时就绪

[来源判定](../backend/app/ai/rag/practice_sources.py)要求本人选题已通过、流程和课题匹配、材料仍有效。练习上传须属于本人当前流程。同步的阶段报告须已审核通过，且与当前原件或历史表单正文一致。旧版 DOC 可预览和审核，练习索引仅接收有对应解析器的文件。正式材料中的论文只认最新一份符合条件的附件。索引成功还要有正数片段计数和真实存在的本人、同类型片段。

| `practice_state` | 含义 | 学生操作 |
| --- | --- | --- |
| `READY` | `practice_eligible=true`，当前文档可以用于练习 | 可以主动开始新练习，无需等其余材料全部完成 |
| `PENDING` | 等待、处理中、向量待补建或失败但已安排重试 | 保持页面可见，等待自动更新 |
| `FAILED` | 失败且没有下一次重试时间 | 在知识准备页查看原因，重试索引或替换原件 |
| 空值 | 当前文档未满足可追踪来源或真实片段条件 | 核对选题、材料归属、报告版本和索引记录 |

[前端跟踪逻辑](../frontend/src/utils/usePracticeMaterials.ts)从 2 秒开始逐步放缓，最长间隔 30 秒。知识准备页跟踪列表内尚在索引的文档，模拟答辩大厅只跟踪本期可用来源中的等待项。隐藏页面、进入练习或会话失效时暂停，回到可见页面或重新聚焦时补查。状态变化不会自动请求设备权限或创建会话。

### 从摄像头到报告

学生主动开始后，浏览器在 HTTPS 或本机安全上下文中请求摄像头和麦克风。现场会话使用 `request_id` 区分启动请求，默认上限 8 道主问题。服务优先复用仍有本人材料依据的口语题，也可只生成首题，后续按回答追问或换题。考点用完可提前结束。

每轮保存当时的材料原文和评分要点。摄像头画面留在本机，录音交给绑定的转写服务。可选的镜头人数和切页提醒只供复盘。页面隐藏或设备断开时停止采集，可从本人记录恢复。每轮答复按 `turn_no` 推进。练习结束后后台评阅并生成报告，正式成绩不受影响。

[现场练习报告](../backend/app/ai/defense/service.py)按知识准确性 35 分、逻辑完整性 25 分、表达清晰度 20 分、技术深度 20 分分别计分。系统核对逐题依据，取主问题得分的平均值并取整，追问单列反馈。逐题评分成功而文字总评不可用时，可用已有评分生成摘要。报告任务整体失败则由学生明确重试。学生可从报告进入知识问答，核对带入的题目后自行发送。设备与故障复验见[语音服务说明](../services/practice_voice/README.md)。

## 数据模型对照

| 业务 | 实际表和关键字段 |
| --- | --- |
| 选题与过程 | `graduation_cycle` 关联 `topic_selection`、`task_book`、`guidance_record` 和 `topic_change_request`。`task_book.file_id` 和 `guidance_record.file_id` 关联原件，`graduation_cycle.weekly_draft_file_id` 仅保存待提交周报。`stage_task` 存范围与时间，`stage_task_version` 存版本 |
| 阶段提交 | `opening_report`、`midterm_report`、`final_defense` 及各自的版本表通过 `file_id` 关联原件。每次送审保留版本，当前记录的 `file_text` 用于辅助阅读。`graduation_material_file` 关联 `graduation_material` 和 `sys_file` |
| 正式场次 | `defense_session.revision` 控制改期，`defense_schedule_change` 记录变更。`defense_assignment` 存 `cycle_id`、`seat_status`、`acknowledged_at`，`defense_examiner` 存教师和场内角色 |
| 成绩 | `review_rubric` 定义评分表，`examiner_score` 保存逐版本评分，`thesis_evaluation` 保存导师和交叉评阅，`defense_result` 保存发布分、决定、评分表快照和复算明细 |
| 归档与展馆 | `archive_package` 关联流程和结论，`archive_file` 固定文件及摘要，`archive_consent` 存授权和撤回时间，`archive_download_log` 记下载，`excellence_nomination` 存提名和审核 |
| AI 与后台任务 | `ai_document`、`ai_document_chunk` 和 `vector_projection_job` 管材料索引。`ai_defense_session`、`ai_defense_turn`、`ai_defense_observation` 记录练习、回答和观察。正式答辩使用独立表 |

新库和升级均以 [Alembic 迁移](../backend/alembic/versions)为准。旧版 `final_defense.score` 属于历史材料数据，不能推断正式通过。历史流程回填工具和跨数据库迁移的使用范围见[迁移手册](postgresql-migration.md)。

## 接口速查

以下路径省略 `/api/v1`。参数和请求体以运行中的 `/openapi.json` 为准。列表筛选字段因接口而异，常用分页参数为 `page`、`page_size`。文件下载、流式事件与健康检查不套用普通 JSON 响应格式。

师生模板、台账、Word 表格及归档打包的参数和权限见[导入导出操作手册](import-export.md)。各导出接口支持的筛选条件不同。归档详情中的 `can_download` 表示当前用户能否下载，能看到文件名的评委也可能没有下载权。

| 操作 | 主要方法和相对路径 |
| --- | --- |
| 账号与组织 | `GET /admin/org/tree`、`GET /admin/users/import-template`、`POST /admin/users/batch-import` |
| 选题与任务 | `POST /student/topics/propose`、`POST /student/selections`、`GET /stage-tasks/mine`、`POST /student/task-book/acknowledge` |
| 报告与材料 | [`GET /opening-report/template`](import-export.md#下载开题报告模板)、`POST /student/opening-report/submit`、`GET /teacher/opening-reports/{report_id}/diff`、`POST /student/material/submit`、`GET /student/progress` |
| 排期 | `GET /defense-sessions/eligibility-check`、`POST /defense-sessions/{session_id}/validate`、`POST /defense-sessions/{session_id}/publish`、`GET /defense-sessions/mine` |
| 席位与评审 | `POST /defense-assignments/{assignment_id}/acknowledge`、`PUT /defense-assignments/{assignment_id}/review`、`POST /defense-assignments/{assignment_id}/scores/submit` |
| 汇总与复核 | `GET /defense-assignments/{assignment_id}/result-preview`、`POST /defense-assignments/{assignment_id}/publish-result`、`POST /examiner-scores/{score_id}/reopen`、`POST /defense-results/{result_id}/withdraw` |
| 归档 | `GET /student/archive/eligibility`、`POST /student/archive/packages`、`POST /archive-packages/{package_id}/approve`、`POST /archive-packages/{package_id}/return` |
| 授权与推优 | `POST /archive-packages/{package_id}/consent`、`DELETE /archive-packages/{package_id}/consent`、`POST /excellence/nominate`、`GET /excellence/showcase` |
| AI 配置 | `GET /admin/ai/overview`、`POST /admin/ai/providers/{provider_id}/refresh`、`PUT /admin/ai/bindings` |
| 助手与检索 | `POST /ai/chat/stream`、`POST /ai/super-agent/stream`、`POST /ai/workflow-assist/stream`、`POST /ai/admin/rag/evaluate` |
| 练习材料 | `POST /ai/defense/materials`、`POST /ai/documents/index-reports`、`GET /ai/documents`、`POST /ai/documents/{document_id}/index` |
| 原件下载 | `GET /files/{file_id}/download`、`GET /archive-files/{archive_file_id}/download` |
| 逐轮音频 | `GET /ai/defense/sessions/{session_id}/turns/{turn_no}/speech`、`POST /ai/defense/sessions/{session_id}/turns/{turn_no}/transcription` |
| 现场与报告 | `POST /ai/defense/live/start`、`POST /ai/defense/sessions/{session_id}/live/advance`、`GET /ai/defense/sessions/{session_id}/report`、`POST /ai/defense/sessions/{session_id}/report/retry` |

## 设计参考

[三角色流程](three-role-workflow.md#github-项目对照)保留开源参考和实际取舍。模拟答辩设计还参考了 [MockMate](https://github.com/JunhaoLiXD/mockmate) 的材料引用、[Interview Practice](https://github.com/dguywhoknows/interview-practice) 的语音追问、[Smart Exam Proctoring](https://github.com/CodeYoddha/smart-exam-proctoring) 的环境提醒和 [pico.js](https://github.com/nenadmarkus/picojs) 的本地检测。希望复现时以本仓库的[自动验收](verification.md)与[三角色人工复验](three-role-workflow.md#如何复验)为准。
