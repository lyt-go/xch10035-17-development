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
        <button
          v-if="meta.key === 'archive_report'"
          class="btn primary"
          data-testid="archive-batch-entry"
          type="button"
          @click="openBatchEntry"
        >
          多选归档交割{{ selectedCount ? `（已选 ${selectedCount} 卷）` : '' }}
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
          <th v-if="meta.key === 'archive_report'" class="select-col">
            <input
              type="checkbox"
              data-testid="archive-select-all"
              :checked="allVisibleSelected"
              @change="toggleSelectAll($event)"
            />
          </th>
          <th v-for="column in meta.fields" :key="column">{{ column }}</th>
          <th v-if="meta.key === 'archive_report'">归档号（原卷号）</th>
          <th v-if="meta.key === 'conserve_plan'">复查状态</th>
          <th>当前状态</th>
          <th>可执行动作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="String(row.id)" :data-testid="`row-${row.id}`" :data-status="String(row.status)">
          <td v-if="meta.key === 'archive_report'" class="select-col">
            <input
              type="checkbox"
              :data-testid="`archive-select-${row.id}`"
              :checked="selectedIds.has(Number(row.id))"
              @change="toggleSelectRow(row)"
            />
          </td>
          <td v-for="column in meta.fields" :key="column">{{ row[column] ?? '—' }}</td>
          <td v-if="meta.key === 'archive_report'">
            <span v-if="row['归档号']" class="mono strong">{{ row['归档号'] }}</span>
            <span v-else class="muted">未归档</span>
          </td>
          <td v-if="meta.key === 'conserve_plan'">
            <span v-if="row['复查状态']" class="badge" :class="reviewBadgeClass(String(row['复查状态']))">{{ row['复查状态'] }}</span>
            <span v-else class="muted">—</span>
          </td>
          <td>{{ row.status }}</td>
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
            <button
              v-if="meta.key === 'conserve_plan' && canReview(row)"
              class="link review-link"
              type="button"
              :data-testid="`review-action-${row.id}`"
              @click="openReview(row)"
            >
              验收复查
            </button>
          </td>
        </tr>
        <tr v-if="!rows.length">
          <td :colspan="columnCount" class="empty-state">
            暂无{{ meta.name }}数据，可先登记{{ meta.entity }}
          </td>
        </tr>
      </tbody>
    </table></div>

    <ArchiveBatchPanel
      v-if="meta.key === 'archive_report'"
      ref="batchPanelRef"
      :selected-rows="selectedRows"
      @changed="onBatchChanged"
    />

    <!-- 养护方案：按卷验收复查弹窗 -->
    <div v-if="reviewTarget" class="modal-backdrop" data-testid="conserve-review-modal">
      <form class="modal" @submit.prevent="submitReview">
        <h3>养护验收复查：{{ reviewTarget['方案编号'] }}（{{ reviewTarget['古树编号'] }}）</h3>
        <p class="modal-tip">
          证据编号 {{ reviewTarget['验收编号'] || '—' }}，当前验收状态「{{ reviewTarget.status }}」，
          当前复查状态「{{ reviewTarget['复查状态'] || '未复查' }}」。
        </p>
        <label class="create-field">
          <span>复查结论</span>
          <select v-model="reviewForm.result" data-testid="conserve-review-result">
            <option value="通过">通过（可作为档案归档证据）</option>
            <option value="退回">退回（关联批单该卷办理失败）</option>
          </select>
        </label>
        <label class="create-field">
          <span>复查人</span>
          <input v-model="reviewForm.reviewer" data-testid="conserve-review-reviewer" placeholder="林复核" />
        </label>
        <label class="create-field">
          <span>复查意见</span>
          <input v-model="reviewForm.remark" data-testid="conserve-review-remark" placeholder="材料核对情况" />
        </label>
        <p v-if="reviewError" class="error-text" role="alert">{{ reviewError }}</p>
        <div class="page-actions">
          <button class="btn" type="button" @click="reviewTarget = null">取消</button>
          <button class="btn primary" type="submit" data-testid="conserve-review-submit" :disabled="reviewing">
            {{ reviewing ? '提交中…' : '提交复查' }}
          </button>
        </div>
      </form>
    </div>

    <div v-if="showCreate" class="modal-backdrop" data-testid="create-modal">
      <form class="modal" @submit.prevent="submitCreate">
        <h3>登记{{ meta.entity }}</h3>
        <label v-for="field in meta.fields" :key="field" class="create-field">
          <span>{{ field }}</span>
          <input v-model="createValues[field]" :data-testid="`create-${field}`" :required="meta.fields.slice(0, 3).includes(field)" />
        </label>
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
  listEntries,
  moduleMeta,
  runAction as applyAction,
} from '@/api/backend-service'
import { archiveApi } from '@/api/archive-workflow'
import ArchiveBatchPanel from '@/components/ArchiveBatchPanel.vue'
import type { EntryRow } from '@/data/types'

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

// 保护档案：多选归档交割
const selectedIds = ref<Set<number>>(new Set())
const batchPanelRef = ref<InstanceType<typeof ArchiveBatchPanel> | null>(null)
const selectedRows = computed(() => rows.value.filter((row) => selectedIds.value.has(Number(row.id))))
const selectedCount = computed(() => selectedRows.value.length)
const allVisibleSelected = computed(
  () => rows.value.length > 0 && rows.value.every((row) => selectedIds.value.has(Number(row.id))),
)
const columnCount = computed(
  () =>
    meta.fields.length +
    2 + // 当前状态 + 可执行动作
    (meta.key === 'archive_report' ? 2 : 0) + // 选择列 + 归档号列
    (meta.key === 'conserve_plan' ? 1 : 0), // 复查状态列
)

function toggleSelectRow(row: EntryRow) {
  const id = Number(row.id)
  const next = new Set(selectedIds.value)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  selectedIds.value = next
}

function toggleSelectAll(event: Event) {
  const checked = (event.target as HTMLInputElement).checked
  const next = new Set(selectedIds.value)
  for (const row of rows.value) {
    const id = Number(row.id)
    if (checked) next.add(id)
    else next.delete(id)
  }
  selectedIds.value = next
}

function openBatchEntry() {
  errorMessage.value = ''
  if (!selectedRows.value.length) {
    errorMessage.value = '请先在档案列表勾选要办理归档的卷（A1/A2/A3 等）'
    return
  }
  batchPanelRef.value?.openCreate(selectedRows.value)
}

function onBatchChanged() {
  selectedIds.value = new Set()
  void reload()
}

function reviewBadgeClass(state: string): string {
  if (state === '复查通过') return 'badge-green'
  if (state === '复查退回') return 'badge-red'
  return 'badge-gray'
}

// 养护方案：按卷验收复查
const reviewTarget = ref<EntryRow | null>(null)
const reviewForm = ref({ result: '通过' as '通过' | '退回', reviewer: '林复核', remark: '' })
const reviewError = ref('')
const reviewing = ref(false)

function canReview(row: EntryRow): boolean {
  return Boolean(row['验收编号']) || row.status === '已验收'
}

function openReview(row: EntryRow) {
  reviewTarget.value = row
  reviewForm.value = { result: '通过', reviewer: '林复核', remark: '' }
  reviewError.value = ''
}

async function submitReview() {
  if (!reviewTarget.value) return
  reviewing.value = true
  reviewError.value = ''
  try {
    const result = await archiveApi.reviewEvidence(Number(reviewTarget.value.id), { ...reviewForm.value })
    if (!result.ok) throw new Error(result.message)
    reviewTarget.value = null
    await reload()
  } catch (error) {
    reviewError.value = error instanceof Error ? error.message : '复查提交失败'
  } finally {
    reviewing.value = false
  }
}
const stats = computed(() => [
  { label: meta.metrics[0], value: total.value },
  { label: meta.metrics[1], value: rows.value.filter((row) => row.status === meta.statuses[1]).length },
  {
    label: meta.metrics[2],
    value: rows.value.filter((row) => row.status === (meta.statuses.includes('已确认') ? '已确认' : meta.statuses[meta.statuses.length - 1])).length,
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
  createValues.value = Object.fromEntries(meta.fields.map((field) => [field, '']))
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

<style scoped>
.select-col { width: 36px; text-align: center; }
.select-col input { width: 16px; height: 16px; cursor: pointer; accent-color: #175849; }
.mono { font-family: "IBM Plex Mono", ui-monospace, monospace; font-size: 12px; }
.strong { font-weight: 700; }
.muted { color: var(--muted); }
.badge { display: inline-block; padding: 2px 9px; border-radius: 999px; font-size: 12px; white-space: nowrap; }
.badge-green { background: #e3f2e4; color: #1d6b2e; }
.badge-red { background: #fde7e4; color: #b42318; }
.badge-gray { background: #eef1f4; color: #56616d; }
.review-link { font-weight: 700; }
.modal-tip { color: var(--muted); font-size: 13px; line-height: 1.7; }
.create-field select { width: 100%; box-sizing: border-box; border: 1px solid #9eafa4; border-radius: 6px; padding: 8px; font: inherit; }
</style>
