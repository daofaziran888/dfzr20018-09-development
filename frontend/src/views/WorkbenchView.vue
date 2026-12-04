<template>
  <section class="page" :data-module="meta.key">
    <header class="page-head">
      <div>
        <h2>{{ meta.name }}</h2>
        <p class="page-desc">{{ meta.desc }}</p>
      </div>
      <div class="page-actions">
        <button class="btn primary" data-testid="open-create" type="button" @click="openCreate">
          登记{{ meta.entity }}
        </button>
        <button class="btn" data-testid="export" type="button" @click="exportRows">
          导出{{ meta.name }}清单
        </button>
      </div>
    </header>

    <div class="stat-row">
      <article v-for="item in stats" :key="item.label" class="stat-card">
        <span class="stat-label">{{ item.label }}</span>
        <strong class="stat-value">{{ item.value }}</strong>
      </article>
    </div>

    <p class="status-legend">
      <span v-for="item in statusSummary" :key="item.status" class="legend-item">
        {{ item.status }}：{{ item.count }}
      </span>
    </p>

    <form class="filter-bar" @submit.prevent="reload">
      <label v-for="field in filterFields" :key="field" class="filter-item">
        <span>{{ field }}</span>
        <input v-model="filters[field]" :data-testid="`filter-${field}`" :placeholder="`按${field}检索`" />
      </label>
      <button class="btn" data-testid="query" type="submit">查询</button>
      <button class="btn ghost" data-testid="reset" type="button" @click="resetFilters">重置条件</button>
    </form>

    <div class="table-scroll"><table class="data-table">
      <thead>
        <tr>
          <th v-for="column in meta.fields" :key="column">{{ column }}</th>
          <th>当前状态</th>
          <th>可执行动作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="String(row.id)" :data-testid="`row-${row.id}`" :data-status="String(row.status)">
          <td v-for="column in meta.fields" :key="column">{{ row[column] ?? '—' }}</td>
          <td>
            {{ row.status }}
            <span v-if="row.是否错架样本 === '是'" class="tag tag-warn" title="样本采于货架位置修正之前，只留作记录不能解封">错架样本</span>
          </td>
          <td class="row-actions">
            <button
              v-for="action in meta.actions"
              :key="action"
              class="link"
              type="button"
              :data-testid="`action-${row.id}-${action}`"
              @click="runAction(action, row)"
            >
              {{ action }}
            </button>
            <template v-if="isLoadingRequest">
              <button class="link" type="button" :data-testid="`handover-${row.id}`" @click="openHandover(row)">
                登记交接
              </button>
              <button class="link" type="button" :data-testid="`waiting-${row.id}`" @click="openWaiting(row)">
                等待查询
              </button>
            </template>
          </td>
        </tr>
        <tr v-if="!rows.length">
          <td :colspan="meta.fields.length + 2" class="empty-state">
            暂无{{ meta.name }}数据，可先登记{{ meta.entity }}
          </td>
        </tr>
      </tbody>
    </table></div>

    <div v-if="handoverRow" class="modal-backdrop" data-testid="handover-modal">
      <form class="modal" @submit.prevent="submitHandover">
        <h3>登记库边交接 · {{ handoverRow.登记编号 }}</h3>
        <p class="form-hint">只登记实际交到车边的箱；封存中的箱会被拦截，未实交箱保留在架可继续追查。</p>
        <label class="create-field">
          <span>实交箱号（多个用顿号/逗号分隔）</span>
          <input v-model="handoverBoxes" data-testid="handover-boxes" required />
        </label>
        <label class="create-field">
          <span>交接时间</span>
          <input v-model="handoverTime" data-testid="handover-time" placeholder="YYYY-MM-DD HH:MM" required />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="handoverRow = null">取消</button>
          <button class="btn primary" data-testid="submit-handover" type="submit" :disabled="creating">
            {{ creating ? '提交中…' : '确认交接' }}
          </button>
        </div>
      </form>
    </div>

    <div v-if="waitingDetail" class="modal-backdrop" data-testid="waiting-modal">
      <div class="modal">
        <h3>待离库等待查询 · {{ waitingDetail.装车请求 }}</h3>
        <p class="form-hint">
          车辆 {{ waitingDetail.车队车辆 }}；
          {{ waitingDetail.是否离库 ? '已离库' : '尚未离库' }}；
          未实交且受影响箱：{{ waitingDetail.未实交且受影响箱.join('、') || '无' }}
        </p>
        <div v-for="seal in waitingDetail.等待项" :key="seal.封存编号" class="waiting-block">
          <p><strong>{{ seal.封存编号 }}</strong>（{{ seal.封存状态 }}）原因：{{ seal.封存原因 }}</p>
          <p>受影响箱：{{ seal.受影响箱.join('、') }}</p>
          <p v-if="seal.等待复测.length">
            等待复测：
            <span v-for="retest in seal.等待复测" :key="retest.复测编号" class="waiting-chip">
              {{ retest.复测编号 }}·{{ retest.状态 }}<template v-if="retest.是否错架样本 === '是'">·错架样本</template>
            </span>
          </p>
          <p v-else class="muted">复测尚未登记</p>
          <p v-if="seal.解封凭证.length">
            解封凭证：
            <span v-for="voucher in seal.解封凭证" :key="voucher.凭证编号" class="waiting-chip">
              {{ voucher.凭证编号 }}·{{ voucher.状态 }}
            </span>
          </p>
        </div>
        <p v-if="!waitingDetail.等待项.length" class="muted">当前没有生效封存或待确认复测。</p>
        <div class="page-actions">
          <button class="btn primary" type="button" @click="waitingDetail = null">关闭</button>
        </div>
      </div>
    </div>

    <div v-if="showCreate" class="modal-backdrop" data-testid="create-modal">
      <form class="modal" @submit.prevent="submitCreate">
        <h3>登记{{ meta.entity }}</h3>
        <label v-for="field in createFields" :key="field" class="create-field">
          <span>{{ field }}</span>
          <input v-model="createValues[field]" :data-testid="`create-${field}`" :required="meta.fields.slice(0, 3).includes(field)" />
        </label>
        <p v-if="readonlyHint" class="form-hint">{{ readonlyHint }}</p>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" data-testid="submit-create" type="submit" :disabled="creating">
            {{ creating ? '提交中…' : '确认登记' }}
          </button>
        </div>
      </form>
    </div>

    <footer class="page-foot">
      <span>共 {{ total }} 条{{ meta.name }}记录</span>
      <span v-if="errorMessage" class="error-text">{{ errorMessage }}</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  createEntry,
  downloadEntries,
  fetchWaitingDetail,
  listEntries,
  moduleMeta,
  registerHandover,
  runAction as applyAction,
} from '@/api/backend-service'
import type { EntryRow, WaitingDetail } from '@/data/types'

const props = defineProps<{ moduleKey: string }>()
const meta = moduleMeta(props.moduleKey)
const rows = ref<EntryRow[]>([])
const total = ref(0)
const errorMessage = ref('')
const filters = ref<Record<string, string>>({})
const filterFields = meta.fields.slice(0, 3)
const showCreate = ref(false)
const creating = ref(false)
const createValues = ref<Record<string, string>>({})
// 封存流转模块的编号、快照箱号、核销信息由后端生成，登记弹窗只收集可填字段。
const createFields = meta.createFields ?? meta.fields
const readonlyHint = createFields.some((field) => !meta.fields.includes(field))
  ? ''
  : createFields.length < meta.fields.length
    ? `以下字段由系统自动生成或由流程动作更新，无需填写：${meta.fields.filter((field) => !createFields.includes(field)).join('、')}`
    : ''
// 自定义状态模块用“非终态记录”统计待处理，用最后一个状态统计已完成。
const terminalStatus = meta.statuses[meta.statuses.length - 1]
const workingStatuses = meta.statuses.slice(0, -1)
const stats = computed(() => [
  { label: meta.metrics[0], value: total.value },
  {
    label: meta.metrics[1],
    value: rows.value.filter((row) => workingStatuses.includes(String(row.status)) && row.pending).length,
  },
  {
    label: meta.metrics[2],
    value: rows.value.filter((row) => String(row.status) === terminalStatus).length,
  },
])
const statusSummary = computed(() =>
  meta.statuses.map((status) => ({
    status,
    count: rows.value.filter((row) => String(row.status) === status).length,
  })),
)

function resetFilters() {
  filters.value = {}
  void reload()
}

async function exportRows() {
  errorMessage.value = ''
  try {
    await downloadEntries(meta.key, filters.value)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '导出失败'
  }
}

function openCreate() {
  createValues.value = Object.fromEntries(createFields.map((field) => [field, '']))
  errorMessage.value = ''
  showCreate.value = true
}

async function submitCreate() {
  creating.value = true
  errorMessage.value = ''
  try {
    const result = await createEntry(meta.key, createValues.value)
    if (!result.ok) throw new Error(result.message)
    showCreate.value = false
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '登记失败'
  } finally {
    creating.value = false
  }
}

async function runAction(action: string, row: EntryRow) {
  errorMessage.value = ''
  try {
    const result = await applyAction(meta.key, Number(row.id), action)
    if (!result.ok) throw new Error(result.message)
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  }
}

// 装车请求模块的两个跨领域操作：库边交接登记与待离库等待查询。
const isLoadingRequest = computed(() => meta.key === 'loading_request')
const handoverRow = ref<EntryRow | null>(null)
const handoverBoxes = ref('')
const handoverTime = ref('')
const waitingDetail = ref<WaitingDetail | null>(null)

function openHandover(row: EntryRow) {
  handoverRow.value = row
  handoverBoxes.value = String(row.请求箱号 ?? '')
  handoverTime.value = ''
  errorMessage.value = ''
}

async function submitHandover() {
  if (!handoverRow.value) return
  creating.value = true
  errorMessage.value = ''
  try {
    const boxes = handoverBoxes.value
      .split(/[、,，;；\s]+/)
      .map((item) => item.trim())
      .filter(Boolean)
    const result = await registerHandover(Number(handoverRow.value.id), boxes, handoverTime.value)
    if (!result.ok) throw new Error(result.message)
    handoverRow.value = null
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '交接登记失败'
  } finally {
    creating.value = false
  }
}

async function openWaiting(row: EntryRow) {
  errorMessage.value = ''
  try {
    waitingDetail.value = await fetchWaitingDetail(Number(row.id))
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '等待查询失败'
  }
}

let requestNumber = 0
async function reload() {
  const current = ++requestNumber
  errorMessage.value = ''
  try {
    const payload = await listEntries(meta.key, filters.value)
    if (current !== requestNumber) return
    rows.value = payload.items
    total.value = payload.total
  } catch (error) {
    if (current === requestNumber) errorMessage.value = error instanceof Error ? error.message : '业务列表读取失败'
  }
}

onMounted(reload)
</script>
