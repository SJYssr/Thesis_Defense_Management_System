<script setup lang="ts">
import { computed } from 'vue'
import { useUserStore } from '@/stores/user'
import { academicYear, schoolName } from '@/stores/app'
import './dashboard.css'

defineProps<{ detail?: string }>()
const account = useUserStore()
const now = new Date()
const hour = now.getHours()
const greeting = hour < 6 ? '你好' : hour < 12 ? '上午好' : hour < 14 ? '中午好' : hour < 18 ? '下午好' : '晚上好'
const today = new Intl.DateTimeFormat('zh-CN', {
  month: 'long', day: 'numeric', weekday: 'long', year: 'numeric',
}).format(now).replace('星期', '，星期')
const title = computed(() => {
  const name = account.user?.real_name
  if (account.role === 'ADMIN') return '教务工作台'
  if (account.role === 'TEACHER') return name ? `${name}老师，${greeting}` : `老师，${greeting}`
  return `${greeting}，${name || '同学'}`
})
</script>

<template>
  <header class="dash-heading">
    <div>
      <h1>{{ title }}</h1>
      <p>
        <span v-if="account.role === 'ADMIN' && academicYear">{{ academicYear.replace('-', ' — ') }} 学年</span>
        <span>{{ today }}</span>
        <span v-if="detail || account.user?.department || schoolName">{{ detail || account.user?.department || schoolName }}</span>
      </p>
    </div>
    <div v-if="$slots.default" class="dash-actions"><slot /></div>
  </header>
</template>
