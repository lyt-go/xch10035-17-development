<template>
  <section class="batch-panel" data-testid="archive-batch-panel">
    <div class="panel-head">
      <div>
        <h3>档案归档交割批单（多选办理归档）</h3>
        <p class="panel-hint">
          勾选上方保护档案表中的多卷档案后，点击「多选归档交割」生成批单；每卷必须指定<strong>本卷经办事项</strong>
          （同一古树编号）的养护验收证据。批单按卷独立办理，允许部分失败；已交割卷凭原回执回查，不重复生成归档号。
        </p>
      </div>
      <button class="btn primary" type="button" data-testid="panel-new-batch" @click="openCreate()">
        新建交割批单
        <span v-if="selectedRows.length" class="count-badge">已选 {{ selectedRows.length }} 卷</span>
      </button>
    </div>

    <details class="scenario-guide" data-testid="scenario-guide">
      <summary>📋 A1/A2/A3 → A4 时段竞争演练脚本（点击展开）</summary>
      <ol>
        <li>种子已就绪：A1/A2/A3 为「已审核」归档卷，各自引用本树证据 YS-A1 / YS-A2（<em>复查退回</em>）/ YS-A3；A4 属独立批次并持有 YS-A4。</li>
        <li>勾选 A1、A2、A3 生成批单 <code>B123</code>：A1、A3 成功（归档号 <code>DA-A1</code> / <code>DA-A3</code> 与回执），A2 因 YS-A2 复查退回失败 → 批单「部分失败」，A3 不受影响；A2 的周三 14:00 原凭据 <code>JSDJ-20261209-1400-A2</code> 转「待核」。</li>
        <li>用 A4 独立批次归档后，对「周三 14:00」申请同一时段 → A4 申请登记为「申请中」，与 A2 原预约竞争。</li>
        <li>在批单详情对 A2 卷办理「验收复查 → 通过」，再「重试本卷」→ A2 归档（<code>DA-A2</code>）。</li>
        <li>在时段面板「核对时段」并裁决：<strong>交回原预约给 A2</strong> → A2 仍持原凭据、无需重约，A4 未获分配；或<strong>分配给申请方 A4</strong> → A4 获凭据 <code>JSDJ-20261209-1400-A4</code>，A2 原预约收回，需改约下周一 10:00。</li>
        <li>对 <code>B123</code> 点「重新发送原批次」：A1 仍返回原回执 <code>ARC-RCPT-…</code> 与原卷号 <code>DA-A1</code>，不产生新归档号；回执中冻结的验收情况可随时查询。</li>
      </ol>
    </details>

    <p v-if="errorMessage" class="error-text" role="alert">{{ errorMessage }}</p>

    <!-- ============ 批单列表 ============ -->
    <div class="section-block">
      <div class="section-title">
        <h4>归档交割批单</h4>
        <button class="btn ghost small" type="button" @click="loadAll">刷新</button>
      </div>
      <div class="table-scroll">
        <table class="data-table" data-testid="batch-list">
          <thead>
            <tr>
              <th>批单号</th><th>标题</th><th>档案员</th><th>创建时间</th>
              <th>卷数</th><th>成功</th><th>失败</th><th>状态</th><th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="batch in batches" :key="batch.id" :data-testid="`batch-row-${batch.id}`">
              <td class="mono">{{ batch.batch_no }}</td>
              <td>{{ batch.title }}</td>
              <td>{{ batch.archivist }}</td>
              <td class="nowrap">{{ batch.created_at }}</td>
              <td>{{ batch.total }}</td>
              <td class="ok-text">{{ batch.succeeded }}</td>
              <td :class="{ 'fail-text': batch.failed > 0 }">{{ batch.failed }}</td>
              <td><span class="badge" :class="batchStatusClass(batch.status)">{{ batch.status }}</span></td>
              <td class="row-actions">
                <button class="link" type="button" :data-testid="`batch-detail-${batch.id}`" @click="openDetail(batch.id)">查看批单</button>
                <button class="link" type="button" :data-testid="`batch-resend-${batch.id}`" :disabled="busyBatch === batch.id" @click="resend(batch)">
                  {{ busyBatch === batch.id ? '重发中…' : '重新发送原批次' }}
                </button>
              </td>
            </tr>
            <tr v-if="!batches.length">
              <td colspan="9" class="empty-state">尚无交割批单：在上方勾选档案卷后点击「多选归档交割」</td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <!-- ============ 接收时段与凭据 ============ -->
    <div class="section-block">
      <div class="section-title">
        <h4>外部档案室接收时段 / 接收凭据</h4>
        <button class="btn ghost small" type="button" @click="loadSlots">刷新时段</button>
      </div>
      <div class="slot-grid" data-testid="slot-board">
        <article v-for="slot in slots" :key="slot.slot_id" class="slot-card" :data-testid="`slot-row-${slot.slot_id}`">
          <header>
            <strong>{{ slot.label }}</strong>
            <span class="badge" :class="slot.state === '已满' ? 'badge-gray' : 'badge-green'">{{ slot.state || '可预约' }}</span>
          </header>
          <p class="slot-meta">{{ slot.week_label }} · 容量 {{ slot.capacity }} · {{ slot.note }}</p>
          <ul class="booking-list">
            <li v-for="bk in slot.bookings" :key="bk.booking_id">
              <span class="badge" :class="bookingStatusClass(bk.status)">{{ bk.status }}</span>
              <span class="mono">{{ bk.archive_code }}</span>
              <span v-if="bk.credential_no" class="mono cred">{{ bk.credential_no }}</span>
              <span v-else class="muted">凭据待裁决</span>
              <span class="muted">{{ bk.kind }}<template v-if="bk.batch_no"> · {{ bk.batch_no }}</template></span>
            </li>
            <li v-if="!slot.bookings.length" class="muted">暂无预约</li>
          </ul>
          <div class="slot-actions">
            <button class="btn small" type="button" :data-testid="`slot-audit-${slot.slot_id}`" @click="openAudit(slot.slot_id)">核对预约/凭据</button>
            <button class="btn small primary" type="button" :data-testid="`slot-book-${slot.slot_id}`" @click="openBook(slot)">申请时段</button>
          </div>
        </article>
      </div>

      <div class="credential-query">
        <label>
          <span>接收凭据 / 档案编号核对</span>
          <input v-model="credentialQuery" data-testid="credential-query-input" placeholder="如 JSDJ-20261209-1400-A2 或 A2" @keyup.enter="queryCredential" />
        </label>
        <button class="btn" type="button" data-testid="credential-query-btn" @click="queryCredential">核对凭据</button>
        <div v-if="credentialResult" class="credential-result" data-testid="credential-result">
          <p v-if="credentialResult.current_holder">
            当前有效凭据持有人：<strong>{{ credentialResult.current_holder.archive_code }}</strong>
            （{{ credentialResult.current_holder.slot_label }}，<span class="mono">{{ credentialResult.current_holder.credential_no }}</span>，
            状态 {{ credentialResult.current_holder.status }}）
          </p>
          <p v-else class="fail-text">未查到当前有效接收凭据；历史记录：</p>
          <ul>
            <li v-for="m in credentialResult.matches" :key="m.booking_id + m.slot_id">
              {{ m.slot_label }} · {{ m.archive_code }} · <span class="mono">{{ m.credential_no || '无凭据号' }}</span>
              · <span class="badge" :class="bookingStatusClass(m.status)">{{ m.status }}</span>
            </li>
          </ul>
        </div>
      </div>
    </div>

    <!-- ============ 回执查询 ============ -->
    <div class="section-block">
      <div class="section-title">
        <h4>档案交割回执（含当时验收情况）</h4>
      </div>
      <form class="receipt-query-form" @submit.prevent="queryReceipts">
        <input v-model="receiptCode" data-testid="receipt-query-input" placeholder="按档案编号查询，如 A1" />
        <button class="btn" type="submit" data-testid="receipt-query">查询回执</button>
        <button class="btn ghost" type="button" @click="showAllReceipts">全部回执</button>
      </form>
      <div v-if="queriedReceipts" class="table-scroll" data-testid="receipt-results">
        <table class="data-table">
          <thead>
            <tr><th>回执号</th><th>档案编号</th><th>原卷号(归档号)</th><th>批单</th><th>交割时间</th><th>所用验收证据（当时快照）</th></tr>
          </thead>
          <tbody>
            <tr v-for="r in queriedReceipts" :key="r.receipt_no">
              <td class="mono">{{ r.receipt_no }}</td>
              <td>{{ r.archive_code }}</td>
              <td class="mono strong">{{ r.archive_no }}</td>
              <td class="mono">{{ r.batch_no }}</td>
              <td class="nowrap">{{ r.archived_at }}</td>
              <td>
                <div>{{ r.evidence_snapshot.evidence_code }} · {{ r.evidence_snapshot.acceptance_result }}</div>
                <div class="muted small-text">复查状态：{{ r.evidence_snapshot.review_state }}（{{ r.evidence_snapshot.review_person || '—' }} · {{ r.evidence_snapshot.review_time || '—' }}）</div>
              </td>
            </tr>
            <tr v-if="!queriedReceipts.length">
              <td colspan="6" class="empty-state">该档案暂无交割回执</td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <!-- ============ 新建批单弹窗 ============ -->
    <div v-if="showCreate" class="modal-backdrop" data-testid="batch-create-modal">
      <form class="modal wide" @submit.prevent="submitCreate">
        <h3>生成档案归档交割批单（多选）</h3>
        <p class="modal-tip">每卷只能引用同古树编号（本卷经办事项）的养护验收证据；复查退回的证据会使该卷失败，不影响其他卷。</p>
        <div v-if="!createRows.length" class="empty-state">
          尚未勾选档案卷。请关闭弹窗，在保护档案列表勾选 A1/A2/A3 等卷后再打开。
        </div>
        <div v-else class="create-lines">
          <div v-for="row in createRows" :key="String(row.id)" class="create-line" :data-testid="`create-line-${row['档案编号']}`">
            <div class="create-line-head">
              <strong class="mono">{{ row['档案编号'] }}</strong>
              <span class="muted">{{ row['古树编号'] }} · {{ row['档案类型'] }} · 当前状态 {{ row.status }}</span>
            </div>
            <label class="evidence-pick">
              <span>所用养护验收证据</span>
              <select
                :data-testid="`create-evidence-${row['档案编号']}`"
                :value="evidenceChoice(String(row['档案编号']))"
                @change="onEvidenceChange(String(row['档案编号']), $event)"
              >
                <option value="" disabled>请选择本卷经办事项的验收证据</option>
                <option
                  v-for="ev in evidencesForTree(String(row['古树编号']))"
                  :key="String(ev.id)"
                  :value="Number(ev.id)"
                >
                  {{ ev['验收编号'] || ev.方案编号 }}（{{ ev.status }}/{{ ev['复查状态'] || '未复查' }}）
                </option>
              </select>
              <span v-if="chosenEvidence(String(row['档案编号']))" class="evidence-state" :class="reviewBadgeClass(chosenEvidence(String(row['档案编号'])))">
                复查状态：{{ chosenEvidence(String(row['档案编号']))?.['复查状态'] || '未复查' }}
                <template v-if="chosenEvidence(String(row['档案编号']))?.['复查状态'] === '复查退回'">——该证据将导致本卷办理失败</template>
              </span>
              <span v-else-if="!evidencesForTree(String(row['古树编号'])).length" class="fail-text">
                该古树暂无「已验收」养护证据，请先在养护方案完成验收
              </span>
            </label>
          </div>
        </div>
        <div class="create-meta">
          <label>
            <span>档案员</span>
            <input v-model="createArchivist" data-testid="create-archivist" />
          </label>
          <label>
            <span>关联接收时段（可选）</span>
            <select v-model="createSlotId" data-testid="create-slot">
              <option value="">不关联时段</option>
              <option v-for="s in slots" :key="s.slot_id" :value="s.slot_id">{{ s.label }}（{{ s.state || '可预约' }}）</option>
            </select>
          </label>
        </div>
        <label class="full-label">
          <span>批单备注</span>
          <input v-model="createRemark" data-testid="create-remark" placeholder="如：首批 A1/A2/A3 同批送归档" />
        </label>
        <p v-if="createError" class="error-text" role="alert">{{ createError }}</p>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" type="submit" data-testid="batch-create-submit" :disabled="submitting || !createRows.length">
            {{ submitting ? '逐卷办理中…' : `提交批单（${createRows.length} 卷）` }}
          </button>
        </div>
      </form>
    </div>

    <!-- ============ 批单详情弹窗 ============ -->
    <div v-if="detailBatch" class="modal-backdrop" data-testid="batch-detail-modal" @click.self="closeDetail">
      <div class="modal wide">
        <div class="modal-head">
          <h3>交割批单 {{ detailBatch.batch_no }}
            <span class="badge" :class="batchStatusClass(detailBatch.status)">{{ detailBatch.status }}</span>
          </h3>
          <button class="btn ghost small" type="button" @click="closeDetail">关闭</button>
        </div>
        <p class="modal-tip">{{ detailBatch.title }} · 档案员 {{ detailBatch.archivist }} · 创建于 {{ detailBatch.created_at }}
          <button class="link" type="button" :data-testid="`detail-resend-${detailBatch.id}`" :disabled="busyBatch === detailBatch.id" @click="resend(detailBatch)">
            重新发送原批次
          </button>
        </p>
        <div class="table-scroll">
          <table class="data-table">
            <thead>
              <tr><th>卷</th><th>引用养护验收证据</th><th>当时验收情况</th><th>办理状态</th><th>归档号/回执</th><th>操作</th></tr>
            </thead>
            <tbody>
              <tr v-for="line in detailBatch.items" :key="line.line_id" :data-testid="`detail-line-${detailBatch.id}-${line.line_id}`">
                <td>
                  <strong class="mono">{{ line.archive_code }}</strong>
                  <div class="muted small-text">{{ line.tree_code }}</div>
                </td>
                <td class="mono">{{ line.evidence_code }}<div class="muted small-text">{{ line.plan_no }}</div></td>
                <td class="small-text">
                  <template v-if="line.evidence_snapshot">
                    验收{{ line.evidence_snapshot.acceptance_result }} · 复查状态「{{ line.evidence_snapshot.review_state }}」
                    <div class="muted">{{ line.evidence_snapshot.acceptance_person }} / {{ line.evidence_snapshot.acceptance_date }}</div>
                  </template>
                  <span v-else class="muted">未形成快照（办理未成功）</span>
                </td>
                <td>
                  <span class="badge" :class="lineStatusClass(line.status)">{{ line.status }}</span>
                  <div class="muted small-text">{{ refStateText(line.reference_state) }}</div>
                  <div v-if="line.message" class="line-message">{{ line.message }}</div>
                  <div v-if="line.slot_booking" class="small-text">
                    时段：{{ line.slot_booking.slot_label }} · <span class="mono">{{ line.slot_booking.credential_no || '凭据待裁决' }}</span>（{{ line.slot_booking.status }}）
                  </div>
                </td>
                <td class="small-text">
                  <div v-if="line.archive_no" class="mono strong">卷号 {{ line.archive_no }}</div>
                  <div v-if="line.receipt_no" class="mono">{{ line.receipt_no }}</div>
                  <div v-if="line.archived_at" class="muted">{{ line.archived_at }}</div>
                </td>
                <td class="row-actions">
                  <button
                    v-if="line.status !== '已归档'"
                    class="link" type="button"
                    :data-testid="`line-review-${detailBatch.id}-${line.line_id}`"
                    @click="openLineReview(line)"
                  >验收复查</button>
                  <button
                    v-if="line.status !== '已归档'"
                    class="link" type="button"
                    :data-testid="`line-retry-${detailBatch.id}-${line.line_id}`"
                    :disabled="busyLine === `${detailBatch.id}:${line.line_id}`"
                    @click="retryLine(detailBatch, line)"
                  >{{ busyLine === `${detailBatch.id}:${line.line_id}` ? '办理中…' : '重试本卷' }}</button>
                  <span v-else class="muted small-text">已交割</span>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <div v-if="lineReview" class="review-box" data-testid="line-review-box">
          <h5>按卷办理验收复查：{{ lineReview.line.archive_code }} ← {{ lineReview.line.evidence_code }}</h5>
          <label><span>复查结论</span>
            <select v-model="lineReview.result" data-testid="review-result">
              <option value="通过">通过（可继续归档本卷）</option>
              <option value="退回">退回（本卷继续不可办理）</option>
            </select>
          </label>
          <label><span>复查人</span><input v-model="lineReview.reviewer" data-testid="review-reviewer" placeholder="林复核" /></label>
          <label class="full-label"><span>复查意见</span><textarea v-model="lineReview.remark" rows="2" data-testid="review-remark"></textarea></label>
          <div class="page-actions">
            <button class="btn" type="button" @click="lineReview = null">取消</button>
            <button class="btn primary" type="button" data-testid="review-submit" :disabled="reviewSubmitting" @click="submitLineReview">
              {{ reviewSubmitting ? '提交中…' : '提交复查结论' }}
            </button>
          </div>
        </div>
      </div>
    </div>

    <!-- ============ 时段核对弹窗 ============ -->
    <div v-if="audit" class="modal-backdrop" data-testid="slot-audit-modal" @click.self="audit = null">
      <div class="modal">
        <div class="modal-head">
          <h3>时段核对：{{ audit.slot.label }}</h3>
          <button class="btn ghost small" type="button" @click="audit = null">关闭</button>
        </div>
        <p class="audit-conclusion" data-testid="slot-audit-conclusion">{{ audit.check_conclusion }}</p>
        <dl class="audit-dl">
          <dt>当前接收凭据持有人</dt>
          <dd>
            <template v-if="audit.current_credential_holder">
              <strong>{{ audit.current_credential_holder.archive_code }}</strong>
              <span class="mono">（{{ audit.current_credential_holder.credential_no }}，{{ audit.current_credential_holder.status }}）</span>
            </template>
            <span v-else class="muted">暂无有效凭据（原预约可能待核或已收回）</span>
          </dd>
          <dt>A2 原预约</dt>
          <dd v-if="audit.original_appointment">
            {{ audit.original_appointment.archive_code }} · <span class="mono">{{ audit.original_appointment.credential_no || '无凭据号' }}</span>
            · 状态 <span class="badge" :class="bookingStatusClass(audit.original_appointment.status)">{{ audit.original_appointment.status }}</span>
            <div v-if="audit.original_blocked_reason" class="fail-text">{{ audit.original_blocked_reason }}</div>
          </dd>
          <dd v-else class="muted">未查到 A2 原预约</dd>
          <dt>竞争申请</dt>
          <dd>
            <ul class="compact-list">
              <li v-for="b in audit.competing_applications" :key="b.booking_id">
                {{ b.archive_code }}（{{ b.kind }}<template v-if="b.batch_no"> · {{ b.batch_no }}</template>）
                · <span class="badge" :class="bookingStatusClass(b.status)">{{ b.status }}</span>
                <span v-if="b.credential_no" class="mono"> · {{ b.credential_no }}</span>
              </li>
              <li v-if="!audit.competing_applications.length" class="muted">无</li>
            </ul>
          </dd>
        </dl>
        <p v-if="reconcileMessage" class="error-text" :class="{ 'ok-text': reconcileOk }" data-testid="reconcile-message">{{ reconcileMessage }}</p>
        <div class="page-actions">
          <button
            class="btn primary" type="button"
            :data-testid="`reconcile-return-${audit.slot.slot_id}`"
            :disabled="reconciling"
            @click="reconcile(audit.slot.slot_id, 'return_original')"
          >裁决：交回原预约给 A2（A2 无需重约）</button>
          <button
            class="btn" type="button"
            :data-testid="`reconcile-assign-${audit.slot.slot_id}`"
            :disabled="reconciling"
            @click="reconcile(audit.slot.slot_id, 'assign_application')"
          >裁决：分配给待收申请方（A2 需重约）</button>
        </div>
      </div>
    </div>

    <!-- ============ 时段申请弹窗 ============ -->
    <div v-if="bookSlotTarget" class="modal-backdrop" data-testid="slot-book-modal" @click.self="bookSlotTarget = null">
      <form class="modal" @submit.prevent="submitBook">
        <h3>申请接收时段：{{ bookSlotTarget.label }}</h3>
        <label class="full-label"><span>档案编号</span>
          <input v-model="bookForm.archive_code" data-testid="book-archive-code" placeholder="如 A4" required />
        </label>
        <div class="create-meta">
          <label><span>所属批次号</span><input v-model="bookForm.batch_no" data-testid="book-batch-no" placeholder="如 BATCH-A4" /></label>
          <label><span>批次性质</span>
            <select v-model="bookForm.kind" data-testid="book-kind">
              <option value="独立批次">独立批次</option>
              <option value="归档批单">归档批单</option>
              <option value="归档预约">归档预约</option>
            </select>
          </label>
        </div>
        <label class="full-label"><span>申请人</span><input v-model="bookForm.applicant" data-testid="book-applicant" /></label>
        <label class="full-label"><span>申请说明</span><input v-model="bookForm.remark" data-testid="book-remark" /></label>
        <p v-if="bookError" class="error-text" role="alert">{{ bookError }}</p>
        <div class="page-actions">
          <button class="btn" type="button" @click="bookSlotTarget = null">取消</button>
          <button class="btn primary" type="submit" data-testid="book-submit" :disabled="booking">{{ booking ? '提交中…' : '提交申请' }}</button>
        </div>
      </form>
    </div>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'

import {
  archiveApi,
  type AcceptanceEvidence,
  type ArchiveBatch,
  type ArchiveReceipt,
  type ArchiveSlot,
  type BatchLine,
  type CredentialVerify,
  type SlotAudit,
} from '@/api/archive-workflow'
import type { EntryRow } from '@/data/types'

const props = defineProps<{ selectedRows: EntryRow[] }>()
const emit = defineEmits<{ (event: 'changed'): void }>()

const batches = ref<ArchiveBatch[]>([])
const slots = ref<ArchiveSlot[]>([])
const evidences = ref<AcceptanceEvidence[]>([])
const allReceipts = ref<ArchiveReceipt[]>([])
const errorMessage = ref('')

// 新建批单
const showCreate = ref(false)
const createRows = ref<EntryRow[]>([])
const evidenceChoiceMap = ref<Record<string, number>>({})
const createArchivist = ref('施档案')
const createSlotId = ref('')
const createRemark = ref('')
const createError = ref('')
const submitting = ref(false)

// 批单详情
const detailBatch = ref<ArchiveBatch | null>(null)
const busyBatch = ref<number | null>(null)
const busyLine = ref('')
const lineReview = ref<{ batchRef: string | number; lineId: number; line: BatchLine; result: '通过' | '退回'; reviewer: string; remark: string } | null>(null)
const reviewSubmitting = ref(false)

// 时段
const audit = ref<SlotAudit | null>(null)
const reconciling = ref(false)
const reconcileMessage = ref('')
const reconcileOk = ref(true)
const bookSlotTarget = ref<ArchiveSlot | null>(null)
const booking = ref(false)
const bookError = ref('')
const bookForm = ref({ archive_code: '', batch_no: '', kind: '独立批次', applicant: '施档案', remark: '' })
const credentialQuery = ref('')
const credentialResult = ref<CredentialVerify | null>(null)

// 回执查询
const receiptCode = ref('A1')
const queriedReceipts = ref<ArchiveReceipt[] | null>(null)

async function loadAll() {
  errorMessage.value = ''
  try {
    const [batchPage, slotList, evidenceList, receiptList] = await Promise.all([
      archiveApi.listBatches({ size: 200 }),
      archiveApi.listSlots(),
      archiveApi.listEvidences(),
      archiveApi.listReceipts(),
    ])
    batches.value = batchPage.items
    slots.value = slotList
    evidences.value = evidenceList
    allReceipts.value = receiptList
    if (queriedReceipts.value === null) queriedReceipts.value = receiptList
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '归档工作区数据读取失败'
  }
}

async function loadSlots() {
  try {
    slots.value = await archiveApi.listSlots()
    if (audit.value) audit.value = await archiveApi.getSlotAudit(audit.value.slot.slot_id)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '时段读取失败'
  }
}

function evidencesForTree(treeCode: string): AcceptanceEvidence[] {
  return evidences.value.filter((ev) => String(ev['古树编号'] ?? '') === treeCode)
}

function evidenceChoice(code: string): number | '' {
  return evidenceChoiceMap.value[code] ?? ''
}

function setEvidenceChoice(code: string, evidenceId: number) {
  evidenceChoiceMap.value[code] = evidenceId
}

function onEvidenceChange(code: string, event: Event) {
  const target = event.target as HTMLSelectElement
  setEvidenceChoice(code, Number(target.value))
}

function chosenEvidence(code: string): AcceptanceEvidence | undefined {
  const id = evidenceChoiceMap.value[code]
  return evidences.value.find((ev) => Number(ev.id) === id)
}

function defaultEvidenceChoice(row: EntryRow): number | '' {
  const tree = String(row['古树编号'] ?? '')
  const code = String(row['档案编号'] ?? '')
  const candidates = evidencesForTree(tree)
  const preferred = candidates.find((ev) => ev['验收编号'] === `YS-${code}` || ev.方案编号 === `CONS-${code}`)
  return preferred ? Number(preferred.id) : candidates.length ? Number(candidates[0].id) : ''
}

function openCreate(rows?: EntryRow[]) {
  const source = rows && rows.length ? rows : props.selectedRows
  createRows.value = [...source]
  evidenceChoiceMap.value = {}
  for (const row of createRows.value) {
    const code = String(row['档案编号'] ?? '')
    const choice = defaultEvidenceChoice(row)
    if (choice !== '') evidenceChoiceMap.value[code] = choice as number
  }
  createArchivist.value = '施档案'
  createSlotId.value = ''
  createRemark.value = ''
  createError.value = ''
  showCreate.value = true
}

async function submitCreate() {
  createError.value = ''
  const items = createRows.value.map((row) => {
    const code = String(row['档案编号'] ?? '')
    const evidenceId = evidenceChoiceMap.value[code]
    return { archive_code: code, evidence_id: evidenceId ?? undefined }
  }).filter((item) => item.archive_code)
  if (!items.length) {
    createError.value = '请至少选择一卷档案'
    return
  }
  const missingEvidence = createRows.value.some((row) => !evidenceChoiceMap.value[String(row['档案编号'] ?? '')])
  if (missingEvidence) {
    createError.value = '每一卷都必须选择本卷经办事项的养护验收证据'
    return
  }
  submitting.value = true
  try {
    const result = await archiveApi.createBatch({
      archivist: createArchivist.value,
      remark: createRemark.value,
      slot_id: createSlotId.value || undefined,
      items,
    })
    if (!result.ok) throw new Error(result.message)
    showCreate.value = false
    emit('changed')
    await loadAll()
    await openDetail(result.batch.id)
  } catch (error) {
    createError.value = error instanceof Error ? error.message : '批单提交失败'
  } finally {
    submitting.value = false
  }
}

async function openDetail(ref: string | number) {
  try {
    detailBatch.value = await archiveApi.getBatch(ref)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '批单详情读取失败'
  }
}

function closeDetail() {
  detailBatch.value = null
  lineReview.value = null
}

async function resend(batch: ArchiveBatch) {
  busyBatch.value = batch.id
  errorMessage.value = ''
  try {
    const result = await archiveApi.resendBatch(batch.id)
    if (!result.ok) throw new Error(result.message)
    batches.value = batches.value.map((b) => (b.id === batch.id ? result.batch : b))
    if (detailBatch.value?.id === batch.id) detailBatch.value = result.batch
    emit('changed')
    await loadAll()
    if (detailBatch.value) detailBatch.value = await archiveApi.getBatch(detailBatch.value.id)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '重新发送失败'
  } finally {
    busyBatch.value = null
  }
}

async function retryLine(batch: ArchiveBatch, line: BatchLine) {
  const key = `${batch.id}:${line.line_id}`
  busyLine.value = key
  errorMessage.value = ''
  try {
    const result = await archiveApi.retryLine(batch.id, line.line_id)
    if (!result.ok) throw new Error(result.message)
    if (detailBatch.value?.id === batch.id) {
      detailBatch.value = await archiveApi.getBatch(batch.id)
    }
    emit('changed')
    await loadAll()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '本卷办理失败'
    if (detailBatch.value) detailBatch.value = await archiveApi.getBatch(batch.id)
  } finally {
    busyLine.value = ''
  }
}

function openLineReview(line: BatchLine) {
  if (!detailBatch.value) return
  lineReview.value = {
    batchRef: detailBatch.value.id,
    lineId: line.line_id,
    line,
    result: '通过',
    reviewer: '林复核',
    remark: '',
  }
}

async function submitLineReview() {
  if (!lineReview.value) return
  reviewSubmitting.value = true
  try {
    const result = await archiveApi.reviewLine(lineReview.value.batchRef, lineReview.value.lineId, {
      result: lineReview.value.result,
      reviewer: lineReview.value.reviewer,
      remark: lineReview.value.remark,
    })
    if (!result.ok) throw new Error(result.message)
    lineReview.value = null
    if (detailBatch.value) detailBatch.value = await archiveApi.getBatch(detailBatch.value.id)
    await loadAll()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '复查提交失败'
  } finally {
    reviewSubmitting.value = false
  }
}

async function openAudit(slotId: string) {
  reconcileMessage.value = ''
  try {
    audit.value = await archiveApi.getSlotAudit(slotId)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '时段核对失败'
  }
}

function openBook(slot: ArchiveSlot) {
  bookSlotTarget.value = slot
  bookForm.value = {
    archive_code: slot.slot_id.includes('WED1400') ? 'A4' : '',
    batch_no: slot.slot_id.includes('WED1400') ? 'BATCH-A4' : '',
    kind: '独立批次',
    applicant: '施档案',
    remark: '',
  }
  bookError.value = ''
}

async function submitBook() {
  if (!bookSlotTarget.value) return
  if (!bookForm.value.archive_code.trim()) {
    bookError.value = '请填写档案编号'
    return
  }
  booking.value = true
  bookError.value = ''
  const slotId = bookSlotTarget.value?.slot_id ?? ''
  try {
    const result = await archiveApi.bookSlot(slotId, { ...bookForm.value })
    if (!result.ok) throw new Error(result.message)
    bookSlotTarget.value = null
    await loadSlots()
    if (slotId) await openAudit(slotId)
  } catch (error) {
    bookError.value = error instanceof Error ? error.message : '时段申请失败'
  } finally {
    booking.value = false
  }
}

async function reconcile(slotId: string, decision: 'return_original' | 'assign_application') {
  reconciling.value = true
  reconcileMessage.value = ''
  try {
    const result = await archiveApi.reconcileSlot(slotId, {
      decision,
      operator: '档案室管理员',
      remark: decision === 'return_original' ? '核对原接收凭据与复查结论后交回' : '原预约待核期间分配给另一待收批',
    })
    if (!result.ok) {
      reconcileOk.value = false
      reconcileMessage.value = result.message
    } else {
      reconcileOk.value = true
      reconcileMessage.value = result.verdict?.message || result.message
      await loadSlots()
      audit.value = await archiveApi.getSlotAudit(slotId)
    }
  } catch (error) {
    reconcileOk.value = false
    reconcileMessage.value = error instanceof Error ? error.message : '裁决失败'
  } finally {
    reconciling.value = false
  }
}

async function queryCredential() {
  const q = credentialQuery.value.trim()
  if (!q) {
    credentialResult.value = null
    return
  }
  try {
    credentialResult.value = /^(JSDJ|BK)/.test(q) || q.length > 6
      ? await archiveApi.verifyCredential({ credential_no: q })
      : await archiveApi.verifyCredential({ archive_code: q })
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '凭据核对失败'
  }
}

async function queryReceipts() {
  const code = receiptCode.value.trim()
  try {
    queriedReceipts.value = code ? await archiveApi.listReceipts(code) : allReceipts.value
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '回执查询失败'
  }
}

function showAllReceipts() {
  receiptCode.value = ''
  queriedReceipts.value = allReceipts.value
}

function batchStatusClass(status: string): string {
  if (status === '全部成功') return 'badge-green'
  if (status === '部分失败') return 'badge-amber'
  if (status === '全部失败') return 'badge-red'
  return 'badge-gray'
}

function lineStatusClass(status: string): string {
  if (status === '已归档') return 'badge-green'
  if (status === '办理失败') return 'badge-red'
  return 'badge-gray'
}

function bookingStatusClass(status: string): string {
  if (status === '已预约' || status === '已分配') return 'badge-green'
  if (status === '待核') return 'badge-amber'
  if (status === '申请中') return 'badge-blue'
  if (status === '未获分配' || status === '已收回') return 'badge-red'
  return 'badge-gray'
}

function reviewBadgeClass(ev: AcceptanceEvidence | undefined): string {
  const state = ev?.['复查状态'] || '未复查'
  if (state === '复查退回') return 'evidence-returned'
  if (state === '复查通过') return 'evidence-passed'
  return 'evidence-plain'
}

function refStateText(state: string): string {
  const map: Record<string, string> = {
    引用中: '当前可办理引用',
    已交割: '已形成交割（历史引用）',
    引用冲突: '引用冲突，未建立有效引用',
    引用无效: '结构性无效引用',
  }
  return map[state] ?? state
}

defineExpose({ openCreate })

onMounted(loadAll)
</script>

<style scoped>
.batch-panel { margin-top: 22px; display: flex; flex-direction: column; gap: 18px; }
.panel-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 16px; flex-wrap: wrap; background: #fff; border: 1px solid var(--border); border-radius: 10px; padding: 16px 18px; }
.panel-head h3 { margin: 0 0 6px; font-size: 18px; }
.panel-hint { margin: 0; color: var(--muted); font-size: 13px; line-height: 1.7; max-width: 860px; }
.count-badge { display: inline-block; margin-left: 8px; background: #e6ede7; color: #163e32; border-radius: 999px; padding: 1px 10px; font-size: 12px; }
.scenario-guide { background: #fbf7ec; border: 1px solid #e7d9b8; border-radius: 10px; padding: 10px 14px; font-size: 13px; line-height: 1.8; }
.scenario-guide summary { cursor: pointer; font-weight: 700; color: #7a5310; }
.scenario-guide ol { margin: 10px 0 4px; padding-left: 22px; }
.scenario-guide code, .mono { font-family: "IBM Plex Mono", ui-monospace, monospace; font-size: 12px; }
.section-block { background: #fff; border: 1px solid var(--border); border-radius: 10px; padding: 16px 18px; }
.section-title { display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px; }
.section-title h4 { margin: 0; font-size: 16px; }
.btn.small { min-height: 32px; padding: 3px 10px; font-size: 12px; }
.badge { display: inline-block; padding: 2px 9px; border-radius: 999px; font-size: 12px; white-space: nowrap; }
.badge-green { background: #e3f2e4; color: #1d6b2e; }
.badge-amber { background: #fdf0d9; color: #9a6200; }
.badge-red { background: #fde7e4; color: #b42318; }
.badge-blue { background: #e3edfd; color: #1f4fb0; }
.badge-gray { background: #eef1f4; color: #56616d; }
.ok-text { color: #1d6b2e; font-weight: 700; }
.fail-text { color: #b42318; }
.muted { color: var(--muted); }
.small-text { font-size: 12px; }
.nowrap { white-space: nowrap; }
.strong { font-weight: 700; }
.slot-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: 12px; }
.slot-card { border: 1px solid var(--border); border-radius: 10px; padding: 12px 14px; background: #fafcfb; display: flex; flex-direction: column; gap: 8px; }
.slot-card header { display: flex; justify-content: space-between; align-items: center; }
.slot-meta { margin: 0; font-size: 12px; color: var(--muted); line-height: 1.6; }
.booking-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 6px; }
.booking-list li { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; font-size: 12px; border-bottom: 1px dashed var(--border); padding-bottom: 6px; }
.booking-list .cred { color: #163e32; font-weight: 700; }
.slot-actions { display: flex; gap: 8px; margin-top: auto; }
.credential-query { margin-top: 14px; display: flex; flex-wrap: wrap; gap: 10px; align-items: flex-end; }
.credential-query label { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted); }
.credential-query input { min-width: 280px; border: 1px solid #9eafa4; border-radius: 6px; padding: 8px; font: inherit; }
.credential-result { flex-basis: 100%; border-top: 1px dashed var(--border); padding-top: 10px; font-size: 13px; }
.credential-result ul { margin: 6px 0 0; padding-left: 18px; }
.receipt-query-form { display: flex; gap: 10px; align-items: flex-end; margin-bottom: 12px; flex-wrap: wrap; }
.receipt-query-form input { border: 1px solid #9eafa4; border-radius: 6px; padding: 8px; font: inherit; width: 220px; }
.modal.wide { width: min(1080px, 100%); }
.modal-head { display: flex; justify-content: space-between; align-items: center; gap: 12px; }
.modal-head h3 { margin: 0; display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.modal-tip { color: var(--muted); font-size: 13px; line-height: 1.7; }
.create-lines { display: flex; flex-direction: column; gap: 12px; max-height: 46vh; overflow-y: auto; padding-right: 4px; }
.create-line { border: 1px solid var(--border); border-radius: 8px; padding: 10px 12px; background: #fafcfb; }
.create-line-head { display: flex; gap: 10px; align-items: baseline; flex-wrap: wrap; margin-bottom: 8px; }
.evidence-pick { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted); }
.evidence-pick select { border: 1px solid #9eafa4; border-radius: 6px; padding: 7px; font: inherit; }
.evidence-state { font-size: 12px; }
.evidence-passed { color: #1d6b2e; }
.evidence-returned { color: #b42318; font-weight: 700; }
.evidence-plain { color: var(--muted); }
.create-meta { display: flex; gap: 14px; flex-wrap: wrap; margin-top: 12px; }
.create-meta label, .full-label { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted); flex: 1; min-width: 200px; }
.full-label { margin-top: 10px; }
.create-meta input, .create-meta select, .full-label input, .full-label textarea, .review-box input, .review-box select, .review-box textarea {
  border: 1px solid #9eafa4; border-radius: 6px; padding: 8px; font: inherit; color: #192e27;
}
.line-message { margin-top: 4px; font-size: 12px; color: #8a4b00; line-height: 1.5; }
.review-box { margin-top: 14px; border: 1px solid #e7d9b8; background: #fbf7ec; border-radius: 8px; padding: 12px 14px; display: flex; flex-direction: column; gap: 8px; }
.review-box h5 { margin: 0; }
.review-box label { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted); }
.audit-conclusion { background: #eef4ef; border-left: 4px solid #175849; padding: 10px 12px; border-radius: 6px; font-size: 13px; line-height: 1.7; }
.audit-dl { display: grid; grid-template-columns: 130px 1fr; gap: 10px 14px; font-size: 13px; margin: 12px 0; }
.audit-dl dt { color: var(--muted); }
.audit-dl dd { margin: 0; }
.compact-list { margin: 0; padding-left: 16px; display: flex; flex-direction: column; gap: 4px; }
@media (max-width: 720px) {
  .audit-dl { grid-template-columns: 1fr; }
  .credential-query input { min-width: 0; width: 100%; }
}
</style>
