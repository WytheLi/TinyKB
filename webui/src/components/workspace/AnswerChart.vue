<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { init, use, type ECharts } from 'echarts/core'
import { CanvasRenderer } from 'echarts/renderers'
import { BarChart, LineChart, PieChart, ScatterChart } from 'echarts/charts'
import { GridComponent, LegendComponent, TitleComponent, TooltipComponent } from 'echarts/components'

use([CanvasRenderer, BarChart, LineChart, PieChart, ScatterChart, GridComponent, LegendComponent, TitleComponent, TooltipComponent])
const props = defineProps<{ source: string }>()
const target = ref<HTMLElement>()
const invalid = ref(false)
let chart: ECharts | undefined
let observer: ResizeObserver | undefined

/** 只读取 JSON 数据与常用图表类型，不执行模型提供的脚本、链接或格式化函数。 */
function render() {
  if (!target.value) return
  try {
    const options = JSON.parse(props.source)
    const series = (Array.isArray(options.series) ? options.series : [options.series]).map((row: Record<string, unknown>) => {
      if (!Array.isArray(row.data) || !['bar', 'line', 'pie', 'scatter'].includes(String(row.type))) throw Error('无效图表')
      const data = row.data.map(item => typeof item === 'object' && item !== null && !Array.isArray(item)
        ? { value: item.value, name: String(item.name ?? '') } : item)
      return { name: String(row.name || ''), type: row.type, data, smooth: !!row.smooth }
    })
    const axis = Array.isArray(options.xAxis) ? options.xAxis[0] : options.xAxis
    const cartesian = series.some((row: { type: string }) => row.type !== 'pie')
    chart ??= init(target.value)
    chart.setOption({
      animation: false, title: { text: String(options.title?.text || '') }, tooltip: { renderMode: 'richText' },
      legend: { bottom: 0 }, series,
      ...(cartesian ? { xAxis: { type: axis?.type === 'value' ? 'value' : 'category', data: axis?.data?.map(String) }, yAxis: { type: 'value' } } : {})
    }, true)
    invalid.value = false
  } catch { invalid.value = true }
}
onMounted(() => {
  render()
  observer = new ResizeObserver(() => chart?.resize())
  observer.observe(target.value!)
})
watch(() => props.source, render)
onBeforeUnmount(() => { observer?.disconnect(); chart?.dispose() })
</script>

<template>
  <div ref="target" v-show="!invalid" class="chart" role="img" aria-label="回答图表"></div>
  <pre v-if="invalid">{{ source }}</pre>
</template>

<style scoped>
.chart { width: 100%; height: 300px }
</style>
