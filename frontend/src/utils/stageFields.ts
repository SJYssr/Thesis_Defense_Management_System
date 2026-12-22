// 仅用于显示原有表单的历史内容。
export const legacyStageFields: Record<string, { title: string; fields: { key: string; label: string }[] }> = {
  opening: {
    title: '开题报告审核',
    fields: [
      { key: 'title', label: '课题名称' },
      { key: 'topic_source', label: '课题来源' },
      { key: 'topic_category', label: '课题类型' },
      { key: 'research_significance', label: '一、研究意义' },
      { key: 'research_background', label: '二、研究（设计）的目的' },
      { key: 'literature_review', label: '三、文献综述（或设计资料的准备情况）' },
      { key: 'technical_route', label: '四、研究思路' },
      { key: 'research_method', label: '五、研究方法' },
      { key: 'research_content', label: '六、研究内容' },
      { key: 'expected_results', label: '预期成果' },
      { key: 'schedule_plan', label: '七、时间安排' },
      { key: 'references', label: '八、参考文献' },
    ],
  },
  midterm: {
    title: '中期答辩审核',
    fields: [
      { key: 'progress_description', label: '总体进度说明' },
      { key: 'completed_content', label: '已完成内容' },
      { key: 'remaining_content', label: '剩余工作' },
      { key: 'existing_problems', label: '存在问题' },
      { key: 'next_plan', label: '下一步计划' },
    ],
  },
  final: {
    title: '终期答辩审核',
    fields: [
      { key: 'summary', label: '工作总结' },
      { key: 'innovation', label: '创新点' },
      { key: 'technical_solution', label: '技术方案' },
      { key: 'test_result', label: '测试结果' },
    ],
  },
}
