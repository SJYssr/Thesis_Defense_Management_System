# PostgreSQL 升级、迁移与恢复

先区分当前数据库。以下命令均从 `backend/` 执行。操作前核对要连接的实例、数据库名、上传目录及备份，避免将演示或临时验收命令用于已有站点。

| 当前情况 | 操作入口 |
| --- | --- |
| 已是 PostgreSQL，或首次安装 | [常规升级](#常规升级) |
| 旧环境确实使用 MySQL | [跨库迁移](#从旧-mysql-迁入) |
| 检查已有备份能否恢复 | [PostgreSQL 备份恢复](#postgresql-备份恢复) |
| 数据库和文件完整，Redis 向量索引丢失 | [恢复检索索引](#恢复检索索引) |

## 常规升级

数据库结构由 [Alembic](../backend/alembic/env.py) 管理。升级已有库前，先完成备份，依照维护窗口安排停写，暂停会访问正在变更的数据表的 API、Worker 和调度任务。使用计划发布的代码及其依赖运行以下检查。

```bash
.venv/bin/python -m alembic current
.venv/bin/python -m alembic heads
```

连接串默认来自后端配置。进程环境里的 `ALEMBIC_DATABASE_URL` 仅覆盖迁移地址，不能用它切换 API、种子、文件校验或 Worker 的连接。确认迁移目标和应用目标一致后升级。

```bash
.venv/bin/python -m alembic upgrade head &&
.venv/bin/python -m alembic current
```

本次核对的迁移头为 [`0027_task_and_weekly`](../backend/alembic/versions/0027_task_and_weekly.py)。从 `0025_template_standards` 升级时，[`0026_report_files`](../backend/alembic/versions/0026_report_files.py) 先为开题、中期、终期及各自版本关联原件，随后迁移任务书、周报和周报草稿。新增文件引用均可为空，旧表单继续保留。升级前按锁定依赖安装 `olefile`，升级后核对历史记录、原件目录及预览权限。

后续版本以目标提交的 `alembic heads` 输出为准。[API 启动检查](../backend/app/main.py)只确认 `alembic_version` 表有版本记录。即使服务能启动，也应核对 `current` 和 `heads` 是否一致。

常规升级不运行 [`seed.py`](../backend/seed.py) 或 [`backfill_cycles.py`](../backend/backfill_cycles.py)。后者保留了旧流程映射，使用 MySQL 风格的索引语句并分步提交，不能在当前 PostgreSQL 库执行。已有正式成绩以 `defense_result` 为准，不用历史终期材料分补录。

迁移成功后按[服务与队列](verification.md#服务与队列)核对 API、消费者、调度和前端。仅全新且没有管理员的数据库需要执行 `.venv/bin/python bootstrap_admin.py`。

## 从旧 MySQL 迁入

只在跨库切换时执行本节。切换期间保留旧库、上传目录和原应用密钥，避免已有供应商凭证失效。

### 停写和准备

1. 在维护窗口停止旧站点的 API、定时任务和 worker，确认在途任务已完成。备份旧 MySQL 与上传目录，记录原应用的 `SECRET_KEY` 和上传目录配置。AI 供应商密钥由原 `SECRET_KEY` 解密，切换时沿用它。在新环境准备独立的 Redis Stack 实例和空的 PostgreSQL 数据库，先保持新 API、worker 和种子程序关闭。
2. 在旧库只读查询 `SELECT version_num FROM alembic_version`，记下唯一返回的修订号。源表必须采用 InnoDB。使用具有读取所有业务表和元数据权限的 MySQL 账号，以及拥有空目标库建表权限的 PostgreSQL 账号。新旧数据库用同一业务时区，历史时间字段保留原值。
3. 在迁移机的后端虚拟环境安装运行依赖以及仅在这次导入中使用的 MySQL 驱动。通过受保护的环境文件或密钥管理器设置 `SOURCE_MYSQL_URL`、`TARGET_POSTGRES_URL`、`SOURCE_REVISION`。两个 URL 分别以 `mysql+pymysql://` 和 `postgresql+psycopg://` 开头，用户名和密码中的特殊字符按 URL 编码。避免在命令记录和日志中写入含密码的地址。

### 复制和校验

把 `SOURCE_REVISION` 设为上一步查到的值，例如旧版的 `0008_practice_report_jobs`。确认目标代码仍包含该修订。以下子进程在任一步失败时停止，退出后不会保留迁移地址覆盖。

```sh
(
  set -eu
  .venv/bin/python -m pip install -r requirements.txt 'PyMySQL==1.1.1'
  export ALEMBIC_DATABASE_URL="$TARGET_POSTGRES_URL"
  .venv/bin/python -m alembic upgrade "$SOURCE_REVISION"
  .venv/bin/python migrate_mysql.py
  .venv/bin/python -m alembic upgrade head
)
```

导入程序检查双方修订号、表名和列名，拒绝含业务数据或有冲突锁的目标库。它一次读取同一个只读快照，按外键顺序分批写入原主键，并按主键回读比较每个字段。布尔列转换为 PostgreSQL 布尔值，自增序列续接旧库计数器。所有目标表校验通过后统一提交，失败会回滚本次导入。若最终提交时迁移机失去连接，先检查目标库状态再决定是否重试。导入完成后的升级会为旧版已保存分块的材料登记向量补建作业。

将上传目录复制到新环境，保持原来的相对路径与访问权限。对源目录和副本按相对路径、文件数和 SHA-256 核对；可复用 `verify_restore.file_fingerprints` 和 `missing_referenced_files` 核对文件及有效引用。迁移报告逐行核对的是关系数据，文件应单独验收。

### 验收与切换

为新站点准备独立的 Redis Search 实例。将新 API 和 worker 的 `POSTGRES_*`、`REDIS_*`、`UPLOAD_DIR` 与 `SECRET_KEY` 配置指向新环境。若源库已采用事务型向量索引且目标 Redis 为空，按[恢复检索索引](#恢复检索索引)为已有分块补齐作业。首次启动时查看向量补建进度，使用已迁移的学生、导师与管理员分别核验登录、材料下载、正式成绩、权限和材料检索。确认验收通过再恢复写入。已运行的 Redis 登录会话、限流计数及队列内容属于旧实例，提前排空作业，用户在新站点重新登录。演示用 `seed.py --force` 只用于可清空的测试库。

新库开放写入前，可以将入口切回已保留的旧站点。开放写入后若需回切，应先停止写入，核对并处理新产生的数据和上传文件，避免丢失切换后的提交。

## PostgreSQL 备份恢复

使用 PostgreSQL 客户端的受保护连接配置指定实例和用户。核对 `pg_dump` 的源库与应用 `POSTGRES_*` 指向同一个库，并单独保管原应用密钥。在停写窗口同时备份数据库与上传目录。

下例用 `BACKUP_DIR` 表示仓库外新建的受控备份目录。`SOURCE_DB` 是源数据库名，`RESTORE_DB` 是同一实例上事先创建的独立空库。`SOURCE_UPLOAD_DIR` 应为源上传目录的绝对路径，`RESTORED_UPLOAD_DIR` 应是独立空目录。两个目录不能相同或互相包含，备份目录应在二者之外。

```sh
(
  set -eu
  umask 077
  test -n "$SOURCE_DB" && test -n "$RESTORE_DB" && test "$SOURCE_DB" != "$RESTORE_DB" || exit 1
  test -d "$BACKUP_DIR" && test -d "$SOURCE_UPLOAD_DIR" && test -d "$RESTORED_UPLOAD_DIR" || exit 1
  test -z "$(ls -A "$BACKUP_DIR")" && test -z "$(ls -A "$RESTORED_UPLOAD_DIR")" || exit 1
  pg_dump --format=custom --file="$BACKUP_DIR/graduation.dump" --dbname="$SOURCE_DB"
  tar -cf "$BACKUP_DIR/uploads.tar" -C "$SOURCE_UPLOAD_DIR" .
  pg_restore --exit-on-error --single-transaction --no-owner --no-acl \
    --dbname="$RESTORE_DB" "$BACKUP_DIR/graduation.dump"
  tar -xf "$BACKUP_DIR/uploads.tar" -C "$RESTORED_UPLOAD_DIR"
  .venv/bin/python verify_restore.py --restored-db "$RESTORE_DB" \
    --source-uploads "$SOURCE_UPLOAD_DIR" --restored-uploads "$RESTORED_UPLOAD_DIR"
)
```

保持源库停写直至校验完成。恢复校验读取后端配置中的源 PostgreSQL 库、同实例的独立恢复库和两个已存在且互不包含的上传目录。它逐表和逐文件计算摘要，核对活动文件记录的路径，并只读比对当前 schema 中各序列的配置、当前位置及首次取号标记。校验账号需有读取表和序列的权限。报告中 `sequence_mismatches` 列出取号状态有差异的序列，`match` 为 `true` 时退出码为 0。另行保存应用密钥和上传目录，并为实际运行角色恢复相应权限。

## 恢复检索索引

[补建命令](../backend/app/tasks/vector_repair.py)适用于 PostgreSQL 中已有有效片段和嵌入、Redis 索引丢失或需要重新投影的情况。先确认目标实例、向量模型和维度，留意仍在排队的作业。若换过嵌入模型、源文件变化或原文无法解析，应重新索引相应材料。

```bash
.venv/bin/python -m app.tasks.vector_repair --rebuild
```

命令将片段数大于零且状态为 `SUCCESS` 或 `PARTIAL` 的文档标为 `PARTIAL`，为缺少作业的文档登记补建。输出数字只表示**新增作业数**。已有待办时可能为零。检查 Beat 和 `index` 消费者，确认作业完成、文档回到 `SUCCESS`，再以对应学生身份核对检索命中、来源和练习资格。不要通过清空业务 Redis 来验证恢复，登录会话和后台任务可能也在该实例中。
