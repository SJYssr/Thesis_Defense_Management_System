import { onBeforeUnmount } from 'vue'
import { ElMessage } from 'element-plus'
import type { ECharts } from './echarts'

type ChartOn = (element?: HTMLElement) => ECharts | undefined

/** 在页面内容就绪后绘图，复用实例并跟随容器尺寸变化。 */
export function usePageCharts(draw: (chartOn: ChartOn) => void) {
  const charts = new Map<HTMLElement, ECharts>()
  let frame = 0
  const observer = new ResizeObserver(() => {
    // 等父级栅格完成本轮排版再改画布尺寸，避免在观察回调内反复触发布局。
    if (frame) return
    frame = requestAnimationFrame(() => {
      frame = 0
      for (const [element, chart] of charts) {
        if (!element.isConnected || !element.clientWidth || !element.clientHeight) continue
        if (chart.getWidth() !== element.clientWidth || chart.getHeight() !== element.clientHeight) {
          chart.resize()
        }
      }
    })
  })
  let mounted = true
  let revision = 0
  onBeforeUnmount(() => {
    mounted = false
    observer.disconnect()
    cancelAnimationFrame(frame)
    charts.forEach(chart => chart.dispose())
    charts.clear()
  })

  return async function renderCharts() {
    if (!mounted) return
    const request = ++revision
    try {
      const { default: echarts } = await import('./echarts')
      if (!mounted || request !== revision) return
      draw(element => {
        if (!element) return
        let chart = charts.get(element)
        if (!chart) {
          chart = echarts.init(element)
          charts.set(element, chart)
          observer.observe(element)
        }
        return chart
      })
    } catch (error) {
      if (mounted && request === revision) {
        console.error('图表绘制失败', error)
        ElMessage.error('图表加载失败，请刷新页面重试')
      }
    }
  }
}
