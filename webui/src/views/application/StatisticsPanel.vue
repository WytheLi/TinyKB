<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { RangePicker, Select, Spin, Statistic } from 'ant-design-vue'
import { api } from '@/api/workspace'
import { useJob } from '@/api/application'

const props = defineProps<{ path: string }>()
const ranges = [7, 30, 90].map(value => ({ value, label: '过去' + value + '天' }))
const metrics = {
  chat_record_count: '提问数', customer_num: '活跃用户', customer_added_count: '新增用户',
  star_num: '赞同', trample_num: '反对', tokens_num: '消耗 Tokens'
}
type Metric = keyof typeof metrics
type Totals = Record<Metric, number>
type Row = Totals & { day: string }
const range = ref<[string, string]>(['', ''])
const days = ref<number>()
const metric = ref<Metric>('chat_record_count')
const totals = ref<Partial<Totals>>({})
const rows = ref<Row[]>([])
const { run, busy } = useJob()
const maximum = computed(() => Math.max(1, ...rows.value.map(row => row[metric.value] || 0)))
const points = computed(() => rows.value.map((row, index) => ({
  x: rows.value.length === 1 ? 500 : 8 + index * 984 / (rows.value.length - 1),
  y: 148 - 140 * (row[metric.value] || 0) / maximum.value,
  label: row.day + ' · ' + metrics[metric.value] + ' ' + (row[metric.value] || 0)
})))

/** 以本地日历生成日期字符串，避免跨 UTC 日界线后起止日期提前一天。 */
function localDay(date: Date) {
  return [date.getFullYear(), String(date.getMonth() + 1).padStart(2, '0'), String(date.getDate()).padStart(2, '0')].join('-')
}

/** 汇总与趋势同时刷新，避免展示不同时间段的数据。 */
function refresh() {
  const params = { start_time: range.value[0], end_time: range.value[1] }
  void run(async () => {
    const base = props.path + '/statistics/chat_record_aggregate'
    const [summary, trend] = await Promise.all([
      api<Totals>(base, 'GET', undefined, params), api<Row[]>(base + '_trend', 'GET', undefined, params)
    ])
    totals.value = summary
    rows.value = trend
  })
}

/** 快捷范围包含今天。 */
function preset() {
  const start = new Date()
  start.setDate(start.getDate() - (days.value || 7) + 1)
  range.value = [localDay(start), localDay(new Date())]
  refresh()
}
onMounted(() => { days.value = 7; preset() })
</script>

<template>
  <section class="wk-panel stats">
    <div class="wk-between">
      <h2>监控统计</h2>
      <div class="wk-toolbar">
        <Select v-model:value="days" :disabled="busy" placeholder="自定义" :options="ranges" style="width:120px" @change="preset" />
        <RangePicker v-model:value="range" value-format="YYYY-MM-DD" :allow-clear="false" :disabled="busy"
          @change="days = undefined; refresh()" />
      </div>
    </div>
    <Spin :spinning="busy">
      <div class="metrics">
        <button v-for="(label, field) in metrics" :key="field" :aria-pressed="metric === field" @click="metric = field">
          <Statistic :title="label" :value="totals[field] || 0" />
        </button>
      </div>
      <div class="wk-between wk-muted"><strong>{{ metrics[metric] }}趋势</strong>最高 {{ maximum === 1 && !totals[metric] ? 0 : maximum }}</div>
      <svg viewBox="0 0 1000 160" role="img" :aria-label="metrics[metric] + '按日趋势'">
        <path d="M8 8H992 M8 78H992 M8 148H992" stroke="#dce7e6" stroke-dasharray="5,5" />
        <polyline :points="points.map(p => p.x + ',' + p.y).join(' ')" fill="none" stroke="#147567" stroke-width="3" />
        <circle v-for="p in points" :key="p.label" :cx="p.x" :cy="p.y" r="4" fill="#147567"><title>{{ p.label }}</title></circle>
      </svg>
      <div class="wk-between wk-muted"><span>{{ rows[0]?.day }}</span><span>{{ rows.at(-1)?.day }}</span></div>
    </Spin>
  </section>
</template>

<style scoped>
.stats { margin-top: 20px }
.metrics { display: grid; grid-template-columns: repeat(auto-fit, minmax(120px, 1fr)); gap: 10px; margin: 18px 0 }
button { text-align: left; padding: 14px; border: 1px solid #dce7e6; border-radius: 10px; background: white; cursor: pointer }
button[aria-pressed=true] { background: #eff8f5; border-color: #147567 }
svg { display: block; width: 100%; margin: 10px 0 }
</style>
