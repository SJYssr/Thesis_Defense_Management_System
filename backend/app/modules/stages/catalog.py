"""学生预审与教师辅审共用同一份阶段字段定义。"""
from app.modules.final_defense.router import FINAL_CONFIG
from app.modules.midterm.router import MIDTERM_CONFIG
from app.modules.opening.router import OPENING_CONFIG

REPORT_STAGES = {"opening": OPENING_CONFIG, "midterm": MIDTERM_CONFIG, "final": FINAL_CONFIG}
