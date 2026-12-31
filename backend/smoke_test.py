"""通过 HTTP 验证业务主流程，会写入数据，仅在刚装入演示种子的独立测试环境执行一次。

SMOKE_BASE_URL 包含 /api/v1，未设置时请求 http://127.0.0.1:8000/api/v1。
种子、API 和脚本须使用同一组隔离配置。详见 docs/verification.md。
"""
import json
import os
import sys
import time
from io import BytesIO
from zipfile import ZipFile

import fitz
import httpx
from docx import Document
from pptx import Presentation

BASE = os.getenv("SMOKE_BASE_URL", "http://127.0.0.1:8000/api/v1").rstrip("/")
client = httpx.Client(timeout=120, trust_env=False)
passed, failed = 0, 0


def check(name: str, cond: bool, detail: str = ""):
    global passed, failed
    if cond:
        passed += 1
        print(f"  ✓ {name}")
    else:
        failed += 1
        print(f"  ✗ {name}  {detail}")


def login(username: str, password: str) -> str:
    r = client.post(f"{BASE}/auth/login", json={"username": username, "password": password})
    assert r.json()["code"] == 0, r.text
    return r.json()["data"]["access_token"]


def auth(token: str):
    return {"Authorization": f"Bearer {token}"}


print("== 1. 登录与鉴权 ==")
admin = login("admin", "admin123")
t1 = login("teacher01", "123456")
t2 = login("teacher02", "123456")
s1 = login("20230001", "123456")
s6 = login("20230006", "123456")
check("三角色登录", all([admin, t1, t2, s1, s6]))

r = client.get(f"{BASE}/auth/profile", headers=auth(s1))
check("学生资料", r.json()["data"]["role"] == "STUDENT")

r = client.get(f"{BASE}/admin/users/STUDENT", headers=auth(s1))
check("RBAC: 学生访问用户管理被拒", r.json()["code"] == 40300, r.text)

r = client.post(f"{BASE}/auth/login", json={"username": "admin", "password": "wrong"})
check("错误密码被拒", r.json()["code"] == 40100)

template_url = f"{BASE}/opening-report/template"
check("匿名用户不能下载开题模板", client.get(template_url).status_code == 401)
weekly_url = f"{BASE}/guidance-records/template"
check("匿名用户不能下载周报模板", client.get(weekly_url).status_code == 401)
school_name = client.get(f"{BASE}/config/public").json()["data"]["school_name"].strip()
for role, token in (("学生未选题", s6), ("教师", t1), ("管理员", admin)):
    template = client.get(template_url, headers=auth(token))
    check(f"{role}可下载开题模板", template.status_code == 200
          and template.headers.get("content-disposition", "").startswith("attachment")
          and "no-store" in template.headers.get("cache-control", ""))
    if template.status_code == 200:
        outline = Document(BytesIO(template.content))
        check(f"{role}的模板仅含学校抬头和七个一级标题",
              outline.paragraphs[0].text == f"{school_name}毕业论文（设计）开题报告"
              and len(outline.paragraphs) == 8 and not outline.tables
              and all(p.style.name == "Heading 1" for p in outline.paragraphs[1:]))

    weekly = client.get(weekly_url, headers=auth(token))
    check(f"{role}可下载周报模板", weekly.status_code == 200
          and weekly.headers.get("content-disposition", "").startswith("attachment")
          and "no-store" in weekly.headers.get("cache-control", ""))
    if weekly.status_code == 200:
        log = Document(BytesIO(weekly.content))
        check(f"{role}的周报模板包含当前校名和两份空白指导日志",
              log.paragraphs[0].text == f"{school_name}毕业设计指导日志"
              and len(log.tables) == 2
              and all(len(t.rows) == 4 and len(t.columns) == 2 for t in log.tables)
              and all(not row.cells[1].text.strip() for t in log.tables for row in t.rows))

print("== 2. 题目与选题 ==")
r = client.get(f"{BASE}/topics", headers=auth(s6), params={"page_size": 10})
topics = r.json()["data"]["items"]
check("题目中心列表", r.json()["code"] == 0 and len(topics) >= 3)
selection_topic = next(t for t in topics if t["max_students"] == 1 and t["approved_count"] == 0)
other_topic = next(t for t in topics if t["id"] != selection_topic["id"])

r = client.post(f"{BASE}/student/selections", headers=auth(s6),
                json={"topic_id": selection_topic["id"], "reason": "我对推荐算法方向有浓厚兴趣并完成了相关课程设计。"})
check("学生6申请选题", r.json()["code"] == 0, r.text)

r = client.post(f"{BASE}/student/selections", headers=auth(s6),
                json={"topic_id": other_topic["id"], "reason": "再次申请另一个题目测试并发约束。" * 2})
check("重复选题被拒(场景: 选题审核中再选题)", r.json()["code"] == 40001, r.text)

# teacher02 的待审列表不应出现 teacher01 题目的选题(对象级隔离)
r = client.get(f"{BASE}/teacher/selections?status=PENDING", headers=auth(t2))
t2_items = r.json()["data"]["items"]
check("教师2待审列表不含教师1的选题", all(i["teacher_id"] == 2 for i in t2_items), r.text[:200])

print("== 3. 阶段状态机强校验(场景1/2/4) ==")
r = client.get(f"{BASE}/student/opening-report", headers=auth(s6))
check("未选题学生查询开题(空)", r.json()["code"] == 0 and r.json()["data"]["status"] == "NOT_SUBMITTED")

r = client.post(f"{BASE}/student/opening-report/submit", headers=auth(s6))
check("未选题提交开题被拒(场景1)", r.json()["code"] == 40001, r.text)

r = client.post(f"{BASE}/student/midterm", headers=auth(s6), data={"expected_draft": "0" * 64},
                files={"file": ("中期报告.txt", b"midterm", "text/plain")})
check("未开题提交中期被拒(场景4)", r.json()["code"] == 40001, r.text)

print("== 4. 对象级数据权限(场景5) ==")
# teacher02 访问 teacher01 学生(20230001)的开题材料 → 拒绝
r = client.get(f"{BASE}/teacher/opening-reports", headers=auth(t1))
openings = r.json()["data"]["items"]
target = next((o for o in openings if o["student_no"] == "20230001"), None)
check("教师1能看到自己学生的开题", target is not None)
if target:
    r = client.get(f"{BASE}/teacher/opening-reports/{target['id']}", headers=auth(t2))
    # P1-A §8: 该场次答辩评委可拿到只读视图(can_edit=False, is_examiner=True); 非评委仍是 40400。
    # 两种语义都接受, 但"非导师永远不能编辑"这条对象级权限必须在。
    body = r.json()
    ok = body["code"] == 40400 or (body["code"] == 0 and body["data"].get("can_edit") is False
                                   and body["data"].get("is_examiner") is True)
    check("教师2访问教师1学生开题被拒或仅评委只读(场景5)", ok,
          f"status={r.status_code} {r.text[:250]}")

r = client.get(f"{BASE}/teacher/students/progress", headers=auth(t2))
guided = r.json()["data"]["items"]
check("教师2进度列表只含自己已选题的学生", {s["student_no"] for s in guided} == {"20230004"})
for row in guided:
    detail = client.get(f"{BASE}/teacher/students/{row['student_id']}/progress", headers=auth(t2)).json()["data"]
    check("演示中期学生实际通过开题，列表与详情一致", detail["current_stage"] == "MIDTERM"
          and detail["full_lifecycle"][1]["done"] and row["progress_percent"] == detail["progress_percent"]
          and row["risk_level"] == detail["risk_level"])
for path in ("opening-report", "midterm", "final-defense"):
    versions = client.get(f"{BASE}/student/{path}/versions", headers=auth(s1)).json()["data"]
    check(f"演示材料 {path} 版本可追溯", len(versions) == 1 and versions[0]["version_no"] == 1
          and any(versions[0]["content"].values()))

print("== 5. 审核流程推进 ==")
# 教师1 审核 学生6 的选题(通过)
r = client.get(f"{BASE}/teacher/selections?status=PENDING", headers=auth(t1))
pending = r.json()["data"]["items"]
sel6 = next((p for p in pending if p["student_no"] == "20230006"), None)
if sel6 is None:  # 按实际归属切换审核教师, 不依赖题目列表的排序
    r = client.get(f"{BASE}/teacher/selections?status=PENDING", headers=auth(t2))
    sel6 = next((p for p in r.json()["data"]["items"] if p["student_no"] == "20230006"), None)
    approver = t2
else:
    approver = t1
check("找到学生6的待审选题", sel6 is not None)
awaiting = client.get(f"{BASE}/dashboard/home", headers=auth(s6)).json()["data"]
check("选题待审核期间首页不再要求选题", awaiting["next_action"]["route"] == "/student/selection"
      and "等待审核" in awaiting["next_action"]["title"]
      and not any(item["path"] == "/student/topics" for item in awaiting["todo_items"]))
r = client.post(f"{BASE}/teacher/selections/{sel6['id']}/approve", headers=auth(approver), json={"comment": "同意"})
check("选题审核通过", r.json()["code"] == 0, r.text)

# 待审申请与满额关闭是两个不同的分支，使用不同学生检查，防止任意非零错误码蒙混过关。
s5 = login("20230005", "123456")
work5 = client.get(f"{BASE}/dashboard/home", headers=auth(s5)).json()["data"]
check("演示待审选题已归属当前学年", "等待审核" in work5["next_action"]["title"]
      and any(item["student_no"] == "20230005" for item in t2_items))
s7 = login("20230007", "123456")
closed = client.get(f"{BASE}/teacher/topics", params={"status": "CLOSED"}, headers=auth(approver)).json()["data"]["items"]
check("最后一个名额通过后题目已关闭", any(item["id"] == selection_topic["id"]
      and item["approved_count"] == item["max_students"] == 1 for item in closed))
r = client.post(f"{BASE}/student/selections", headers=auth(s7),
                json={"topic_id": selection_topic["id"], "reason": "测试名额已满的题目。" * 3})
check("未选题学生申请满额关闭题目被拒", r.json()["code"] == 40400 and "未发布" in r.json()["message"], r.text)

r = client.get(f"{BASE}/student/progress", headers=auth(s6))
check("学生6进度进入开题阶段", r.json()["data"]["current_stage"] == "OPENING", r.text[:300])

print("== 6. RAG 检索(场景7: 学生隔离) ==")
r = client.post(f"{BASE}/ai/rag/query", headers=auth(s1), json={"query": "系统为什么使用Redis作为向量存储?", "top_k": 5})
data = r.json()["data"]
check("RAG检索返回相关chunk", r.json()["code"] == 0 and len(data["chunks"]) > 0, r.text[:300])
check("返回真实检索渠道、材料名与位置，测试向量不冒称语义模型",
      data["vector"] == "hash" and data["keyword"] == "enabled" and "redis" in data["analysis"]["keywords"]
      and all(c["document_name"] and c["chunk_index"] >= 0 and c["channels"] for c in data["chunks"]))
print("    命中:", [(c["section"], round(c["score"], 4)) for c in data["chunks"][:3]])

# 学生6 无知识库 → 不应返回学生1的 chunk
r = client.post(f"{BASE}/ai/rag/query", headers=auth(s6), json={"query": "系统为什么使用Redis作为向量存储?", "top_k": 5})
chunks6 = r.json()["data"]["chunks"]
cross = [c for c in chunks6 if c["document_id"] == 1]
check("学生6检索不到学生1论文(场景7)", len(cross) == 0, str(chunks6[:2]))

print("== 7. AI 模拟答辩全流程 ==")
r = client.post(f"{BASE}/ai/defense/questions/generate", headers=auth(s1))
qs = r.json()["data"]["questions"]
check("生成答辩问题库", r.json()["code"] == 0 and len(qs) >= 15, r.text[:200])

r = client.post(f"{BASE}/ai/defense/sessions?question_count=3", headers=auth(s1))
session_id = r.json()["data"]["session_id"]
r = client.post(f"{BASE}/ai/defense/sessions/{session_id}/start", headers=auth(s1))
first = r.json()["data"]
check("开始答辩返回第一题", r.json()["code"] == 0 and first.get("question"), r.text[:200])
check("开场问题带有可读的材料出处", any(c.get("excerpt") and c.get("document_name") for c in first.get("sources", [])))
print("    第一题:", first["question"][:60])

observations_url = f"{BASE}/ai/defense/sessions/{session_id}/observations"
snapshot = {"run_id": "00000000-0000-4000-8000-000000000001", "no_face": 1, "multiple_faces": 0, "tab_hidden": 2}
check("仅本人可保存练习环境提醒", client.put(observations_url, headers=auth(s6), json=snapshot).status_code == 404)
for _ in range(2):
    check("重传环境统计成功", client.put(observations_url, headers=auth(s1), json=snapshot).status_code == 200)

nxt: dict = {}
for i in range(6):
    q = first["question"] if i == 0 else nxt["question"]
    r = client.post(f"{BASE}/ai/defense/sessions/{session_id}/answer", headers=auth(s1),
                    json={"question": q, "answer": "系统采用Redis Search的向量索引能力, 支持HNSW近似最近邻检索和TAG元数据过滤, "
                                                  "同时Redis已承担缓存与会话职能, 避免引入额外向量数据库组件, 降低了部署复杂度。"})
    ev = r.json()["data"]
    check(f"第{i + 1}轮评价", r.json()["code"] == 0 and ev["scores"]["total"] > 0, r.text[:200])
    r = client.post(f"{BASE}/ai/defense/sessions/{session_id}/next", headers=auth(s1))
    nxt_data = r.json()["data"]
    if nxt_data.get("finished"):
        check("答辩结束并生成报告", "report" in nxt_data and nxt_data["report"].get("overall_score") is not None)
        break
    nxt = nxt_data
    check(f"下一题(第{nxt_data['turn_no']}轮)", bool(nxt_data.get("question")))

r = client.get(f"{BASE}/ai/defense/sessions/{session_id}/report", headers=auth(s1))
check("获取答辩报告", r.json()["code"] == 0 and r.json()["data"].get("overall_score") is not None, r.text[:200])

check("复盘能读回环境提醒，重复上报不增加次数",
      r.json()["data"]["observation_counts"] == {"no_face": 1, "multiple_faces": 0, "tab_hidden": 2})

print("== 8. 进度分析 / SSE ==")

# 教师1 分析学生1 进度
s1_profile = client.get(f"{BASE}/auth/profile", headers=auth(s1)).json()["data"]["profile_id"]
r = client.post(f"{BASE}/ai/progress/student/{s1_profile}/analyse", headers=auth(t1))
check("AI进度分析(教师视角)", r.json()["code"] == 0 and r.json()["data"].get("summary"), r.text[:200])
analysis = r.json()["data"]
detail = client.get(f"{BASE}/teacher/students/{s1_profile}/progress", headers=auth(t1)).json()["data"]
check("分析与进度详情共用风险和行动", analysis["risk_level"] == detail["risk_level"]
      and analysis["teacher_action"]["context"] == detail["teacher_action"]["context"])
check("关闭催交时不生成提醒", analysis["teacher_action"]["can_remind"] or not analysis["recommended_reminder"])
with client.stream("POST", f"{BASE}/ai/progress/student/{s1_profile}/analyse/stream", headers=auth(t1)) as resp:
    body = resp.read().decode()
    check("教师流式分析给出业务快照与结果", resp.status_code == 200 and "event: snapshot" in body
          and "event: result" in body and '"status": "SUCCESS"' in body and "teacher_action" in body)

# 教师2 无权分析教师1的学生
r = client.post(f"{BASE}/ai/progress/student/{s1_profile}/analyse", headers=auth(t2))
check("教师2分析他人学生被拒", r.json()["code"] == 40300, r.text)

with client.stream("POST", f"{BASE}/ai/chat/stream", headers=auth(s1),
                   json={"query": "系统为什么使用Redis作为向量存储?", "persist": True, "agent": True}) as resp:
    events, payloads = [], {}
    for line in resp.iter_lines():
        if line.startswith("event:"):
            events.append(line.split(":", 1)[1].strip())
        if line.startswith("data:"):
            payloads.setdefault(events[-1], []).append(json.loads(line.split(":", 1)[1].strip()))
check("SSE流式问答(meta/delta/done)", events.count("delta") > 0 and "done" in events and "meta" in events, str(events[:5]))
evidence = payloads["citations"][0]
answer = "".join(payloads["delta"])
check("先逐句核验再发送正文，编号对应真实原文",
      events.index("citations") < events.index("delta") and evidence["faithfulness"] in ("verified", "excerpt", "partial")
      and evidence["sources"] and all(f"[{s['index']}]" in answer and s["quotes"] and s["document_id"]
                                      and "content" not in s for s in evidence["sources"]), str(evidence)[:360])
conversation = payloads["conversation"][0]["id"]
messages = client.get(f"{BASE}/ai/conversations/{conversation}/messages", headers=auth(s1)).json()["data"]["messages"]
check("持久会话保留原始编号、证据和核验结论",
      messages[-1]["content"] == answer and messages[-1]["citations"] == evidence
      and messages[-1]["sources"] == evidence["sources"])
check("其他学生不能读取该会话的证据",
      client.get(f"{BASE}/ai/conversations/{conversation}/messages", headers=auth(s6)).json()["code"] == 40400)

print("== 9. Dashboard ==")
r = client.get(f"{BASE}/dashboard/home", headers=auth(admin))
check("管理员首页", r.json()["code"] == 0 and r.json()["data"]["cards"]["student_count"] >= 7)
r = client.get(f"{BASE}/dashboard/stats", headers=auth(admin))
check("管理员统计图表数据", r.json()["code"] == 0 and len(r.json()["data"]["stage_distribution"]) >= 3)
r = client.get(f"{BASE}/dashboard/home", headers=auth(t1))
check("教师首页", r.json()["code"] == 0 and r.json()["data"]["cards"]["student_count"] >= 1)
r = client.get(f"{BASE}/dashboard/stats", headers=auth(s1))
check("学生无权看全局统计", r.json()["code"] == 40300)

print("== 10. 通知与提醒 ==")
r = client.get(f"{BASE}/notifications", headers=auth(s6))
check("通知列表", r.json()["code"] == 0)
draft_url = f"{BASE}/teacher/students/{s1_profile}"
action = client.get(f"{draft_url}/progress", headers=auth(t1)).json()["data"]["teacher_action"]
draft = {"title": "进度沟通", "content": "请核对进度，遇到困难请联系我。", "expected_context": action["context"]}
r = client.post(f"{draft_url}/reminders", headers=auth(t1), json=draft)
check("教师发送提醒", r.json()["code"] == 0, r.text[:200])
r = client.post(f"{draft_url}/reminders", headers=auth(t1), json=draft)
check("旧窗口重复发送被拦截", r.status_code == 409 and r.json()["code"] == 40900)
changed = client.get(f"{draft_url}/progress", headers=auth(t1)).json()["data"]["teacher_action"]
check("最新提醒和版本已更新", changed["last_reminder"]["content"] == draft["content"] and
      changed["context"] != draft["expected_context"])
r = client.get(f"{BASE}/notifications?unread_only=true", headers=auth(s1))
check("学生收到提醒通知", r.json()["data"]["total"] >= 1)

print("== 11. 阶段任务(P1) ==")
from datetime import datetime, timedelta

now_iso = (datetime.now() - timedelta(hours=1)).isoformat(timespec="seconds")
due_ok = (datetime.now() + timedelta(days=7)).isoformat(timespec="seconds")
due_pass = (datetime.now() - timedelta(days=3)).isoformat(timespec="seconds")

r = client.post(f"{BASE}/stage-tasks", headers=auth(t1),
                json={"academic_year": "2025-2026", "stage": "OPENING", "title": "提交开题报告并完成文献综述",
                      "description": "请在截止前完成开题报告提交", "requirements": ["开题报告", "文献综述"],
                      "opens_at": now_iso, "due_at": due_ok, "late_policy": "ALLOW",
                      # D59: 创建缺省进草稿态, 只有显式 PUBLISHED 才经状态机发布, 学生侧 /mine 只列已发布任务
                      "status": "PUBLISHED"})
check("教师创建阶段任务", r.json()["code"] == 0, r.text[:200])
task_id = r.json()["data"]["id"]

r = client.put(f"{BASE}/stage-tasks/{task_id}", headers=auth(t1),
               json={"academic_year": "2025-2026", "stage": "OPENING", "title": "提交开题报告并完成文献综述(修订)",
                     "description": "补充文献综述要求", "requirements": ["开题报告", "文献综述", "技术路线图"],
                     "opens_at": now_iso, "due_at": due_ok, "late_policy": "ALLOW"})
check("教师修改任务(版本化)", r.json()["code"] == 0 and r.json()["data"]["current_version"] == 2, r.text[:200])
r = client.post(f"{BASE}/stage-tasks/{task_id}/remind", headers=auth(t1), json={"content": "请补齐开题报告并及时提交，完整提醒验收。"})
check("任务提醒真实发送给待提交的本人指导学生", r.json()["code"] == 0 and r.json()["data"]["sent"] >= 1, r.text[:200])
s2 = login("20230002", "123456")
r = client.get(f"{BASE}/notifications", headers=auth(s2), params={"page_size": 100})
check("学生端读回任务提醒", any(n.get("business_id") == task_id and "完整提醒验收" in (n.get("content") or "")
                             for n in r.json()["data"]["items"]), r.text[:200])
r = client.post(f"{BASE}/stage-tasks/{task_id}/remind", headers=auth(t2), json={"content": "他人任务越权提醒测试"})
check("其他教师不可代发他人任务提醒", r.json()["code"] == 40300, r.text[:200])

r = client.post(f"{BASE}/stage-tasks", headers=auth(t1),
                json={"academic_year": "2025-2026", "stage": "OPENING", "title": "逾期示例任务",
                      "requirements": ["开题报告"],
                      "opens_at": (datetime.now() - timedelta(days=7)).isoformat(timespec="seconds"),
                      "due_at": due_pass,
                      "status": "PUBLISHED"})
check("创建合法逾期任务", r.json()["code"] == 0, r.text[:200])
overdue_task_id = r.json()["data"]["id"]

r = client.get(f"{BASE}/stage-tasks/mine", headers=auth(s2))
my_tasks = r.json()["data"]["tasks"]
check("学生待办包含所属学年任务", r.json()["code"] == 0 and any(t["id"] == task_id for t in my_tasks), r.text[:300])
overdue_item = next((t for t in my_tasks if t["id"] == overdue_task_id), None)
check("逾期任务被标记", overdue_item is not None and overdue_item["overdue"] is True)
rev_item = next((t for t in my_tasks if t["id"] == task_id), None)
check("待办携带服务端材料状态", rev_item is not None and rev_item["material_status"] in ("NOT_SUBMITTED", "DRAFT"), str(rev_item)[:200])

r = client.get(f"{BASE}/stage-tasks", headers=auth(s6))
check("学生无权查看任务配置列表", r.json()["code"] == 40300, r.text[:120])

print("== 12. 答辩排期(P1) ==")
r = client.get(f"{BASE}/student/progress", headers=auth(s6))
cycle6 = r.json()["data"]["formal_defense"]["cycle_id"]
check("学生6流程实例存在", cycle6 is not None, r.text[:300])

start1 = (datetime.now() + timedelta(hours=2)).isoformat(timespec="seconds")
end1 = (datetime.now() + timedelta(hours=4)).isoformat(timespec="seconds")
r = client.post(f"{BASE}/defense-sessions", headers=auth(admin),
                json={"academic_year": "2025-2026", "stage": "FINAL", "title": "终期答辩第3场(冒烟)",
                      "starts_at": start1, "ends_at": end1, "location": "教学楼C-401", "capacity": 5})
check("管理员创建场次草稿", r.json()["code"] == 0, r.text[:200])
S1 = r.json()["data"]["id"]

r = client.post(f"{BASE}/defense-sessions/{S1}/publish", headers=auth(admin))
check("无评委发布被拒", r.json()["code"] != 0, r.text[:200])

r = client.post(f"{BASE}/defense-sessions/{S1}/examiners", headers=auth(admin), json={"teacher_id": 1, "examiner_role": "CHAIR"})
check("分配评委主席", r.json()["code"] == 0, r.text[:200])
r = client.post(f"{BASE}/defense-sessions/{S1}/examiners", headers=auth(admin), json={"teacher_id": 2})
check("分配评委", r.json()["code"] == 0)

r = client.post(f"{BASE}/defense-sessions/{S1}/validate", headers=auth(admin))
check("冲突校验通过", r.json()["data"]["pass"] is True, r.text[:200])

r = client.post(f"{BASE}/defense-sessions/{S1}/publish", headers=auth(admin))
check("场次发布成功", r.json()["code"] == 0 and r.json()["data"]["status"] == "PUBLISHED", r.text[:200])

# 同场地时间重叠 → 发布必须被拒
r = client.post(f"{BASE}/defense-sessions", headers=auth(admin),
                json={"academic_year": "2025-2026", "stage": "MIDTERM", "title": "冲突场次",
                      "starts_at": (datetime.now() + timedelta(hours=3)).isoformat(timespec="seconds"),
                      "ends_at": (datetime.now() + timedelta(hours=5)).isoformat(timespec="seconds"),
                      "location": "教学楼C-401", "capacity": 5})
S_bad = r.json()["data"]["id"]
r = client.post(f"{BASE}/defense-sessions/{S_bad}/publish", headers=auth(admin))
check("场地冲突发布被拒(P1验收)", r.json()["code"] == 40900, r.text[:200])

# 排入学生6 → 已发布场次改期留痕
r = client.post(f"{BASE}/defense-sessions/{S1}/assignments", headers=auth(admin), json={"cycle_ids": [cycle6]})
check("学生排入场次", r.json()["code"] == 0, r.text[:200])

r = client.get(f"{BASE}/defense-sessions/{S1}", headers=auth(admin))
rev = r.json()["data"]["revision"]
new_start = (datetime.now() - timedelta(hours=23)).isoformat(timespec="seconds")
new_end = (datetime.now() - timedelta(hours=21)).isoformat(timespec="seconds")
r = client.patch(f"{BASE}/defense-sessions/{S1}", headers=auth(admin),
                 json={"starts_at": new_start, "ends_at": new_end, "revision": rev, "change_reason": "教室调整"})
check("已发布场次改期成功", r.json()["code"] == 0, r.text[:200])
r = client.patch(f"{BASE}/defense-sessions/{S1}", headers=auth(admin),
                 json={"starts_at": new_start, "revision": rev, "change_reason": "旧版本号"})
check("乐观锁拦截并发修改", r.json()["code"] == 40900, r.text[:150])

r = client.get(f"{BASE}/defense-sessions/mine", headers=auth(s6))
mine = r.json()["data"]
my_seat = next((x for x in mine if x["id"] == S1), None)
check("学生仅看到自己相关场次", my_seat is not None and my_seat["assignment"]["cycle_id"] == cycle6, r.text[:200])
check("学生看到改期后最新时间", my_seat and my_seat["starts_at"] == new_start, str(my_seat)[:150] if my_seat else "")
check("改期留痕可查", my_seat and len(my_seat["changes"]) >= 1)

r = client.get(f"{BASE}/defense-sessions/mine", headers=auth(t1))
check("评委看到被指派场次", any(x["id"] == S1 for x in r.json()["data"]))

print("== 13. 评审与成绩闭环(P2) ==")
r = client.get(f"{BASE}/defense-assignments/mine", headers=auth(t1))
queue = [x for x in r.json()["data"] if x["session"]["id"] == S1]
check("评委评审队列包含新席位", len(queue) == 1, r.text[:300])
seat6 = queue[0]["id"] if queue else None

# 越权: 教师尝试访问其未指派场次的评审(teacher02 对草稿场次无权)
r = client.post(f"{BASE}/defense-sessions", headers=auth(admin),
                json={"academic_year": "2025-2026", "stage": "MIDTERM", "title": "仅教师1的场次",
                      "starts_at": (datetime.now() + timedelta(hours=100)).isoformat(timespec="seconds"),
                      "ends_at": (datetime.now() + timedelta(hours=102)).isoformat(timespec="seconds"),
                      "location": "教学楼D-101", "capacity": 5})
S3 = r.json()["data"]["id"]
client.post(f"{BASE}/defense-sessions/{S3}/examiners", headers=auth(admin), json={"teacher_id": 1, "examiner_role": "CHAIR"})
r = client.post(f"{BASE}/defense-sessions/{S3}/assignments", headers=auth(admin), json={"cycle_ids": [cycle6]})
seat_s3 = r.json()["data"]["added"][0] if r.json()["code"] == 0 else None
r = client.get(f"{BASE}/defense-assignments/{seat_s3}/review", headers=auth(t2))
check("非指派评委访问评审被拒(P2验收)", r.json()["code"] == 40300, r.text[:150])
r = client.get(f"{BASE}/defense-assignments/{seat6}/review", headers=auth(t1))
check("被指派评委可见授权材料", r.json()["code"] == 0 and "materials" in r.json()["data"], r.text[:200])
rubric_weights = r.json()["data"]["rubric"]["weights"]
check("返回启用评分表", rubric_weights and len(rubric_weights) == 3)

scores_ok = {"报告质量": 90, "系统实现": 88, "答辩表现": 86}
r = client.post(f"{BASE}/defense-assignments/{seat6}/scores/submit", headers=auth(t1), json={"scores": scores_ok})
check("未开场不能提交正式评分", r.json()["code"] == 40003, r.text[:150])
r = client.post(f"{BASE}/defense-sessions/{S1}/start", headers=auth(admin))
check("管理员开始已到时间的答辩", r.json()["code"] == 0, r.text[:150])
r = client.put(f"{BASE}/defense-assignments/{seat6}/review", headers=auth(t1), json={"scores": scores_ok, "comment": "暂存"})
check("评委暂存草稿", r.json()["code"] == 0, r.text[:200])
r = client.post(f"{BASE}/defense-assignments/{seat6}/scores/submit", headers=auth(t1), json={"scores": scores_ok, "comment": "完成度高"})
check("评委提交评分锁定", r.json()["code"] == 0 and r.json()["data"]["status"] == "SUBMITTED", r.text[:200])
r = client.post(f"{BASE}/defense-assignments/{seat6}/scores/submit", headers=auth(t1), json={"scores": scores_ok})
check("重复提交有效评分被拒", r.json()["code"] != 0, r.text[:150])

r = client.get(f"{BASE}/defense-results", headers=auth(admin), params={"session_id": S1})
check("成绩复核列表含待汇总席位", any(item["id"] == seat6 and item["result"] is None and item["score_count"] > 0
                                  for item in r.json()["data"]), r.text[:150])
r = client.post(f"{BASE}/defense-results/generate", headers=auth(admin), json={"assignment_id": seat6})
result_id = r.json()["data"]["id"]
r = client.post(f"{BASE}/defense-results/{result_id}/publish", headers=auth(admin))
check("未到场不能发布结论", r.json()["code"] != 0, r.text[:150])
client.post(f"{BASE}/defense-assignments/{seat6}/seat", headers=auth(admin), json={"seat_status": "ATTENDED"})
r = client.post(f"{BASE}/defense-results/{result_id}/publish", headers=auth(admin))
check("评委人数不足不能发布结论(P2验收)", r.json()["code"] != 0 and "不足" in r.json()["message"], r.text[:200])

r = client.post(f"{BASE}/defense-assignments/{seat6}/scores/submit", headers=auth(t2),
                json={"scores": {"报告质量": 84, "系统实现": 82, "答辩表现": 80}, "comment": "整体良好"})
check("第二位评委提交评分", r.json()["code"] == 0, r.text[:200])

r = client.get(f"{BASE}/defense-results/{result_id}/preview", headers=auth(admin))
preview = r.json()["data"]
expected = round((90 + 84) / 2 * 0.3 + (88 + 82) / 2 * 0.4 + (86 + 80) / 2 * 0.3)
check("服务端复算汇总正确(可复算)", preview["score"] == expected, f"got {preview['score']} expect {expected}")
check("复算与原始评分一致", preview["valid_count"] == 2 and preview["publishable"] is True)

r = client.post(f"{BASE}/defense-results/{result_id}/publish", headers=auth(admin))
check("正式结论发布成功", r.json()["code"] == 0 and r.json()["data"]["status"] == "PUBLISHED", r.text[:200])
r = client.get(f"{BASE}/defense-sessions/mine", headers=auth(s6))
seat_view = next((x for x in r.json()["data"] if x["id"] == S1), None)
check("学生查看已发布结论", seat_view and seat_view["result"] and seat_view["result"]["score"] == expected, str(seat_view)[:250] if seat_view else "")
r = client.post(f"{BASE}/defense-results/{result_id}/withdraw", headers=auth(admin), json={"reason": "汇总复核"})
check("撤回结论留痕", r.json()["code"] == 0, r.text[:150])
r = client.get(f"{BASE}/defense-sessions/mine", headers=auth(s6))
seat_view = next((x for x in r.json()["data"] if x["id"] == S1), None)
check("撤回后学生端显示复核中", seat_view and seat_view["result"] and seat_view["result"]["status"] == "WITHDRAWN")

print("== 14. 成果归档与文件权限(P3) ==")
r = client.get(f"{BASE}/archive-packages", headers=auth(s1))
pkgs = r.json()["data"]["items"]
check("学生可见本人归档", any(p["cycle_id"] == 1 for p in pkgs), r.text[:200])
pkg1 = next((p for p in pkgs if p["cycle_id"] == 1), None)
r = client.get(f"{BASE}/archive-packages/{pkg1['id']}", headers=auth(s1))
pkg_detail = r.json()["data"]
thesis_file_id = pkg_detail["files"][0]["file_id"] if pkg_detail["files"] else None
check("归档文件快照含哈希", bool(pkg_detail["files"]) and bool(pkg_detail["files"][0]["sha256"]))

r = client.get(f"{BASE}/archive-packages", headers=auth(s6))
check("未公开归档对他人不可见(P3验收)", not any(p["cycle_id"] == 1 for p in r.json()["data"]["items"]), r.text[:300])

r = client.get(f"{BASE}/files/{thesis_file_id}/download", headers=auth(s6))
check("私有论文文件直链下载被拒(P3验收)", r.status_code == 403 and r.json().get("code") == 40300, r.text[:150])
r = client.get(f"{BASE}/files/{thesis_file_id}/download", headers=auth(s1))
check("作者本人可下载", r.status_code == 200 and r.headers.get("content-type", "").startswith(("application/octet-stream", "text/markdown", "application/md", "text/plain")), str(r.status_code))

r = client.get(f"{BASE}/archive-files/{pkg_detail['files'][0]['id']}/download", headers=auth(s6))
check("未授权归档下载被拒", r.status_code == 403 and r.json().get("code") == 40300, r.text[:150])
r = client.get(f"{BASE}/archive-files/{pkg_detail['files'][0]['id']}/preview", headers=auth(s6), params={"pdf_page": 1})
check("按页预览依然受归档授权限制", r.status_code == 403 and r.json().get("code") == 40300)

r = client.post(f"{BASE}/archive-packages/{pkg1['id']}/consent", headers=auth(s1), json={"visibility": "FULL_TEXT"})
check("作者授权公开全文", r.json()["code"] == 0, r.text[:150])
r = client.get(f"{BASE}/archive-packages", headers=auth(s6))
check("授权后他人可检索到", any(p["cycle_id"] == 1 for p in r.json()["data"]["items"]), r.text[:300])
r = client.get(f"{BASE}/archive-files/{pkg_detail['files'][0]['id']}/download", headers=auth(s6))
check("授权后他人可下载全文", r.status_code == 200 and b"LangChain" in r.content, str(r.status_code))
r = client.delete(f"{BASE}/archive-packages/{pkg1['id']}/consent", headers=auth(s1))
check("作者撤回公开", r.json()["code"] == 0)
r = client.get(f"{BASE}/archive-files/{pkg_detail['files'][0]['id']}/download", headers=auth(s6))
check("撤回后下载立即失效(P3验收)", r.status_code == 403 and r.json().get("code") == 40300, r.text[:150])
r = client.get(f"{BASE}/archive-packages", headers=auth(s6))
check("撤回后检索失效", not any(p["cycle_id"] == 1 for p in r.json()["data"]["items"]), r.text[:200])

r = client.get(f"{BASE}/dashboard/defense-stats", headers=auth(admin))
stats = r.json()["data"]
check("答辩运营统计(P4)", r.json()["code"] == 0 and "archive_rate" in stats and "pending_review" in stats, r.text[:300])
r = client.get(f"{BASE}/dashboard/defense-stats", headers=auth(s1))
check("学生无权看运营统计", r.json()["code"] == 40300)

print("== 15. 系统配置 / 逾期扫描(八十五/八十六章) ==")
r = client.get(f"{BASE}/config/public")
check("公开配置默认值", r.json()["data"]["system_name"] == "毕业设计管理系统", r.text[:120])
r = client.put(f"{BASE}/admin/system-configs", headers=auth(admin),
               json={"items": {"system_name": "验收专用系统名", "ai_defense_enabled": "false"}})
check("管理员更新配置", r.json()["code"] == 0, r.text[:150])
r = client.get(f"{BASE}/config/public")
check("配置即时生效(缓存失效)", r.json()["data"]["system_name"] == "验收专用系统名"
      and r.json()["data"]["ai_defense_enabled"] is False, r.text[:150])
r = client.post(f"{BASE}/ai/rag/query", headers=auth(s1), json={"query": "状态机包含哪几个阶段"})
check("AI 总开关关闭后拦截调用", r.status_code == 403 and r.json()["code"] == 40300, r.text[:150])
r = client.put(f"{BASE}/admin/system-configs", headers=auth(admin),
               json={"items": {"system_name": "毕业设计管理系统", "ai_defense_enabled": "true", "not_a_key": "1"}})
check("未知配置项整体拒绝", r.json()["code"] == 40001, r.text[:150])
r = client.put(f"{BASE}/admin/system-configs", headers=auth(admin), json={"items": {"max_upload_size_mb": "abc"}})
check("非法数值被拒绝", r.json()["code"] == 40001, r.text[:150])
r = client.get(f"{BASE}/config/public")
check("拒绝后配置未变", r.json()["data"]["system_name"] == "验收专用系统名", r.text[:120])
r = client.put(f"{BASE}/admin/system-configs", headers=auth(admin),
               json={"items": {"system_name": "毕业设计管理系统", "ai_defense_enabled": "true"}})
check("恢复系统名称与AI开关", r.json()["code"] == 0)

r = client.post(f"{BASE}/admin/progress/overdue-scan", headers=auth(admin))
summary = r.json()["data"]
check("逾期风险扫描可触发", r.json()["code"] == 0 and summary["scanned"] >= 1, r.text[:200])
r = client.post(f"{BASE}/admin/progress/overdue-scan", headers=auth(s1))
check("学生无权触发扫描", r.json()["code"] == 40300)

print("== 16. 学年配置 / 选题时间窗 / AI调用日志(八十四/七十七章) ==")
r = client.get(f"{BASE}/admin/academic-schedules?page=1&page_size=100", headers=auth(admin))
data = r.json()["data"]
schedules = data["items"] if isinstance(data, dict) else data
check("学年配置列表可查", r.json()["code"] == 0 and len(schedules) >= 1, r.text[:150])
check("学年配置列表分页契约", isinstance(data, dict) and data["total"] >= len(schedules), str(data)[:150])
check("同一时间仅一个激活学年", sum(1 for s in schedules if s["is_active"]) == 1)
origin = next((s for s in schedules if s["is_active"]), None)
check("存在激活学年配置", origin is not None)

r = client.post(f"{BASE}/admin/academic-schedules", headers=auth(admin),
                json={"academic_year": "2099-2100", "windows": {
                    "opening_start": "2100-01-10T00:00:00", "opening_end": "2100-01-01T00:00:00"}})
check("阶段开始晚于结束被拒", r.json()["code"] == 40002, r.text[:150])
r = client.post(f"{BASE}/admin/academic-schedules", headers=auth(admin),
                json={"academic_year": origin["academic_year"], "windows": {}})
check("重复学年配置被拒", r.json()["code"] == 40002, r.text[:150])

# 激活一个选题窗口早已关闭的学年 → 学生选题应被时间窗拦截
r = client.post(f"{BASE}/admin/academic-schedules", headers=auth(admin),
                json={"academic_year": "2099-2100", "is_active": True,
                      "windows": {"selection_end": "2000-01-01T00:00:00"}})
check("创建并激活新学年", r.json()["code"] == 0, r.text[:150])
r = client.get(f"{BASE}/academic-schedule/years", headers=auth(t1))
year_options = r.json()["data"]
check("教师可获取服务端动态学年选项", r.json()["code"] == 0 and year_options["active_year"] == "2099-2100")
check("学年选项保留历史业务学年", origin["academic_year"] in year_options["years"])
r = client.post(f"{BASE}/student/selections", headers=auth(s7),
                json={"topic_id": 1, "reason": "时间窗校验冒烟测试: 我对RAG方向有浓厚兴趣。"})
check("选题窗口外提交被拒(40003)", r.json()["code"] == 40003, r.text[:150])

# 恢复原学年激活, 原窗口原样写回
restore = {"academic_year": origin["academic_year"], "is_active": True,
           "windows": {k: origin[k] for k in origin if k.endswith(("_start", "_end")) and origin[k]}}
r = client.put(f"{BASE}/admin/academic-schedules/{origin['id']}", headers=auth(admin), json=restore)
check("恢复原学年激活", r.json()["code"] == 0 and r.json()["data"]["is_active"] is True, r.text[:150])
r = client.get(f"{BASE}/admin/academic-schedules?page=1&page_size=100", headers=auth(admin))
after = r.json()["data"]["items"]
check("激活切换后仍唯一生效",
      sum(1 for s in after if s["is_active"]) == 1
      and next(s for s in after if s["is_active"])["academic_year"] == origin["academic_year"])
r = client.get(f"{BASE}/academic-schedule/active", headers=auth(s1))
check("登录用户可读当前学年", r.json()["code"] == 0 and r.json()["data"]["academic_year"] == origin["academic_year"],
      r.text[:150])
r = client.get(f"{BASE}/admin/academic-schedules", headers=auth(s1))
check("学生无权管理学年配置", r.json()["code"] == 40300)

r = client.get(f"{BASE}/admin/ai-usage-logs?page_size=5", headers=auth(admin))
usage = r.json()["data"]
check("AI调用日志可查询", r.json()["code"] == 0 and usage["total"] >= 1, r.text[:200])
check("汇总与明细一致", usage["summary"]["calls"] == usage["total"]
      and usage["summary"]["input_tokens"] + usage["summary"]["output_tokens"] > 0)
first = usage["list"][0] if usage["list"] else {}
check("明细含场景/模型/Token/耗时", all(k in first for k in ("scene_label", "model", "input_tokens", "latency_ms")))
r = client.get(f"{BASE}/admin/ai-usage-logs?scene=GENERATE_QUESTIONS", headers=auth(admin))
scene_rows = r.json()["data"]["list"]
check("场景筛选生效", all(i["scene"] == "GENERATE_QUESTIONS" for i in scene_rows) and len(scene_rows) >= 1,
      r.text[:150])
r = client.get(f"{BASE}/admin/ai-usage-logs", headers=auth(t1))
check("教师无权查看AI调用日志", r.json()["code"] == 40300)

print("== 17. Prompt 配置 / AI 模型信息(七十三/八十五章) ==")
r = client.get(f"{BASE}/admin/ai-prompts", headers=auth(admin))
prompts = r.json()["data"]
check("Prompt 场景清单(注册表为准)", r.json()["code"] == 0 and len(prompts) >= 7
      and all(p["source"] == "BUILT_IN" for p in prompts), r.text[:200])
by_code = {p["code"]: p for p in prompts}
check("场景含描述与安全声明标记", by_code["RAG_ANSWER"]["untrusted"] is True
      and by_code["DEFENSE_REPORT"]["untrusted"] is False)

custom = "你是冒烟测试专用评价教师, 评分维度不变, 只输出 JSON。"
r = client.put(f"{BASE}/admin/ai-prompts/DEFENSE_EVALUATE_ANSWER", headers=auth(admin),
               json={"system_prompt": custom})
check("覆盖 Prompt 产生 v1", r.json()["code"] == 0 and r.json()["data"]["version"] == 1, r.text[:150])
r = client.get(f"{BASE}/admin/ai-prompts", headers=auth(admin))
row = next(p for p in r.json()["data"] if p["code"] == "DEFENSE_EVALUATE_ANSWER")
check("清单反映自定义来源与内容", row["source"] == "DB" and custom[:12] in row["system_prompt"])
r = client.put(f"{BASE}/admin/ai-prompts/DEFENSE_EVALUATE_ANSWER", headers=auth(admin),
               json={"system_prompt": custom + "补充规则。"})
check("再次修改变为 v2", r.json()["data"]["version"] == 2)
r = client.put(f"{BASE}/admin/ai-prompts/RAG_ANSWER", headers=auth(admin), json={"system_prompt": "太短"})
check("过短内容被拒", r.json()["code"] == 40002, r.text[:150])
r = client.put(f"{BASE}/admin/ai-prompts/NOT_A_SCENE", headers=auth(admin), json={"system_prompt": custom})
check("未知场景被拒", r.json()["code"] == 40400, r.text[:150])
r = client.post(f"{BASE}/admin/ai-prompts/DEFENSE_EVALUATE_ANSWER/status", headers=auth(admin),
                json={"enabled": False})
check("停用后回退内置默认", r.json()["code"] == 0)
r = client.get(f"{BASE}/admin/ai-prompts", headers=auth(admin))
row = next(p for p in r.json()["data"] if p["code"] == "DEFENSE_EVALUATE_ANSWER")
check("停用场景来源回内置", row["source"] == "BUILT_IN" and row["enabled"] is False)
r = client.get(f"{BASE}/admin/ai-prompts/DEFENSE_EVALUATE_ANSWER/versions", headers=auth(admin))
versions = r.json()["data"]
check("版本历史倒序留痕", r.json()["code"] == 0 and len(versions) == 3
      and versions[0]["action"] == "STATUS" and versions[-1]["action"] == "UPDATE", r.text[:200])
r = client.post(f"{BASE}/admin/ai-prompts/DEFENSE_EVALUATE_ANSWER/reset", headers=auth(admin))
check("重置恢复内置默认", r.json()["code"] == 0 and r.json()["data"]["version"] == 3, r.text[:150])
r = client.get(f"{BASE}/admin/ai-prompts", headers=auth(admin))
row = next(p for p in r.json()["data"] if p["code"] == "DEFENSE_EVALUATE_ANSWER")
# D69: 重置只改内容、不动 status —— 该场景此前已停用, 所以重置后仍是"回退内置"
check("重置后内容与内置一致(停用态仍回退内置)",
      row["source"] == "BUILT_IN" and "模拟答辩教师" in row["system_prompt"])
r = client.post(f"{BASE}/admin/ai-prompts/DEFENSE_EVALUATE_ANSWER/status",
                headers=auth(admin), json={"enabled": True})
check("显式启用成功", r.json()["code"] == 0, r.text[:150])
r = client.get(f"{BASE}/admin/ai-prompts", headers=auth(admin))
row = next(p for p in r.json()["data"] if p["code"] == "DEFENSE_EVALUATE_ANSWER")
check("启用后 source=DB 且内容为重置后的内置文本",
      row["source"] == "DB" and "模拟答辩教师" in row["system_prompt"])
r = client.get(f"{BASE}/admin/ai-prompts", headers=auth(s1))
check("学生无权管理 Prompt", r.json()["code"] == 40300)
r = client.put(f"{BASE}/admin/ai-prompts/RAG_ANSWER", headers=auth(t1), json={"system_prompt": custom})
check("教师无权修改 Prompt", r.json()["code"] == 40300)

r = client.post(f"{BASE}/ai/rag/query", headers=auth(s1), json={"query": "系统使用了哪些状态码"})
check("自定义/重置后 AI 链路仍可用", r.json()["code"] == 0, r.text[:200])

print("== 16b. AI 服务配置(P11: 供应商 + 绑定, 不再接受环境变量) ==")
r = client.get(f"{BASE}/admin/ai/presets", headers=auth(admin))
presets = r.json()["data"]
check("供应商预设可查", r.json()["code"] == 0 and len(presets) >= 5
      and all({"kind", "label", "base_url", "needs_key", "models"} <= set(p) for p in presets),
      r.text[:200])
check("预设覆盖 ollama 与主流云厂商",
      {"ollama", "openai", "deepseek"} <= {p["kind"] for p in presets})
r = client.get(f"{BASE}/admin/ai/providers", headers=auth(admin))
check("初始无供应商(不读环境变量)", r.json()["code"] == 0 and r.json()["data"] == [], r.text[:200])
r = client.post(f"{BASE}/admin/ai/providers", headers=auth(admin),
                 json={"name": "验收本地", "kind": "ollama", "base_url": "http://127.0.0.1:11434/"})
created = r.json()["data"]
check("新建 ollama 供应商且 base_url 归一", r.json()["code"] == 0
      and created["base_url"] == "http://127.0.0.1:11434" and created["has_key"] is False, r.text[:200])
pid = created["id"]
r = client.post(f"{BASE}/admin/ai/providers", headers=auth(admin),
                 json={"name": "验收云端", "kind": "openai", "base_url": "https://api.example.com/v1",
                       "api_key": "sk-smoke-0123456789abcdef"})
cloud = r.json()["data"]
check("云厂商供应商保存密钥后只回掩码", r.json()["code"] == 0 and cloud["has_key"] is True
      and cloud["openai_base_url"] == "https://api.example.com/v1"
      and "sk-smoke" not in r.text and cloud["key_hint"].endswith("cdef"), r.text[:200])
cloud_id = cloud["id"]
r = client.put(f"{BASE}/admin/ai/bindings", headers=auth(admin),
                json={"chat": {"provider_id": pid, "model": ""}})
check("绑定会话模型必须给模型名", r.json()["code"] != 0 and "模型名" in r.json()["message"], r.text[:200])
r = client.put(f"{BASE}/admin/ai/bindings", headers=auth(admin),
                json={"chat": {"provider_id": pid, "model": "qwen2.5:7b-instruct"}})
bindings = r.json()["data"]
check("绑定会话模型成功", r.json()["code"] == 0
      and bindings["slots"]["chat"]["model"] == "qwen2.5:7b-instruct"
      and bindings["slots"]["chat"]["configured"] is True, r.text[:200])
r = client.get(f"{BASE}/admin/ai-model-info", headers=auth(admin))
info = r.json()["data"]
check("AI 模型信息可查且含绑定", r.json()["code"] == 0
      and info["bindings"]["chat"]["model"] == "qwen2.5:7b-instruct"
      and info["llm_provider"] in ("ollama", "mock"), r.text[:200])
check("模型信息不再暴露旧口径键",
      not ({"ai_llm_model", "llm_model_effective", "llm_openai_mode"} & set(info)))
r = client.delete(f"{BASE}/admin/ai/providers/{pid}", headers=auth(admin))
check("被绑定的供应商不可删除", r.json()["code"] != 0 and "绑定" in r.json()["message"], r.text[:200])
r = client.post(f"{BASE}/admin/ai/providers/{cloud_id}/refresh", headers=auth(admin))
check("刷新模型列表失败也返回可读原因", r.json()["code"] == 0
      and r.json()["data"]["status"] in ("ok", "down", "unauthorized"), r.text[:200])
r = client.put(f"{BASE}/admin/ai/bindings", headers=auth(admin),
                json={"chat": {"provider_id": None, "model": ""}})
check("解绑会话模型", r.json()["code"] == 0
      and r.json()["data"]["slots"]["chat"]["provider_id"] is None, r.text[:200])
r = client.delete(f"{BASE}/admin/ai/providers/{pid}", headers=auth(admin))
check("解绑后可删除供应商", r.json()["code"] == 0, r.text[:200])
client.delete(f"{BASE}/admin/ai/providers/{cloud_id}", headers=auth(admin))
r = client.get(f"{BASE}/admin/ai/providers", headers=auth(admin))
check("清理后供应商为空", r.json()["data"] == [], r.text[:200])
r = client.get(f"{BASE}/admin/ai-model-info", headers=auth(s1))
check("学生无权查看模型信息", r.json()["code"] == 40300)
r = client.get(f"{BASE}/admin/ai/overview", headers=auth(admin))
check("AI 总览可用", r.json()["code"] == 0 and set(r.json()["data"]) >= {"providers", "slots"}, r.text[:200])

print("== 17. 安全硬化验收(P1-B: D11/D13/D21/D22/D23) ==")
# D11: 错误响应必须返回真实 HTTP 状态码, 响应体仍为 {code, message, data}
r = client.get(f"{BASE}/admin/users/STUDENT", headers=auth(s1))
check("D11 权限错误返回 403", r.status_code == 403 and r.json()["code"] == 40300, f"{r.status_code} {r.text[:120]}")
check("D11 错误体结构不变", set(r.json().keys()) == {"code", "message", "data"}, r.text[:120])
r = client.post(f"{BASE}/auth/login", json={"username": "admin", "password": "definitely-wrong"})
check("D11 认证错误返回 401", r.status_code == 401 and r.json()["code"] == 40100, f"{r.status_code} {r.text[:120]}")
r = client.delete(f"{BASE}/admin/users/TEACHER/99999999", headers=auth(admin))
check("D11 资源不存在返回 404", r.status_code == 404 and r.json()["code"] == 40400, f"{r.status_code} {r.text[:120]}")
r = client.get(f"{BASE}/admin/users/UNKNOWN", headers=auth(admin))
check("D11 业务错误返回 400", r.status_code == 400 and r.json()["code"] == 400, f"{r.status_code} {r.text[:120]}")
r = client.get(f"{BASE}/admin/users/TEACHER", headers=auth(admin), params={"page": 0})
check("D11 参数校验错误返回 400(400xx)", r.status_code == 400 and r.json()["code"] == 40002,
      f"{r.status_code} {r.text[:120]}")

# D21: 新建账号密码必填且 >=8 位含字母+数字, 返回 must_change_password
r = client.post(f"{BASE}/admin/users/TEACHER", headers=auth(admin),
                json={"username": "smoke_tmp_teacher", "password": "12345678", "real_name": "临时账号",
                      "role": "TEACHER", "teacher_no": "T-SMOKE-1"})
check("D21 纯数字弱口令被拒", r.status_code == 400 and r.json()["code"] == 40002, f"{r.status_code} {r.text[:150]}")
r = client.post(f"{BASE}/admin/users/TEACHER", headers=auth(admin),
                json={"username": "smoke_tmp_teacher", "real_name": "临时账号", "role": "TEACHER",
                      "teacher_no": "T-SMOKE-1"})
check("D21 密码缺失被拒", r.status_code == 400 and r.json()["code"] == 40002, f"{r.status_code} {r.text[:150]}")
r = client.post(f"{BASE}/admin/users/TEACHER", headers=auth(admin),
                json={"username": "smoke_tmp_teacher", "password": "Smoke12345", "real_name": "临时账号",
                      "role": "TEACHER", "teacher_no": "T-SMOKE-1"})
check("D21 强口令建号并标记 must_change_password",
      r.json()["code"] == 0 and r.json()["data"]["must_change_password"] is True, r.text[:150])
tmp_teacher_id = r.json()["data"]["id"]

# D22: 用户模块操作全部落审计(自动补 method/path/ip)
r = client.get(f"{BASE}/admin/operation-logs", headers=auth(admin),
               params={"module": "USER", "action": "CREATE_USER", "keyword": "smoke_tmp_teacher"})
items = r.json()["data"]["items"]
check("D22 建号写入审计日志", r.json()["code"] == 0 and any(i["result"] == "SUCCESS" for i in items), r.text[:200])
check("D22 审计自动补 method/path/ip",
      bool(items) and all(i["method"] == "POST" and i["path"].endswith("/admin/users/TEACHER") and i["ip"]
                          for i in items), str(items[:1])[:200])
r = client.delete(f"{BASE}/admin/users/TEACHER/{tmp_teacher_id}", headers=auth(admin))
check("D22 删除账号成功", r.json()["code"] == 0, r.text[:150])
r = client.get(f"{BASE}/admin/operation-logs", headers=auth(admin),
               params={"module": "USER", "action": "DELETE_USER", "keyword": "smoke_tmp_teacher"})
check("D22 删除写入审计(SUCCESS)",
      r.json()["code"] == 0 and any(i["result"] == "SUCCESS" for i in r.json()["data"]["items"]), r.text[:200])

# D23: 结果字段始终有值(历史 NULL 由单测覆盖 UNKNOWN)
r = client.get(f"{BASE}/admin/operation-logs", headers=auth(admin), params={"module": "USER"})
check("D23 审计结果字段非空", r.json()["code"] == 0
      and all(i["result"] for i in r.json()["data"]["items"]), r.text[:200])

print("== 18. 上传策略单一来源(P-upload) ==")
r = client.get(f"{BASE}/files/upload-policy", headers=auth(s1))
policy = r.json().get("data") or {}
check("上传策略返回扩展名白名单与大小上限",
      r.json()["code"] == 0 and bool(policy.get("allowed_extensions")) and policy.get("max_upload_size_mb", 0) > 0,
      r.text[:150])
check("演示视频格式(.mp4)在后端白名单内", ".mp4" in policy.get("allowed_extensions", []),
      str(policy.get("allowed_extensions"))[:200])

r = client.post(f"{BASE}/files/upload", headers=auth(s1),
                files={"file": ("demo.mp4", b"\x00\x00\x00\x18ftypmp42" + b"0" * 512, "video/mp4")},
                data={"business_type": "SMOKE", "business_id": "1"})
uploaded = r.json().get("data") or {}
check("媒体文件可上传并回写业务归属",
      r.json()["code"] == 0 and uploaded.get("business_type") == "SMOKE" and uploaded.get("business_id") == 1,
      r.text[:200])

r = client.post(f"{BASE}/files/upload", headers=auth(s1),
                files={"file": ("evil.svg", b"<svg onload=alert(1)></svg>", "image/svg+xml")})
check("可渲染类型(.svg)被拒 40010", r.status_code == 400 and r.json()["code"] == 40010,
      f"{r.status_code} {r.text[:150]}")

print("== 19. 归档自助闭环与孤儿文件清理(P9) ==")
# 迁移 0004 后 archive_package.student_id 为 NOT NULL: 真库上任何构造点漏传都会在此暴露
r = client.get(f"{BASE}/student/archive/eligibility", headers=auth(s1))
elig = r.json().get("data") or {}
check("学生归档资格可查询(含文件清单)",
      r.json()["code"] == 0 and "eligible" in elig and isinstance(elig.get("files"), list),
      r.text[:200])

# seed 里 20230001 的流程已归档(ARCHIVED), 再次提交必须被拒而不是产生第二条记录
r = client.post(f"{BASE}/student/archive/packages", headers=auth(s1),
                json={"files": [{"file_id": 1, "file_role": "THESIS"}]})
check("已完成归档的流程不可重复提交",
      r.status_code == 400 and "已完成归档" in (r.json().get("message") or ""),
      f"{r.status_code} {r.text[:150]}")

# 学院确认只能管理员执行: 学生直接调 approve 必须 403(越权根因是归档包此前无归属列)
r = client.post(f"{BASE}/archive-packages/1/approve", headers=auth(s1), json={"comment": "自己批自己"})
check("学生不可自行确认归档 403", r.status_code == 403 and r.json()["code"] == 40300,
      f"{r.status_code} {r.text[:150]}")

r = client.get(f"{BASE}/archive-packages", headers=auth(admin), params={"status": "PENDING", "page": 1, "page_size": 5})
pending = r.json().get("data") or {}
check("归档列表支持 status 下推且 total 与 items 一致",
      r.json()["code"] == 0 and isinstance(pending.get("items"), list)
      and pending.get("total") == len(pending.get("items") or []),
      r.text[:200])

# 孤儿清理: dry_run 只报数不删, 且能列出可删清单
r = client.post(f"{BASE}/admin/files/gc", headers=auth(admin), params={"retention_days": 7, "dry_run": True})
gc = r.json().get("data") or {}
check("孤儿文件清理 dry_run 返回规模与可删清单",
      r.json()["code"] == 0 and gc.get("dry_run") is True and "deletable" in gc
      and isinstance(gc.get("items"), list),
      r.text[:200])
r = client.post(f"{BASE}/admin/files/gc", headers=auth(s1), params={"dry_run": True})
check("学生不可调用孤儿清理 403", r.status_code == 403 and r.json()["code"] == 40300,
      f"{r.status_code} {r.text[:150]}")
print("== 20. 新学生完整毕业链路(选题至归档, 含自动索引与撤回复核) ==")


def workflow_call(method, path, token, **kwargs):
    response = client.request(method, f"{BASE}{path}", headers=auth(token), **kwargs)
    body = response.json()
    check(f"完整链路 {method} {path}", body["code"] == 0, response.text[:250])
    if body["code"] != 0:
        raise AssertionError(f"完整链路中断: {method} {path}: {body['message']}")
    return body["data"]


def wait_for_index(token, field: str, target: int, label: str) -> dict:
    """轮询次数取决于后台索引速度。每份材料只计一次检查，并核对服务端的练习资格。"""
    deadline = time.monotonic() + 30
    while True:
        response = client.get(f"{BASE}/ai/documents", headers=auth(token), params={"size": 100})
        response.raise_for_status()
        body = response.json()
        if body.get("code") != 0:
            raise AssertionError(f"{label}读取失败: {body.get('message')}")
        doc = next((row for row in body["data"]["items"] if row.get(field) == target), None)
        state = doc["index_status"] if doc else "NOT_FOUND"
        if doc and doc.get("practice_state") == "READY" and doc["practice_eligible"] and state == "SUCCESS":
            check(f"{label}完成索引且可用于本人练习", True)
            return doc
        if (doc and doc.get("practice_state") == "FAILED") or time.monotonic() >= deadline:
            raise AssertionError(f"{label}未就绪，索引状态 {state}，练习状态 {doc.get('practice_state') if doc else None}，原因 {doc.get('error_message') if doc else None}")
        time.sleep(0.5)


# 学生7在 seed 后尚未选题; 整条链路通过实际 HTTP 写入并读回, 不从 ORM 预置中间状态。
year = workflow_call("GET", "/academic-schedule/active", s7)["academic_year"]
tasks_before = workflow_call("GET", "/stage-tasks/mine", s7)
check("选题前也能看到本学年已发布任务", tasks_before["academic_year"] == year and bool(tasks_before["tasks"]))
new_topic = workflow_call("POST", "/teacher/topics", t1, json={
    "title": "完整毕业链路验收题目", "description": "从选题、论文索引到正式评分与归档的验收", "max_students": 1})["id"]
draft_link = workflow_call("GET", "/admin/topics", admin, params={"record_id": new_topic})
check("管理员可从题目待办直达唯一草稿", draft_link["total"] == 1 and draft_link["items"][0]["id"] == new_topic)
workflow_call("POST", f"/teacher/topics/{new_topic}/publish", t1)
teacher_profile = workflow_call("GET", "/auth/profile", t1)["profile_id"]
proposal = workflow_call("POST", "/student/topics/propose", s7, json={
    "teacher_id": teacher_profile, "title": "自拟课题跨角色验收", "description": "验证通知、本人撤回、改选与导师审批互斥。"})
pid = proposal["id"]
check("自拟审批通知直达意向导师的申报单", any(
    n["path"] == f"/teacher/topics?review={pid}" for n in workflow_call("GET", "/notifications", t1)["items"]))
filtered_proposals = workflow_call("GET", "/teacher/topics/proposals", t1, params={"record_id": pid})
check("申报筛选在分页前执行", filtered_proposals["total"] == 1 and filtered_proposals["items"][0]["id"] == pid)
pool = workflow_call("GET", "/admin/selections/unassigned-students", admin, params={"keyword": "20230007"})
check("管理员调剂受待审申报保护", pool["items"][0]["pending_proposal_title"] == proposal["title"])
conflict = client.post(f"{BASE}/student/selections", headers=auth(s7), json={
    "topic_id": new_topic, "reason": "自拟审批中不能同时提交普通申请。"})
check("待审申报和普通选题互斥", conflict.status_code == 409)
workflow_call("POST", f"/student/topics/{pid}/withdraw", s7)
stale_proposal = client.post(f"{BASE}/teacher/topics/{pid}/approve-proposal", headers=auth(t1), json={})
check("教师旧窗口不能对已撤回申报立项", stale_proposal.status_code == 409)
new_selection = workflow_call("POST", "/student/selections", s7, json={
    "topic_id": new_topic, "reason": "我已完成相关技术学习，希望完成全流程毕业设计。"})["id"]
# 使用第二名测试学生竞争同一最后名额，核对筛选后的可见行和真实申请总数。
previous5 = next(row for row in workflow_call("GET", "/student/selections", s5) if row["status"] == "PENDING" and row["is_current"])
workflow_call("POST", f"/student/selections/{previous5['id']}/cancel", s5)
other_apply = workflow_call("POST", "/student/selections", s5, json={
    "topic_id": new_topic, "reason": "共同申请同一方向的研究课题，验证名额满时的改选流程。"})["id"]
review_filters = {"keyword": "20230007", "include_summary": True, "pending_first": True, "page_size": 1}
applications = workflow_call("GET", "/teacher/selections", t1, params=review_filters)
check("选题申请与待审核计数来自同一筛选范围", applications["items"][0]["id"] == new_selection
      and applications["summary"]["by_status"]["PENDING"] == 1)
workflow_call("PUT", "/admin/system-configs", admin, json={"items": {"require_task_book_ack": "true"}})
approved_selection = workflow_call("POST", f"/teacher/selections/{new_selection}/approve", t1, json={"comment": "同意"})
check("筛选一名学生时仍提示全题目待审人数", applications["items"][0]["pending_for_topic"] == 2
      and applications["items"][0]["remaining_slots"] == 1)
check("最后一个名额仅自动结束其余待审申请", approved_selection["released_count"] == 1)
ended = workflow_call("GET", "/student/selections", s5)[0]
check("学生历史记录区分满额与人工驳回", ended["released_by_capacity"] and ended["id"] == other_apply
      and not ended["blocks_application"] and ended["status"] == "CANCELLED" and ended["review_time"])
check("满额通知引导学生直接改选", any(n["business_type"] == "TOPIC_FULL" and n["path"] == "/student/topics"
      for n in workflow_call("GET", "/notifications", s5)["items"]))
workflow_call("POST", "/student/selections", s5, json={
    "topic_id": previous5["topic_id"], "reason": "原题名额已满，重新申请其他方向的课题。"})
book_cycle = approved_selection["next_task_cycle"]
book_path = f"/teacher/task-books/{book_cycle}"
book_link = f"/teacher/task-books?review={book_cycle}"
book_queue = workflow_call("GET", "/dashboard/teacher-activity", t1)
check("必签选题通过后教师首页直达任务书", book_cycle and
      any(item["path"] == book_link for item in book_queue["tasks"]["pending"]))
book_start = workflow_call("GET", book_path, t1)
book_form = {"expected_version": book_start["version_key"]}
bad_book = client.put(BASE + book_path, headers=auth(t1), data=book_form, files={"file": ("任务书.docx", b"not docx")})
check("上传失败不会留下半份任务书", bad_book.status_code == 400
      and workflow_call("GET", book_path, t1)["status"] == "NOT_CREATED")
book_draft = workflow_call("PUT", book_path, t1, data=book_form,
                           files={"file": ("任务书.txt", "研究设计流程交接与版本管理".encode())})
book_preview = f"/files/{book_draft['file']['file_id']}/preview"
check("任务书可预览，草稿对学生保密", book_draft["status"] == "DRAFT"
      and workflow_call("GET", book_preview, t1)["previewable"]
      and client.get(BASE + book_preview, headers=auth(s7)).status_code == 403)
issued = workflow_call("POST", book_path + "/issue", t1, params={"expected_version": book_draft["version_key"]})
waiting = workflow_call("GET", "/dashboard/teacher-activity", t1)
check("下发后教师首页转为待学生签收", not any(item["path"] == book_link for item in waiting["tasks"]["pending"])
      and waiting["pending_breakdown"]["books_waiting_student"] >= 1)
seen_book = workflow_call("GET", "/student/task-book", s7)
check("学生仅在下发后可预览任务书原件", seen_book["file"] == book_draft["file"]
      and workflow_call("GET", book_preview, s7)["content"] == "研究设计流程交接与版本管理")
draft_again = workflow_call("POST", book_path + "/revise", t1, params={"expected_version": issued["version_key"]})
check("撤回任务书后学生旧链接失效", client.get(BASE + book_preview, headers=auth(s7)).status_code == 403)
book_bytes = "补充人工复核与退回重交的用例".encode()
replacement = workflow_call("PUT", book_path, t1, data={"expected_version": draft_again["version_key"]},
                            files={"file": ("任务书.txt", book_bytes)})
new_book = workflow_call("POST", book_path + "/issue", t1, params={"expected_version": replacement["version_key"]})
stale_book = client.post(BASE + "/student/task-book/acknowledge", headers=auth(s7),
                         json={"expected_version": seen_book["version_key"]})
check("学生不能在旧窗口签收替换后的任务书", stale_book.status_code == 409)
signed = workflow_call("POST", "/student/task-book/acknowledge", s7,
                       json={"expected_version": new_book["version_key"], "note": "确认最新要求"})
signed_notes = workflow_call("GET", "/notifications", t1)["items"]
check("新任务书签收后通知教师定位到实际流程", signed["status"] == "ACKNOWLEDGED"
      and any(item.get("path") == book_link and item["business_id"] == signed["id"] for item in signed_notes))
workflow_call("PUT", "/admin/system-configs", admin, json={"items": {"require_task_book_ack": "false"}})

# 正式材料尚未开放时，练习报告可独立入库，学生仍保有正式材料的初始状态。
policy = workflow_call("GET", "/files/upload-policy", s7)
check("练习上传策略匹配解析能力", ".md" in policy["practice"]["REPORT"]
      and policy["practice"]["SOURCE_CODE"] == [".zip"])
practice = workflow_call("POST", "/ai/defense/materials", s7, params={"kind": "REPORT"},
                         files={"file": ("practice.md", "## 研究设计\n对温室传感器的温度观测按采样编号去重，缺失值不计入样本。三个有效样本的中位数用于生成日报，并与人工标注的异常读数对照。".encode(), "text/markdown")})
check("选题通过后可提前准备答辩练习", bool(practice["id"]))
early_material = workflow_call("GET", "/student/material", s7)
check("练习上传不改变正式材料", early_material["status"] == "NOT_SUBMITTED" and not early_material["files"])
bad = client.post(f"{BASE}/ai/defense/materials", headers=auth(s7), params={"kind": "SOURCE_CODE"},
                  files={"file": ("practice.md", b"report", "text/markdown")})
check("源码入口拒绝不支持的文件格式", bad.status_code == 400)
draft = wait_for_index(s7, "id", practice["id"], "练习草稿")
check("练习来源仅索引成功后可选", draft["practice_upload"] and draft["practice_eligible"])
other_download = client.get(f"{BASE}/files/{draft['file_id']}/download", headers=auth(s6))
check("其他学生无法下载练习草稿", other_download.status_code == 403)

# 模拟教师勾选两份待批周报后，另一窗口先完成第一份批阅。
guide_ids, weekly_files = [], []
for week in (1, 2):
    raw = f"第{week}周完成案例选取与复验".encode()
    weekly_files.append(raw)
    uploaded = workflow_call("POST", "/student/guidance-records/file", s7,
                             data={"expected_cycle_id": book_cycle, "expected_file_id": 0},
                             files={"file": ("周报.txt", raw)})
    weekly_preview = f"/files/{uploaded['file_id']}/preview"
    log = workflow_call("GET", "/student/guidance-records", s7)
    check("草稿可恢复，未提交周报不计入指导记录", log["draft_file"] == uploaded and len(log["items"]) == week - 1
          and workflow_call("GET", weekly_preview, s7)["content"] == raw.decode()
          and client.get(BASE + weekly_preview, headers=auth(t1)).status_code == 403)
    submit = {"week_no": week, "guidance_date": datetime.now().date().isoformat(),
              "expected_cycle_id": book_cycle, "file_id": uploaded["file_id"]}
    weekly = workflow_call("POST", "/student/guidance-records", s7, json=submit)
    check("提交后导师可读同一周报，不得重复提交", weekly["file"] == uploaded
          and workflow_call("GET", weekly_preview, t1)["content"] == raw.decode()
          and client.post(BASE + "/student/guidance-records", headers=auth(s7), json=submit).status_code == 409)
    guide_ids.append(weekly["id"])
first_feedback = "第一周已核对案例，请补充样本量"
second_feedback = "第二周已核对样本量"
weekly_url = f"/teacher/guidance-records/{guide_ids[0]}/confirm"
workflow_call("POST", weekly_url, t1, json={"teacher_feedback": first_feedback})
batch_result = workflow_call("POST", "/teacher/guidance-records/batch-confirm", t1, json={
    "record_ids": [*guide_ids, guide_ids[1]], "teacher_feedback": second_feedback})
check("批量批阅逐条判定，旧条目失败，新条目仅处理一次",
      batch_result["succeeded"] == [guide_ids[1]] and batch_result["failed"] == 1)
check("旧窗口不得再次批阅", client.post(BASE + weekly_url, headers=auth(t1), json={
    "teacher_feedback": "不能覆盖原指导意见"}).status_code == 409)
weeks_by_id = {r["id"]: r["teacher_feedback"] for r in workflow_call("GET", "/student/guidance-records", s7)["items"]}
check("学生查到两份独立周报及各自原评语", [weeks_by_id[i] for i in guide_ids] == [first_feedback, second_feedback])
done = workflow_call("GET", "/dashboard/teacher-activity", t1)["tasks"]["done"]
check("两份周报均可从本人已完成审核回看且没有重复", all(
    sum(item["path"] == f"/teacher/guidance?review={record_id}" for item in done) == 1 for record_id in guide_ids))

# 种子数据的终期任务已经截止。先验证真实拦截, 再由管理员明确延期后继续。
final_tasks = workflow_call("GET", "/stage-tasks", admin, params={
    "academic_year": year, "stage": "FINAL", "status": "PUBLISHED", "page_size": 100})["items"]


def report_docx(route: str) -> bytes:
    document = Document()
    document.add_heading("毕业设计开题报告", 1)
    document.add_paragraph("毕业设计全流程验收内容，验证业务状态、版本与持久化。"
                           "由学生上传报告原件，再由导师审阅，核对退回修改后的历史版本、学年归属和学生文件访问权限。")
    table = document.add_table(rows=1, cols=2)
    table.cell(0, 0).text, table.cell(0, 1).text = "技术路线", route
    stream = BytesIO()
    document.save(stream)
    return stream.getvalue()


with fitz.open() as midterm_pdf:
    midterm_pdf.new_page().insert_text((72, 80), "Midterm report: progress and next steps for the review workflow.")
    midterm_bytes = midterm_pdf.tobytes()
deck = Presentation()
slide = deck.slides.add_slide(deck.slide_layouts[1])
slide.shapes.title.text = "终期答辩材料"
slide.placeholders[1].text = ("对毕业设计全流程、审核权限和资料版本进行了自动化测试与复核。"
                              "通过真实数据库核对阶段审核的权限、材料原件保真和历史版本独立性。")
slides = BytesIO()
deck.save(slides)
report_files = {}
for student_path, teacher_path, filename, raw in [
    ("opening-report", "opening-reports", "开题报告.docx", report_docx("先梳理审批流程")),
    ("midterm", "midterms", "中期报告.pdf", midterm_bytes),
    ("final-defense", "final-defenses", "终期答辩材料.pptx", slides.getvalue()),
]:
    empty_form = workflow_call("GET", f"/student/{student_path}", s7)
    form = {"expected_draft": empty_form["draft_key"]}
    if student_path == "opening-report":
        first_draft = workflow_call("POST", f"/student/{student_path}", s7, data=form,
                                    files={"file": (filename, report_docx("初步整理任务"))})
        form = {"expected_draft": first_draft["draft_key"]}
    files = {"file": (filename, raw)}
    saved = workflow_call("POST", f"/student/{student_path}", s7, data=form, files=files)
    attachment_id = saved["file"]["file_id"]
    if student_path == "opening-report":
        temp_pair = workflow_call("GET", f"/student/{student_path}/draft-diff", s7,
                                  params={"expected_draft": saved["draft_key"]})
        check("连续上传未送审的同名草稿可直接读两版全文且不生成送审记录",
              saved["previous_draft"] == first_draft["file"] and not saved["current_version"]
              and [line["op"] for line in temp_pair["fields"][0]["lines"]] == ["equal", "equal", "modify"])
        check("导师不能通过替换前的编号读取未送审草稿", client.get(
            f"{BASE}/files/{first_draft['file']['file_id']}/preview", headers=auth(t1)).status_code == 403)
    scope = {"opening-report": "opening", "midterm": "midterm", "final-defense": "final"}[student_path]
    check_payload = {"source": scope, "file_id": attachment_id}
    report_layout = workflow_call("POST", "/ai/layout/check", s7, json=check_payload)
    check(f"{student_path} 未配置规范时只展示本版原件实测结果",
          report_layout["file_name"] == filename and report_layout["standard"] is None and report_layout["structure"]
          and all(m["status"] == "measured" for m in report_layout["measurements"]))
    check(f"{student_path} 其他学生不能通过排版检查读取草稿",
          client.post(f"{BASE}/ai/layout/check", headers=auth(s6), json=check_payload).status_code in (403, 404, 409))
    if scope == "opening":
        standards_url = "/admin/layout-standards/opening"
        sample_standard = {"active": True, "source": "仅供隔离冒烟验收", "version": "试验版",
                           "rules": [{"target": "page", "top": 17, "clause": "页面条款"}]}
        check("学生与教师均不能录入学校规范", all(
            client.put(BASE + standards_url, headers=auth(token), json=sample_standard).status_code == 403 for token in (s7, t1)))
        saved_standard = workflow_call("PUT", standards_url, admin, json=sample_standard)
        report_layout = workflow_call("POST", "/ai/layout/check", s7, json=check_payload)
        check("按管理员启用的规范给出实测值和依据",
              report_layout["standard"]["revision"] == saved_standard["revision"]
              and any(m["field"] == "上边距" and m["clause"] == "页面条款" and m["status"] == "mismatch"
                      and m["observed"][0]["locations"] == ["第1节"] for m in report_layout["measurements"]))
        precheck = {"stage": scope, "file_id": attachment_id, "report_id": saved["id"], "version": saved["current_version"]}
        inspection = workflow_call("POST", "/ai/precheck", s7, json=precheck)
        check("报告预审只按学校条款标出可定位的原件差异，不推测分数",
              inspection["score"] is None and any("第1节" in msg for msg in inspection["format_issues"])
              and any("页面条款" in row["source"] for row in inspection["source_notes"]))
        workflow_call("PUT", standards_url, admin, json={**saved_standard, "active": False})
        inspection = workflow_call("POST", "/ai/precheck", s7, json=precheck)
        check("停用规范后预审不再沿用旧差异",
              not inspection["format_issues"] and "尚未启用" in inspection["layout_note"])
        check("停用后立即恢复只读实测", workflow_call("POST", "/ai/layout/check", s7, json=check_payload)["standard"] is None)
    preview_path = f"/files/{attachment_id}/preview"
    preview = workflow_call("GET", preview_path, s7)
    check(f"{student_path} 上传即草稿，可直接预览原件", saved["status"] == "DRAFT"
          and preview["previewable"] and preview["mode"] == filename.rsplit(".", 1)[1])
    check(f"{student_path} 导师无法访问未提交的草稿原件",
          client.get(BASE + preview_path, headers=auth(t1)).status_code == 403)
    if preview["mode"] == "pdf":
        rendered = client.get(BASE + preview_path, headers=auth(s7), params={"pdf_page": 1})
        page_view = rendered.json()["data"]
        check("无内置阅读器也可查看 PDF 原件页，浏览器不缓存", page_view["count"] == page_view["page"] == 1
              and page_view["jpeg"] and "no-store" in rendered.headers["cache-control"])
        check("未送审 PDF 按页读取与原件同权限",
              client.get(BASE + preview_path, headers=auth(t1), params={"pdf_page": 1}).status_code == 403)
    inline = client.get(BASE + preview["inline_url"], headers=auth(s7))
    mime = {
        "pdf": "application/pdf",
        "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    }[preview["mode"]]
    check(f"{student_path} 预览直接使用上传原件", inline.content == raw and inline.headers["content-type"] == mime
          and "no-store" in inline.headers["cache-control"] and "content" not in preview)
    check(f"{student_path} 导师无法绕过预览读取未提交的原件",
          client.get(BASE + preview["inline_url"], headers=auth(t1)).status_code == 403)
    outdated = client.post(f"{BASE}/student/{student_path}", headers=auth(s7), data=form, files=files)
    check(f"{student_path} 旧标签页不能覆盖首份草稿", outdated.status_code == 409 and outdated.json()["code"] == 40900)
    outdated = client.post(f"{BASE}/student/{student_path}/submit", headers=auth(s7),
                           params={"expected_draft": empty_form["draft_key"]})
    check(f"{student_path} 旧标签页不能直接提交其他窗口保存的内容", outdated.status_code == 409)
    if student_path == "final-defense":
        check("终期任务截止时草稿可保存且提前告知不能提交", saved["can_edit"] and not saved["can_submit"]
              and saved["submission_block"]["kind"] == "LATE_DENIED")
        denied = client.post(f"{BASE}/student/{student_path}/submit", headers=auth(s7), params={"expected_draft": saved["draft_key"]})
        check("已截止且禁止补交的终期任务拒绝真实提交", denied.json()["code"] == 40003, denied.text[:200])
        for task in final_tasks:
            changed = {**task, "due_at": (datetime.now() + timedelta(days=7)).isoformat(timespec="seconds")}
            workflow_call("PUT", f"/stage-tasks/{task['id']}", admin, json=changed)
    workflow_call("POST", f"/student/{student_path}/submit", s7, params={"expected_draft": saved["draft_key"]})
    outdated = client.post(f"{BASE}/student/{student_path}/withdraw", headers=auth(s7),
                           params={"expected_draft": saved["draft_key"]})
    check(f"{student_path} 提交前的页面不能撤回新提交", outdated.status_code == 409)
    if student_path == "final-defense":
        pending_tasks = workflow_call("GET", "/stage-tasks/mine", s7)["tasks"]
        check("已交终期任务只归入等待审核", any(row["stage"] == "FINAL" and row["work_state"] == "IN_REVIEW"
              and not row["overdue"] and not row["done"] for row in pending_tasks))
    for reader in (t1, admin):
        check(f"{student_path} 教师及教务预览内容与学生一致", workflow_call("GET", preview_path, reader) == preview
              and client.get(BASE + preview["inline_url"], headers=auth(reader)).content == raw)
    check(f"{student_path} 其他学生不能预览或下载",
          all(client.get(f"{BASE}/files/{attachment_id}/{action}", headers=auth(s6)).status_code == 403
              for action in ("preview", "download", "inline")))
    pending_home = workflow_call("GET", "/dashboard/home", s7)
    pending_progress = workflow_call("GET", "/student/progress", s7)
    check(f"{student_path} 提交后首页与进度同步等待审核",
          "等待审核" in pending_home["next_action"]["title"]
          and pending_home["next_action"] == pending_progress["next_action"]
          and not any(item["path"] == pending_home["next_action"]["route"] for item in pending_home["todo_items"]))
    reports = workflow_call("GET", f"/teacher/{teacher_path}", t1, params={
        **review_filters, "date_from": "2000-01-01", "date_to": "2099-12-31",
    })
    check(f"{student_path} 审核状态与时间过滤一致", reports["items"][0]["id"] == saved["id"]
          and reports["summary"] == {"all": 1, "by_status": {"SUBMITTED": 1}})
    older = workflow_call("GET", f"/admin/{teacher_path}", admin, params={**review_filters, "date_to": "2000-01-01"})
    check(f"{student_path} 管理员日期区间外的数据不计入分页和概览", older["total"] == older["summary"]["all"] == 0)
    if student_path == "opening-report":
        teacher_path_link = f"/teacher/opening?review={saved['id']}"
        waiting = workflow_call("GET", "/teacher/students/progress", t1, params={
            "include_summary": True, "awaiting_feedback": True, "keyword": "20230007", "page_size": 1,
        })
        check("按学生筛选的待批阅清单直达开题审核", waiting["total"] == 1 and waiting["summary"]["awaiting"] >= 1
              and waiting["items"][0]["review_target"]["route"] == teacher_path_link)
        roster = workflow_call("GET", "/teacher/students/progress", t1, params={"compact": True, "keyword": "20230007"})
        check("图表使用轻量名单且不遗漏新指导学生", roster["total"] == 1 and
              roster["items"][0]["student_no"] == "20230007" and "lifecycle_steps" not in roster["items"][0])
        teacher_pending = workflow_call("GET", "/dashboard/teacher-activity", t1)
        teacher_notes = workflow_call("GET", "/notifications", t1)
        check("教师首页和新提交通知直达同一开题审核记录",
              any(item["path"] == teacher_path_link for item in teacher_pending["tasks"]["pending"])
              and any(item.get("path") == teacher_path_link for item in teacher_notes["items"]))
        admin_pending = workflow_call("GET", "/dashboard/admin-activity", admin)
        check("管理员首页直达本人有权查看的开题记录",
              any(item["path"] == f"/admin/opening?review={saved['id']}" for item in admin_pending["todos"]))
        workflow_call("POST", f"/teacher/{teacher_path}/{saved['id']}/reject", t1,
                      json={"decision": "request_revision", "comment": "补充技术路线后重新提交"})
        student_notes = workflow_call("GET", "/notifications", s7)
        check("学生退回通知打开本人材料页", any(item.get("path") == "/student/opening"
              and item["business_id"] == saved["id"] for item in student_notes["items"]))
        revision = workflow_call("GET", "/dashboard/home", s7)["next_action"]
        check("退回后首页显示具体导师意见并直达修改", revision["route"] == "/student/opening"
              and "补充技术路线" in revision["description"])
        returned = workflow_call("GET", f"/student/{student_path}", s7)
        check("退回后自动关联被审版本", returned["revision"]["version"] == 1 and returned["revision"]["has_snapshot"])
        raw = report_docx("先梳理选题和开题审核流程，再设计状态机并验证返回值。")
        changed = workflow_call("POST", f"/student/{student_path}", s7, data={"expected_draft": returned["draft_key"]},
                                files={"file": (filename, raw)})
        check("同名替换生成独立原件并保留上次意见", changed["file"]["file_id"] != attachment_id
              and changed["revision"]["version"] == 1 and "补充技术路线" in changed["revision"]["comment"])
        check("新草稿不覆盖原来送审的 Word 表格", client.get(BASE + preview["inline_url"], headers=auth(t1)).content == inline.content)
        draft_diff = workflow_call("GET", f"/student/{student_path}/diff", s7, params={
            "from_v": 1, "to_v": 0, "aligned": True, "expected_draft": changed["draft_key"],
        })
        draft_lines = next(f["lines"] for f in draft_diff["fields"] if f["field"] == "file_text")
        check("开题修订稿在送审前显示未改的全文和 Word 表格改动",
              [row["op"] for row in draft_lines] == ["equal", "equal", "modify"]
              and "先梳理审批流程" in draft_lines[-1]["before"] and "设计状态机" in draft_lines[-1]["text"])
        attachment_id = changed["file"]["file_id"]
        check("暂存修改后首页仍保留导师要求", "补充技术路线" in
              workflow_call("GET", "/dashboard/home", s7)["next_action"]["description"])
        workflow_call("POST", f"/student/{student_path}/submit", s7, params={"expected_draft": changed["draft_key"]})
        versions = workflow_call("GET", f"/student/{student_path}/versions", s7)
        check("退回修改后保留两份提交版本", len(versions) == 2 and versions[0]["file"] != versions[1]["file"], str(versions)[:100])
        reviewed = workflow_call("GET", f"/teacher/{teacher_path}/{saved['id']}", t1)
        instructor_diff = workflow_call("GET", f"/teacher/{teacher_path}/{saved['id']}/diff", t1, params={
            "from_v": 1, "to_v": 2, "aligned": True,
        })
        check("导师重审对比与学生上传时的两版全文一致", instructor_diff["fields"] == draft_diff["fields"])
        check("教师打开重交记录可见退回意见和真实改动", reviewed["revision"]["comment"] == "补充技术路线后重新提交"
              and [f["field"] for f in reviewed["revision"]["fields"] if f["state"] == "changed"] == ["file_text"])
        stale = client.post(f"{BASE}/teacher/{teacher_path}/{saved['id']}/approve", headers=auth(t1),
                            json={"expected_version": 1, "comment": "旧版本不应生效"})
        check("旧窗口不能审批新提交的第二版", stale.status_code == 409 and stale.json()["code"] == 40900)
    report_files[attachment_id] = raw
    workflow_call("POST", f"/teacher/{teacher_path}/{saved['id']}/approve", t1,
                  json={"comment": "审核通过", "expected_version": 2 if student_path == "opening-report" else 1})

workflow_call("POST", "/ai/documents/index-reports", s7)
for report_file_id in report_files:
    wait_for_index(s7, "file_id", report_file_id, "已通过的阶段原件")
thesis_bytes = ("全流程论文检索标识星海。系统使用FastAPI实现业务接口，Redis完成向量检索，"
                "采用学生标识隔离论文数据，并以状态机处理正式评分和归档。" * 20).encode("utf-8")
material = workflow_call("POST", "/student/material/files", s7, params={"material_type": "THESIS"},
                         files={"file": ("full-flow-thesis.txt", thesis_bytes, "text/plain")})
file_id = material["files"][-1]["file_id"]
indexed = wait_for_index(s7, "file_id", file_id, "自动索引的论文")
chunks = workflow_call("POST", "/ai/rag/query", s7, json={"query": "全流程论文检索标识星海", "top_k": 5})["chunks"]
check("检索实际命中新上传的论文", any(c["document_id"] == indexed["id"] for c in chunks))
source_package = BytesIO()
with ZipFile(source_package, "w") as archive:
    archive.writestr("src/progress.py", (
        "def completion_percent(completed, total):\n"
        '    """完成比例只统计已审核的阶段。没有阶段时返回零。"""\n'
        "    return round(100 * completed / total) if total else 0\n"
    ))
source_material = workflow_call("POST", "/student/material/files", s7, params={"material_type": "SOURCE_CODE"},
                                files={"file": ("graduation-source.zip", source_package.getvalue(), "application/zip")})
source_file = next(f for f in source_material["files"] if f["original_name"] == "graduation-source.zip")
source_doc = wait_for_index(s7, "file_id", source_file["file_id"], "源码包")
selected = {indexed["id"], source_doc["id"]}
bank = workflow_call("POST", "/ai/defense/questions/generate", s7, json={"document_ids": sorted(selected)})
citations = [source for question in bank["questions"] for source in question["sources"]]
check("选中的论文与源码均有出题依据", {source["document_id"] for source in citations} == selected)
check("源码出处包含仓库路径和原文", any("src/progress.py" in source["section"] and
      "completion_percent" in source["excerpt"] for source in citations))
other = client.post(f"{BASE}/ai/defense/questions/generate", headers=auth(s6),
                    json={"document_ids": [source_doc["id"]]})
check("其他学生不能指定该源码包出题", 400 <= other.status_code < 500)
stale = client.post(f"{BASE}/student/material/submit", headers=auth(s7),
                    params={"expected_submission": material["submission_key"]})
check("新增源码后旧窗口不能直接提交未核对的附件", stale.status_code == 409 and stale.json()["code"] == 40900)
first = workflow_call("POST", "/student/material/submit", s7,
                      params={"expected_submission": source_material["submission_key"]})
old_key = {"expected_submission": first["submission_key"]}
withdrawn = workflow_call("POST", "/student/material/withdraw", s7, params=old_key)
again = workflow_call("POST", "/student/material/submit", s7, params={"expected_submission": withdrawn["submission_key"]})
review_path = f"/teacher/materials/{material['id']}"
thesis_groups = [g for g in again["comparison_groups"] if g["material_type"] == "THESIS"]
check("毕业材料原样撤回重交仅保留一份论文原件", len(thesis_groups) == 1
      and len(thesis_groups[0]["versions"]) == 1 and not thesis_groups[0]["versions"][0]["draft"]
      and first["comparison_groups"] == again["comparison_groups"])
pending_files = workflow_call("GET", "/teacher/materials", t1, params=review_filters)
check("毕业材料审核列表与统计按同一学号查询", pending_files["summary"]["all"] == 1
      and pending_files["items"][0]["submission_key"] == again["submission_key"])
instructor = workflow_call("GET", review_path, t1)
administrator = workflow_call("GET", "/admin/materials", admin, params={"record_id": material["id"]})["items"][0]
check("毕业材料重交后两端审核看到同一条新提交", first["submission_key"] != again["submission_key"]
      == instructor["submission_key"] == administrator["submission_key"])
for token, path in ((t1, f"{review_path}/approve"), (admin, f"/admin/materials/{material['id']}/reject"),
                    (s7, "/student/material/withdraw")):
    kwargs = {"params": old_key} if token == s7 else {"json": {**old_key, "comment": "过期审核"}}
    stale = client.post(f"{BASE}{path}", headers=auth(token), **kwargs)
    check(f"重交后拒绝旧窗口 {path}", stale.status_code == 409 and stale.json()["code"] == 40900)
workflow_call("POST", f"{review_path}/approve", t1,
              json={"comment": "材料齐全", "expected_submission": instructor["submission_key"]})
progress = workflow_call("GET", "/student/progress", s7)
check("仅材料通过不能判定毕业", progress["progress_percent"] <= 90 and not progress.get("completed_at"))
cycle_id = progress["formal_defense"]["cycle_id"]
candidate_path = f"/admin/defense-schedule?candidate={cycle_id}"
check("材料通过提示学生查看进度", any(n["path"] == "/student/progress" and n["title"] == "毕业材料审核结果"
                                for n in workflow_call("GET", "/notifications", s7)["items"]))
check("材料通过直接通知教务核对资格", any(n["path"] == candidate_path for n in workflow_call("GET", "/notifications", admin)["items"]))


def pending_scheduling():
    rows = workflow_call("GET", "/dashboard/admin-activity", admin, params={"kind": "schedule"})
    return any(item["path"] == candidate_path for item in rows["todos"])


check("未排期学生自动出现在教务待办", pending_scheduling())
session = workflow_call("POST", "/defense-sessions", admin, json={
    "academic_year": year, "stage": "FINAL", "title": "完整毕业链路正式答辩",
    "starts_at": (datetime.now() - timedelta(minutes=1)).isoformat(timespec="seconds"),
    "ends_at": (datetime.now() + timedelta(hours=2)).isoformat(timespec="seconds"),
    "location": "全流程验收教室", "capacity": 2})["id"]
draft_check = workflow_call("GET", f"/defense-sessions/{session}", admin)["preflight"]
check("草稿自动提示分配评委和主席", not draft_check["pass"] and bool(draft_check["missing"]))
for teacher_id, role in [(1, "CHAIR"), (2, "EXAMINER")]:
    workflow_call("POST", f"/defense-sessions/{session}/examiners", admin,
                  json={"teacher_id": teacher_id, "examiner_role": role})
no_students = workflow_call("GET", f"/defense-sessions/{session}", admin)["preflight"]
check("空名单自动提示", no_students["pass"] and bool(no_students["warnings"]))
enrollment = workflow_call("GET", "/defense-sessions/eligibility-check", admin, params={"cycle_id": cycle_id})
check("资格核对锁定一位学生并建议可用场次", len(enrollment["items"]) == 1 and enrollment["items"][0]["awaiting_schedule"]
      and any(x["id"] == session and x["remaining"] == 2 for x in enrollment.get("drafts", [])))
seat = workflow_call("POST", f"/defense-sessions/{session}/assignments", admin,
                     json={"cycle_ids": [cycle_id], "source": "handoff"})["added"][0]
check("排入草稿后自动消除排期待办", not pending_scheduling())
stale_draft = client.post(f"{BASE}/defense-sessions", headers=auth(admin), json={
    "academic_year": year, "stage": "FINAL", "title": "不应留下重复空草稿", "candidate_cycle_id": cycle_id,
    "starts_at": (datetime.now() + timedelta(days=10)).isoformat(timespec="seconds"),
    "ends_at": (datetime.now() + timedelta(days=10, hours=2)).isoformat(timespec="seconds")})
check("过期入口不能再建场并排入，事务中没有残留空场次", stale_draft.status_code == 409 and workflow_call(
    "GET", "/defense-sessions", admin, params={"keyword": "不应留下重复空草稿"})["total"] == 0)
drafts = workflow_call("GET", "/defense-sessions/mine", s7)
check("草稿排期对学生不可见", all(item["id"] != session for item in drafts))
stale_session = client.post(f"{BASE}/defense-sessions/{session}/publish", headers=auth(admin),
                            params={"expected_context": no_students["context_key"]})
check("学生名单已变化时拦截旧场次发布请求", stale_session.status_code == 409)
ready_check = workflow_call("GET", f"/defense-sessions/{session}", admin)["preflight"]
workflow_call("POST", f"/defense-sessions/{session}/publish", admin, params={"expected_context": ready_check["context_key"]})
workflow_call("POST", f"/defense-assignments/{seat}/acknowledge", s7)
workflow_call("POST", f"/defense-assignments/{seat}/acknowledge", s7)
ack_notes = workflow_call("GET", "/notifications", admin)["items"]
check("整场确认只通知教务一次", sum(n.get("path") == f"/admin/defense-schedule?review={session}" for n in ack_notes) == 1)
acked = workflow_call("GET", "/student/progress", s7)
check("确认后不再要求重复确认", "已确认安排" in acked["next_action"]["title"]
      and acked["next_action"]["urgency"] == "normal")
workflow_call("POST", f"/defense-sessions/{session}/start", admin)
workflow_call("POST", f"/defense-assignments/{seat}/seat", admin, json={"seat_status": "ATTENDED"})
check("正常到场时显示评委评分中", "评委评分中" in workflow_call("GET", "/student/progress", s7)["next_action"]["title"])


def needs_mark(token):
    panel = workflow_call("GET", "/dashboard/teacher-activity", token)
    return any(item["path"] == f"/teacher/review-workbench?review={seat}" for item in panel["tasks"]["pending"])


def ready_for_check():
    rows = workflow_call("GET", "/dashboard/admin-activity", admin, params={"kind": "score"})
    return any(item["path"] == f"/admin/score-review?review={seat}" for item in rows["todos"])


check("到场后在两名评委首页生成待评分任务", needs_mark(t1) and needs_mark(t2) and not ready_for_check())
review = workflow_call("GET", f"/defense-assignments/{seat}/review", t1)
scores = {weight["name"]: 88 for weight in review["rubric"]["weights"]}
preview_url = f"/defense-assignments/{seat}/result-preview"
publish_url = f"/defense-assignments/{seat}/publish-result"
for token in (t1, t2):
    form = workflow_call("GET", f"/defense-assignments/{seat}/review", token)
    workflow_call("POST", f"/defense-assignments/{seat}/scores/submit", token,
                  json={"scores": scores, "comment": "完整毕业链路评审", "expected_draft": form["draft_key"]})
    if token == t1:
        check("评委独立消除自己的待办，未交齐时教务没有核对待办", not needs_mark(t1) and needs_mark(t2) and not ready_for_check())
        early = workflow_call("GET", preview_url, admin)
        check("第一份评分不足以发布且不自动生成结论", not early["publishable"] and not early["exists"])
check("教师和学生不能访问学院汇总预览", all(
    client.get(BASE + preview_url, headers=auth(token)).status_code == 403 for token in (s7, t1)))
check("交齐后待办从评委移交教务", not needs_mark(t2) and ready_for_check())
score_note = workflow_call("GET", "/notifications", admin)["items"]
check("评分齐备只交接一次且直达管理员核对席位", sum(
    item.get("path") == f"/admin/score-review?review={seat}" for item in score_note) == 1)
before_release = workflow_call("GET", "/student/progress", s7)
check("齐备时学生看到待学院核对且无成绩", "待学院核对" in before_release["next_action"]["title"]
      and before_release["formal_defense"]["score"] is None)
preview = workflow_call("GET", preview_url, admin)
check("完整预览不生成正式结论", preview["score"] == 88 and preview["publishable"] and not preview["exists"])
stale_publish = client.post(BASE + publish_url, headers=auth(admin), json={"expected_context": early["context_key"]})
check("拒绝按旧版预览发布", stale_publish.status_code == 409)
result = workflow_call("POST", publish_url, admin, json={"expected_context": preview["context_key"]})["id"]
check("发布后自动清除成绩核对待办", not ready_for_check())
eligibility = workflow_call("GET", "/student/archive/eligibility", s7)
check("归档可直接复用已提交论文", eligibility["eligible"] and any(f["file_id"] == file_id for f in eligibility["files"]))
prefill = eligibility["suggested"]
check("归档只预选本次审核通过的论文和源码", prefill["title"] == "完整毕业链路验收题目" and
      {(f["file_id"], f["file_role"]) for f in prefill["files"]} ==
      {(file_id, "THESIS"), (source_file["file_id"], "SOURCE_CODE")})
candidate = workflow_call("GET", "/admin/archive-candidates", admin, params={"keyword": "20230007", "academic_year": year})
check("学院按学年和学号定位相同的归档材料", candidate["total"] == 1 and candidate["items"][0]["files"] == prefill["files"])
application = {
    "abstract": "记录六十次排期请求的响应，比较时段差异。", "keywords": "三端私有测试关键词",
    "title": prefill["title"], "expected_cycle_id": eligibility["cycle_id"], "expected_review": eligibility["review_version"],
    "files": [{"file_id": file_id, "file_role": "THESIS"}],
}
package = workflow_call("POST", "/student/archive/packages", s7, json=application)["id"]
archive_notes = workflow_call("GET", "/notifications", admin)["items"]
archive_page = workflow_call("GET", "/dashboard/admin-activity", admin, params={"kind": "archive"})
check("教务按归档类别定位本次申请", any(
    row["path"] == f"/admin/archive?review={package}" for row in archive_page["todos"]))
check("学院收到直达本次归档申请的通知", any(n["path"] == f"/admin/archive?review={package}" for n in archive_notes))
archive_path = f"/archive-packages/{package}"
old_review = workflow_call("GET", archive_path, admin)["review_version"]
workflow_call("POST", archive_path + "/return", admin, json={"comment": "请补充源码", "expected_review": old_review})
returned = workflow_call("GET", "/student/archive/eligibility", s7)
check("归档退回保留原稿不覆盖选择", not returned["suggested"] and returned["review_version"] > old_review)
application["expected_review"] = returned["review_version"]
application["files"].append({"file_id": source_file["file_id"], "file_role": "SOURCE_CODE"})
workflow_call("POST", "/student/archive/packages", s7, json=application)
stale = client.post(BASE + archive_path + "/approve", headers=auth(admin), json={"expected_review": old_review})
check("重交后旧版确认不会误批", stale.status_code == 409)
updated = workflow_call("GET", archive_path, admin)
check("学院重新看到两份待确认的文件", updated["status"] == "PENDING" and len(updated["files"]) == 2)
workflow_call("POST", archive_path + "/approve", admin, json={"comment": "确认归档", "expected_review": updated["review_version"]})
with ZipFile(BytesIO(client.get(BASE + archive_path + "/export-zip", headers=auth(s7)).content)) as bundle:
    packed = [bundle.read(name) for name in bundle.namelist() if name.startswith("02_过程材料/")]
    check("个人归档包保留签收的任务书和已提交周报原件", all(data in packed for data in [book_bytes, *weekly_files]))
    check("个人归档包保留三个阶段最后通过的原件", all(data in packed for data in report_files.values()))
student_archive_notes = workflow_call("GET", "/notifications", s7)["items"]
check("退回和确认均通知学生", {"归档申请已退回", "毕业成果已归档"}.issubset(
    {n["title"] for n in student_archive_notes if n["path"] == "/student/my-archive"}))
progress = workflow_call("GET", "/student/progress", s7)
check("正式通过且归档确认后进度达到100并记录毕业时间",
      progress["progress_percent"] == 100 and bool(progress["completed_at"]) and progress["formal_defense"]["score"] == 88)
detail = workflow_call("GET", f"/archive-packages/{package}", s7)
thesis_archive_id = next(f["id"] for f in detail["files"] if f["file_id"] == file_id)
download = client.get(f"{BASE}/archive-files/{thesis_archive_id}/download", headers=auth(s7))
check("归档文件下载内容与上传原文一致", download.status_code == 200 and download.content == thesis_bytes)
workflow_call("POST", f"/defense-results/{result}/withdraw", admin, json={"reason": "完整链路复核撤回验收"})
progress = workflow_call("GET", "/student/progress", s7)
check("撤回正式结论后毕业时间与满分进度立即回退",
      progress["progress_percent"] <= 90 and not progress.get("completed_at"))
check("进度页正确展示撤回复核且不泄露原成绩",
      progress["formal_defense"]["status"] == "WITHDRAWN"
      and progress["formal_defense"]["score"] is None and progress["formal_defense"]["decision"] is None)
workflow_call("POST", f"/defense-results/{result}/calculate", admin)
workflow_call("POST", f"/defense-results/{result}/publish", admin)
progress = workflow_call("GET", "/student/progress", s7)
check("撤回后可复算重新发布并恢复毕业状态", progress["progress_percent"] == 100 and bool(progress["completed_at"]))
published = workflow_call("GET", f"/defense-results/{result}/preview", admin)
score_detail = published["detail"]
target_score = next(score for score in score_detail if score["examiner_id"] == 1)
workflow_call("POST", f"/examiner-scores/{target_score['score_id']}/reopen", admin,
              json={"reason": "请核对报告证据", "expected_context": published["context_key"]})
review_again = workflow_call("GET", preview_url, admin)
check("单独复核不影响另一位评委", len(review_again["detail"]) == 1 and
      review_again["detail"][0]["examiner_id"] == 2 and "RECHECK_PENDING" in review_again["blockers"])
teacher_alerts = workflow_call("GET", "/notifications", t1)["items"]
check("复核时仅重开评委的待办恢复", needs_mark(t1) and not needs_mark(t2) and not ready_for_check())
check("指定复核评委收到席位直达通知", any(
    n.get("path") == f"/teacher/review-workbench?review={seat}" for n in teacher_alerts))
other_score = next(score for score in score_detail if score["examiner_id"] == 2)
workflow_call("POST", f"/examiner-scores/{other_score['score_id']}/reopen", admin, json={"reason": "逐评委复核完整链路"})
progress = workflow_call("GET", "/student/progress", s7)
check("重开全部评委评分后毕业状态立即回退", progress["progress_percent"] <= 90 and not progress.get("completed_at"))
for token in (t1, t2):
    workflow_call("POST", f"/defense-assignments/{seat}/scores/submit", token,
                  json={"scores": {name: 92 for name in scores}, "comment": "复核后评分"})
    revised = workflow_call("GET", f"/defense-assignments/{seat}/review", token)
    check("复核重交产生新版本评分", revised["my_score"]["version"] == 2)
workflow_call("POST", f"/defense-results/{result}/publish", admin)
progress = workflow_call("GET", "/student/progress", s7)
check("复核发布使用新评分并恢复毕业", progress["formal_defense"]["score"] == 92
      and progress["progress_percent"] == 100 and bool(progress["completed_at"]))
for task in final_tasks:
    workflow_call("PUT", f"/stage-tasks/{task['id']}", admin, json=task)

# 复核后成绩越过推优线，自动通知导师。退回重报与撤销评定是不同的操作。
candidate_link = f"/excellence-showcase?candidate={cycle_id}"
teacher_notes = workflow_call("GET", "/notifications", t1)["items"]
check("符合推优条件后通知当前导师", any(n["path"] == candidate_link for n in teacher_notes))
check("其他评委不能读取该候选的推荐信息",
      client.get(BASE + "/excellence/eligible", headers=auth(t2), params={"cycle_id": cycle_id}).status_code == 404)
candidate = workflow_call("GET", "/excellence/eligible", t1, params={"cycle_id": cycle_id})["items"][0]
nominate_body = {"cycle_id": cycle_id, "award_level": "COLLEGE", "nomination_reason": "实际验证了学生操作流程。",
                 "expected_version": candidate["version_key"]}
award = workflow_call("POST", "/excellence/nominate", t1, json=nominate_body)
award_path = f"/admin/excellence/{award['id']}"
award_link = f"/admin/excellence?review={award['id']}"
award_tasks = workflow_call("GET", "/dashboard/admin-activity", admin, params={"kind": "excellence"})
check("教务推优待办与通知定位同一提名", any(r["path"] == award_link for r in award_tasks["todos"])
      and any(n["path"] == award_link for n in workflow_call("GET", "/notifications", admin)["items"]))
award_review = workflow_call("GET", "/admin/excellence", admin, params={"record_id": award["id"], "page": 1})
check("终审只定位本次版本", award_review["total"] == 1 and award_review["items"][0]["version_key"] == award["version_key"])
feedback = {"comment": "请补充前后对比证据", "action": "reject", "expected_version": award["version_key"]}
workflow_call("POST", award_path + "/reject", admin, json=feedback)
returned_nom = workflow_call("GET", "/excellence/eligible", t1, params={"cycle_id": cycle_id})["items"][0]
check("退回意见与原稿一并返回", returned_nom["previous_reason"] == nominate_body["nomination_reason"]
      and returned_nom["review_comment"] == feedback["comment"]
      and any(n["path"] == candidate_link and n["title"] == "推优提名已退回"
              for n in workflow_call("GET", "/notifications", t1)["items"]))
revised_nom = workflow_call("POST", "/excellence/nominate", t1, json={
    **nominate_body, "nomination_reason": "量化了复核前后差异，有完整证据。", "expected_version": returned_nom["version_key"]})
old_confirm = client.post(BASE + award_path + "/approve", headers=auth(admin), json={"expected_version": award["version_key"]})
check("重报后旧终审窗口不能误批", old_confirm.status_code == 409)
workflow_call("POST", award_path + "/approve", admin, json={"award_level": "UNIVERSITY", "comment": "教务内部核实通过",
                                                           "expected_version": revised_nom["version_key"]})
old_refusal = client.post(BASE + award_path + "/reject", headers=auth(admin), json={"comment": "旧页面的驳回", "action": "reject"})
check("旧驳回操作不能悄悄变成撤奖", old_refusal.status_code == 409)
check("完成评选时待办自动消失并通知作者", all(r["path"] != award_link for r in workflow_call(
    "GET", "/dashboard/admin-activity", admin, params={"kind": "excellence"})["todos"])
    and any(n["path"] == f"/excellence-showcase?review={award['id']}" for n in workflow_call("GET", "/notifications", s7)["items"]))

# 由另一位学生真实验证展馆授权变化。公开论文绝不能替换成同包源码。
showcase_file = f"{BASE}/excellence/showcase/{award['id']}/file"
consent_path = f"/archive-packages/{package}/consent"


def showcase_page(keyword):
    return workflow_call("GET", "/excellence/showcase", s6, params={"keyword": keyword, "page": 1, "page_size": 1})


private_work = showcase_page(prefill["title"])["items"][0]
check("校内获奖题录不含未授权身份、分数和内部评语", private_work["id"] == award["id"]
      and not private_work["student_name"] and not private_work["teacher_name"] and not private_work["abstract"]
      and not ({"final_score", "student_no", "review_comment", "plagiarism_rate", "nomination_reason"} & private_work.keys()))
check("未授权时关键词不可搜索且禁止下载", showcase_page("三端私有测试关键词")["total"] == 0
      and client.get(showcase_file, headers=auth(s6)).status_code == 403)
workflow_call("POST", consent_path, s7, json={"visibility": "METADATA"})
visible = showcase_page("三端私有测试关键词")["items"][0]
check("元数据授权只公开摘要和关键词", visible["abstract"] == application["abstract"] and not visible["student_name"]
      and not visible["full_text_allowed"] and client.get(showcase_file, headers=auth(s6)).status_code == 403)
workflow_call("POST", consent_path, s7, json={"visibility": "FULL_TEXT"})
visible = showcase_page("三端私有测试关键词")["items"][0]
check("显式授权后可读作者姓名和论文原件", visible["full_text_allowed"] and bool(visible["student_name"])
      and client.get(showcase_file, headers=auth(s6)).content == thesis_bytes)
with ZipFile(BytesIO(client.get(BASE + archive_path + "/export-zip", headers=auth(s6)).content)) as bundle:
    check("公开全文不向其他学生提供阶段原件", not any(n.startswith("02_过程材料/") for n in bundle.namelist()))
author_name = visible["student_name"]
check("按已授权姓名检索", showcase_page(author_name)["total"] >= 1)
workflow_call("DELETE", consent_path, s7)
check("撤回后关键词和旧下载入口均失效", showcase_page("三端私有测试关键词")["total"] == 0
      and client.get(showcase_file, headers=auth(s6)).status_code == 403)
check("撤回后通过搜索姓名无法定位作品", all(x["id"] != award["id"] for x in workflow_call("GET", "/excellence/showcase", s6, params={"keyword": author_name})))

# D13: 登出后旧 access token 立即失效(token_version + 1 + jti 黑名单)
r = client.post(f"{BASE}/auth/logout", headers=auth(s1))
check("D13 登出成功", r.json()["code"] == 0, r.text[:150])
r = client.get(f"{BASE}/auth/profile", headers=auth(s1))
check("D13 登出后旧令牌被拒 401", r.status_code == 401 and r.json()["code"] == 40100,
      f"{r.status_code} {r.text[:150]}")

print(f"\n结果: {passed} 通过, {failed} 失败")
sys.exit(1 if failed else 0)
