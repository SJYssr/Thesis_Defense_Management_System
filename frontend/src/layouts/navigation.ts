import type { Component } from 'vue'
import {
  Bell, Calendar, ChatDotRound, Clock, Collection, Cpu, DataLine, DocumentChecked, EditPen,
  Files, Flag, FolderOpened, Histogram, House, List, Management, Medal, Mic,
  Notebook, Odometer, Reading, Setting, Tickets, User,
} from '@element-plus/icons-vue'

export interface MenuItem {
  title: string
  path: string
  icon: Component | 'spark'
  mobile?: string
  requiresAi?: boolean
  heading?: string
  description?: string
}
interface Section { title: string; items: MenuItem[] }

// 每个角色共用一份入口，侧栏、面包屑、快速搜索与手机导航同步过滤。
export const navigation: Record<string, Section[]> = {
  STUDENT: [
    { title: '学习空间', items: [
      { title: '工作台', path: '/student/home', icon: House, mobile: '工作台' },
      { title: '全流程进度', path: '/student/progress', icon: Odometer },
      { title: '我的任务', path: '/student/my-tasks', icon: List },
      { title: '过程指导周报', path: '/student/guidance', icon: Calendar },
    ] },
    { title: '毕业设计', items: [
      { title: '题目中心', path: '/student/topics', icon: Collection },
      { title: '我的选题', path: '/student/selection', icon: Flag },
      { title: '任务书签收', path: '/student/task-book', icon: DocumentChecked },
      { title: '开题报告', path: '/student/opening', icon: Notebook },
      { title: '中期检查', path: '/student/midterm', icon: DataLine },
      { title: '终期材料', path: '/student/final', icon: Files, mobile: '终期材料' },
      { title: '毕业材料', path: '/student/material', icon: FolderOpened },
      { title: '正式答辩', path: '/student/my-defense', icon: User, mobile: '正式答辩' },
      { title: '成果归档', path: '/student/my-archive', icon: Management },
    ] },
    { title: 'AI 学习工具', items: [
      { title: '知识问答', path: '/student/ai-chat', icon: ChatDotRound, requiresAi: true },
      { title: '知识准备', path: '/student/ai-knowledge', icon: Reading, requiresAi: true },
      { title: '模拟答辩', path: '/student/ai-defense', icon: Mic, requiresAi: true },
      { title: '练习报告', path: '/student/ai-report', icon: Histogram, mobile: '练习报告' },
    ] },
  ],
  TEACHER: [
    { title: '指导工作', items: [
      { title: '导师工作台', path: '/teacher/home', icon: House, mobile: '工作台' },
      { title: '学生进度', path: '/teacher/students', icon: Odometer, heading: '学生全流程进度',
        description: '跟进指导学生的进度和未完成事项。' },
      { title: '过程指导记录', path: '/teacher/guidance', icon: Calendar, mobile: '指导记录' },
      { title: '指导任务', path: '/teacher/tasks', icon: List },
    ] },
    { title: '阶段审核', items: [
      { title: '我的题目', path: '/teacher/topics', icon: Collection,
        description: '管理毕业设计课题与学生自拟题目。' },
      { title: '选题审核', path: '/teacher/selections', icon: Flag,
        description: '录取前请核对课题名额，驳回时请说明原因。' },
      { title: '任务书下发', path: '/teacher/task-books', icon: DocumentChecked },
      { title: '开题审核', path: '/teacher/opening', icon: Notebook, heading: '开题报告审核',
        description: '核对研究方案、技术路线与进度计划。' },
      { title: '中期审核', path: '/teacher/midterm', icon: DataLine, heading: '中期检查审核',
        description: '核对阶段成果、后续计划与指导记录。' },
      { title: '终期审核', path: '/teacher/final', icon: Files, mobile: '材料审核', heading: '终期材料审核',
        description: '核对修订内容，材料意见与正式评分分开记录。' },
      { title: '毕业材料审核', path: '/teacher/materials', icon: FolderOpened,
        description: '核对论文、查重报告与配套文件。' },
      { title: '评阅与答辩', path: '/teacher/review-workbench', icon: Mic,
        description: '查看由你负责的评阅与答辩任务。' },
    ] },
    { title: 'AI 指导工具', items: [
      { title: '进度分析', path: '/teacher/ai-progress', icon: Histogram, requiresAi: true, heading: 'AI 进度分析',
        description: '结合指导记录和阶段进度查看风险提示。' },
      { title: '智能指导助手', path: '/teacher/ai-assistant', icon: 'spark', requiresAi: true },
    ] },
  ],
  ADMIN: [
    { title: '教学总览', items: [
      { title: '教务工作台', path: '/admin/home', icon: House, mobile: '工作台' },
      { title: '数据统计', path: '/admin/statistics', icon: Histogram },
      { title: '毕设进度', path: '/admin/progress', icon: Odometer,
        description: '按阶段查看进度，筛选需要跟进的学生。' },
    ] },
    { title: '毕设管理', items: [
      { title: '题目信息', path: '/admin/topics', icon: Collection,
        description: '查看各专业出题情况、指导教师与选题名额。' },
      { title: '选题审核', path: '/admin/selections', icon: Flag,
        description: '处理选题、改题和换题申请。' },
      { title: '开题报告', path: '/admin/opening', icon: Notebook, heading: '开题报告管理',
        description: '查询开题报告提交状态和审核记录。' },
      { title: '中期检查', path: '/admin/midterm', icon: DataLine, heading: '中期检查管理',
        description: '查询中期检查提交状态和审核记录。' },
      { title: '终期材料', path: '/admin/final', icon: Files, heading: '终期材料管理',
        description: '核对终期材料和审核记录，正式成绩在成绩复核中发布。' },
      { title: '毕业材料', path: '/admin/materials', icon: FolderOpened, heading: '毕业材料管理',
        description: '核对论文定稿、配套材料和审核进度。' },
      { title: '成果归档', path: '/admin/archive', icon: Management,
        description: '核对正式结论、审核通过的材料与归档原件。' },
    ] },
    { title: '答辩与成绩', items: [
      { title: '答辩排期', path: '/admin/defense-schedule', icon: Calendar, mobile: '答辩排期',
        description: '核对答辩资格，安排场次、评委与学生席位。' },
      { title: '成绩复核', path: '/admin/score-review', icon: DocumentChecked, mobile: '成绩复核',
        description: '按场次和席位核对出席、评分完整性和计分结果。' },
      { title: '优秀论文评选', path: '/admin/excellence', icon: Medal,
        description: '按已发布的终期结论核实资格，评定优秀论文。' },
    ] },
    { title: '管理与配置', items: [
      { title: '公告管理', path: '/admin/announcements', icon: Bell,
        description: '管理公告内容、发布状态和可见范围。' },
      { title: '用户与组织', path: '/admin/users', icon: User,
        description: '按身份管理账号、组织归属与基本资料。' },
      { title: '系统设置', path: '/admin/settings', icon: Setting },
      { title: '学年与阶段', path: '/admin/academic-schedule', icon: Clock },
      { title: '提示词配置', path: '/admin/prompts', icon: EditPen },
      { title: '操作日志', path: '/admin/logs', icon: Tickets },
      { title: 'AI 调用日志', path: '/admin/ai-logs', icon: Cpu },
      { title: '智能运维助手', path: '/admin/ai-assistant', icon: 'spark', requiresAi: true },
    ] },
  ],
}
