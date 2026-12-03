# 将已有 MySQL 数据迁入 PostgreSQL

新安装直接使用 PostgreSQL 16，通过 Alembic 建表。已有 MySQL 安装需要迁移关系数据、上传文件和应用密钥。Compose 给 PostgreSQL 分配独立的数据卷，切换期间应保留旧 MySQL 数据卷和备份。

## 停写和准备

1. 在维护窗口停止旧站点的 API、定时任务和 worker，确认在途任务已完成。备份旧 MySQL 与上传目录，记录原应用的 `SECRET_KEY` 和上传目录配置。AI 供应商密钥由原 `SECRET_KEY` 解密，切换时沿用它。在新环境准备独立的 Redis Stack 实例和空的 PostgreSQL 数据库，先保持新 API、worker 和种子程序关闭。
2. 在旧库只读查询 `SELECT version_num FROM alembic_version`，记下唯一返回的修订号。源表必须采用 InnoDB。使用具有读取所有业务表和元数据权限的 MySQL 账号，以及拥有空目标库建表权限的 PostgreSQL 账号。新旧数据库用同一业务时区，历史时间字段保留原值。
3. 在迁移机的后端虚拟环境安装运行依赖以及仅在这次导入中使用的 MySQL 驱动。通过受保护的环境文件或密钥管理器设置 `SOURCE_MYSQL_URL`、`TARGET_POSTGRES_URL`、`SOURCE_REVISION`。两个 URL 分别以 `mysql+pymysql://` 和 `postgresql+psycopg://` 开头，用户名和密码中的特殊字符按 URL 编码。避免在命令记录和日志中写入含密码的地址。

## 复制和校验

从仓库的 `backend` 目录运行以下命令。把 `SOURCE_REVISION` 设为上一步查到的值，例如旧版的 `0008_practice_report_jobs`。

```sh
.venv/bin/python -m pip install -r requirements.txt 'PyMySQL==1.1.1'
export ALEMBIC_DATABASE_URL="$TARGET_POSTGRES_URL"
.venv/bin/python -m alembic upgrade "$SOURCE_REVISION"
.venv/bin/python migrate_mysql.py
.venv/bin/python -m alembic upgrade head
```

导入程序检查双方修订号、表名和列名，拒绝含业务数据或有冲突锁的目标库。它一次读取同一个只读快照，按外键顺序分批写入原主键，并按主键回读比较每个字段。布尔列转换为 PostgreSQL 布尔值，自增序列续接旧库计数器。所有目标表校验通过后统一提交，失败会回滚本次导入。若最终提交时迁移机失去连接，先检查目标库状态再决定是否重试。导入完成后的升级会为旧版已保存分块的材料登记向量补建作业。

将上传目录复制到新环境，保持原来的相对路径与访问权限。对源目录和副本按相对路径、文件数和 SHA-256 核对；可复用 `verify_restore.file_fingerprints` 和 `missing_referenced_files` 核对文件及有效引用。迁移报告逐行核对的是关系数据，文件应单独验收。

## 验收与切换

Compose 默认给新主库配独立 Redis 卷。将新 API 和 worker 的 `POSTGRES_*`、`REDIS_*`、`UPLOAD_DIR` 与 `SECRET_KEY` 配置指向新环境。若源库已采用事务型向量索引且目标 Redis 为空，在配置好目标数据库的后端运行 `python -m app.tasks.vector_repair --rebuild`，为已有分块补齐作业。首次启动时查看向量补建进度，使用已迁移的学生、导师与管理员分别核验登录、材料下载、正式成绩、权限和材料检索。确认验收通过再恢复写入。已运行的 Redis 登录会话、限流计数及队列内容属于旧实例，提前排空作业，用户在新站点重新登录。演示用 `seed.py --force` 只用于可清空的测试库。

新库开放写入前，可以将入口切回已保留的旧站点。开放写入后若需回切，应先停止写入，核对并处理新产生的数据和上传文件，避免丢失切换后的提交。

## PostgreSQL 备份恢复

使用 PostgreSQL 客户端的受保护连接配置指定实例和用户。在停写窗口同时备份数据库与上传目录。以下示例中，`SOURCE_DB` 是源数据库名，`RESTORE_DB` 是事先创建的独立空库。

```sh
pg_dump --format=custom --file=graduation.dump --dbname="$SOURCE_DB"
pg_restore --exit-on-error --single-transaction --no-owner --no-acl \
  --dbname="$RESTORE_DB" graduation.dump
.venv/bin/python verify_restore.py --restored-db "$RESTORE_DB" \
  --source-uploads "$SOURCE_UPLOAD_DIR" --restored-uploads "$RESTORED_UPLOAD_DIR"
```

保持源库停写直至校验完成。恢复校验读取后端配置中的源 PostgreSQL 库、同实例的独立恢复库和两个已存在且互不包含的上传目录。它逐表和逐文件计算摘要，核对活动文件记录的路径，并只读比对当前 schema 中各序列的配置、当前位置及首次取号标记。校验账号需有读取表和序列的权限。报告中 `sequence_mismatches` 列出取号状态有差异的序列，`match` 为 `true` 时退出码为 0。另行保存应用密钥和上传目录，并为实际运行角色恢复相应权限。
