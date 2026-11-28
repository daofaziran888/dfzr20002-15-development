<template>
  <section class="page">
    <header class="page-head">
      <div>
        <h2>家具搬移调度</h2>
        <p class="page-desc">
          按搬移状态查看谁能先用通道、车到目标展位由谁接收；用搬移单回查关联占位和接收人。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn primary" data-testid="refresh-moves" type="button" @click="refresh">
          刷新调度
        </button>
      </div>
    </header>

    <p v-if="errorMessage" class="error-text">{{ errorMessage }}</p>

    <form class="filter-bar" @submit.prevent="submitTrace">
      <label class="filter-item">
        <span>搬移状态</span>
        <select v-model="moveStatus" data-testid="move-status" @change="refresh">
          <option value="">全部</option>
          <option v-for="status in statuses" :key="status" :value="status">{{ status }}</option>
        </select>
      </label>
      <label class="filter-item">
        <span>搬移单号回查</span>
        <input v-model="traceRef" placeholder="如 FUMO-0001" data-testid="trace-input" />
      </label>
      <button class="btn primary" data-testid="trace-submit" type="submit">回查关联占位</button>
    </form>

    <section v-if="board" class="dashboard-card">
      <h4>按搬移状态（{{ board.move_status }}）共 {{ board.total }} 张搬移单</h4>
      <article
        v-for="passage in board.passages"
        :key="passage.passage"
        class="passage-card"
        :class="passage.conflict_count ? 'quota-warn' : 'quota-ok'"
      >
        <div class="passage-head">
          <strong>{{ passage.passage }}</strong>
          <span v-if="passage.can_use_first" class="text-success">
            先用：{{ passage.can_use_first.move_no }}（{{ passage.can_use_first.move_status }}）
            → 车到 {{ passage.can_use_first.target_booth }} 由 {{ passage.can_use_first.receiver }} 接收
          </span>
          <span v-else class="empty-state">暂无待通行预约</span>
          <span v-if="passage.conflict_count" class="text-danger">
            ⚠ {{ passage.conflict_count }} 处通行预约冲突，同一时段只够一辆车通过
          </span>
        </div>
        <table class="data-table">
          <thead>
            <tr>
              <th>预约编号</th>
              <th>搬移单</th>
              <th>搬移状态</th>
              <th>时段</th>
              <th>推车数</th>
              <th>当前保管人</th>
              <th>接收人</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="item in passage.reservations" :key="item.reservation_no" :data-status="item.move_status">
              <td>{{ item.reservation_no }}</td>
              <td>{{ item.move_no }}</td>
              <td>{{ item.move_status }}</td>
              <td>{{ item.window_start }} – {{ item.window_end }}</td>
              <td>{{ item.cart_count }}</td>
              <td>{{ item.custodian || '—' }}</td>
              <td>{{ item.receiver || '—' }}</td>
            </tr>
          </tbody>
        </table>
      </article>
      <p v-if="!board.passages.length" class="empty-state">该状态下没有通道预约</p>
    </section>

    <section v-if="trace" class="info-card" data-testid="move-trace">
      <h4>搬移单 {{ trace.move['搬移单号'] }} 回查</h4>
      <dl class="trace-grid">
        <div><dt>当前保管人</dt><dd>{{ trace.custodian || '—' }}</dd></div>
        <div><dt>接收人</dt><dd>{{ trace.receiver || '—' }}</dd></div>
        <div>
          <dt>源占位</dt>
          <dd>
            {{ trace.source_occupancy?.['占位编号'] ?? '—' }}
            （{{ trace.source_occupancy?.['status'] ?? '—' }}，{{ trace.source_is_free ? '已空出' : '仍占用' }}）
          </dd>
        </div>
        <div>
          <dt>目标占位</dt>
          <dd>
            {{ trace.target_occupancy?.['占位编号'] ?? '—' }}
            （{{ trace.target_occupancy?.['status'] ?? '—' }}）
          </dd>
        </div>
        <div><dt>家具单件</dt><dd>{{ trace.item?.['单件编号'] ?? trace.move['家具单件'] }}</dd></div>
        <div><dt>关联占位数</dt><dd>{{ trace.occupancy_count }}</dd></div>
      </dl>
      <p v-if="trace.move.status === '待搬移'">
        <button class="btn" type="button" data-testid="handoff-move" @click="handoff(trace.move['搬移单号'])">
          交给搬运组（车出门）
        </button>
      </p>
      <p v-if="trace.move.status === '搬移中'">
        <button class="btn primary" type="button" data-testid="complete-move" @click="complete(trace.move['搬移单号'])">
          车到目标展位，完成接收
        </button>
      </p>
    </section>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'

import {
  completeFurnitureMove,
  fetchFurnitureMoves,
  fetchMoveTrace,
  handoffFurnitureMove,
} from '@/api/exhibition-client'
import type { MovePassageBoard, MoveTrace } from '@/data/exhibition-types'

const statuses = ['待搬移', '搬移中', '已完成']
const moveStatus = ref('')
const board = ref<MovePassageBoard | null>(null)
const traceRef = ref('')
const trace = ref<MoveTrace | null>(null)
const errorMessage = ref('')

async function refresh() {
  errorMessage.value = ''
  try {
    board.value = await fetchFurnitureMoves(moveStatus.value || undefined)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '搬移调度读取失败'
  }
}

async function traceMove(refText: string) {
  errorMessage.value = ''
  try {
    trace.value = await fetchMoveTrace(refText)
  } catch (error) {
    trace.value = null
    errorMessage.value = error instanceof Error ? error.message : '搬移单回查失败'
  }
}

async function handoff(moveNo: string) {
  const result = await handoffFurnitureMove(moveNo, '搬运组')
  if (!result.ok) {
    errorMessage.value = result.reason
    return
  }
  await Promise.all([refresh(), traceMove(moveNo)])
}

async function complete(moveNo: string) {
  const result = await completeFurnitureMove(moveNo)
  if (!result.ok) {
    errorMessage.value = result.reason
    return
  }
  await Promise.all([refresh(), traceMove(moveNo)])
}

async function submitTrace() {
  if (!traceRef.value.trim()) return
  await traceMove(traceRef.value.trim())
}

onMounted(refresh)
</script>

<style scoped>
.dashboard-card { background: #f8f9fa; border-radius: 8px; padding: 16px; margin-bottom: 16px; }
.dashboard-card h4 { margin: 0 0 12px; color: #333; }
.passage-card { padding: 12px; border-radius: 6px; margin-bottom: 12px; }
.quota-ok { background: #f6ffed; }
.quota-warn { background: #fff7e6; }
.passage-head { display: flex; gap: 16px; flex-wrap: wrap; align-items: center; margin-bottom: 8px; font-size: 13px; }
.info-card { background: #f8f9fa; border-radius: 8px; padding: 16px; margin-bottom: 16px; }
.info-card h4 { margin: 0 0 8px; color: #333; }
.trace-grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; margin: 0; }
.trace-grid dt { font-size: 12px; color: #999; }
.trace-grid dd { margin: 0 0 4px 0; font-size: 14px; }
.text-success { color: #52c41a; }
.text-danger { color: #f5222d; }
</style>
