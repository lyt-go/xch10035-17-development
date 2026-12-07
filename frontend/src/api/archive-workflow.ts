/** 档案归档交割批单工作区接口：批单、验收复查、回执、接收时段与凭据。 */
import { request } from './client'
import type { EntryRow } from '@/data/types'

export type BatchLine = {
  line_id: number
  uid?: string
  archive_id?: number | null
  archive_code: string
  tree_code?: string
  archive_type?: string
  evidence_id?: number | null
  evidence_code: string
  plan_no?: string
  status: '待办理' | '已归档' | '办理失败' | string
  reference_state: '引用中' | '已交割' | '引用冲突' | '引用无效' | string
  message: string
  archive_no: string
  receipt_no: string
  archived_at: string
  evidence_snapshot?: EvidenceSnapshot | null
  reused_receipt?: boolean
  evidence_returned?: boolean
  slot_booking?: SlotBookingBrief | null
  events?: WorkflowEvent[]
}

export type WorkflowEvent = { at: string; action: string; detail: string }

export type SlotBookingBrief = {
  slot_id: string
  slot_label: string
  booking_id: string
  credential_no: string | null
  status: string
}

export type ArchiveBatch = {
  id: number
  batch_no: string
  title: string
  archivist: string
  remark?: string
  slot_id?: string
  created_at: string
  updated_at: string
  status: '待办理' | '全部成功' | '部分失败' | '全部失败' | string
  total: number
  succeeded: number
  failed: number
  items: BatchLine[]
  events?: WorkflowEvent[]
}

export type EvidenceSnapshot = {
  snapshot_at?: string
  evidence_id: number
  evidence_code: string
  plan_no: string
  tree_code: string
  conserve_type: string
  acceptance_status: string
  acceptance_result: string
  acceptance_date: string
  acceptance_person: string
  review_state: string
  review_person?: string
  review_time?: string
  review_opinion?: string
  review_history?: WorkflowEvent[]
}

export type AcceptanceEvidence = EntryRow & {
  验收编号?: string
  复查状态?: string
  复查人?: string
  复查时间?: string
  复查意见?: string
  review_history?: WorkflowEvent[]
  active_reference_count?: number
  current_reference?: {
    batch_id: number
    batch_no: string
    line_id: number
    archive_code: string
    status: string
  } | null
}

export type ArchiveReceipt = {
  id: number
  receipt_no: string
  batch_id: number
  batch_no: string
  line_id: number
  archive_id: number
  archive_code: string
  tree_code: string
  archive_no: string
  archivist: string
  archived_at: string
  evidence_snapshot: EvidenceSnapshot
  slot?: { slot_id: string; slot_label: string; credential_no: string | null } | null
}

export type SlotBooking = {
  booking_id: string
  credential_no: string | null
  archive_code: string
  tree_code?: string
  batch_id?: number | string | null
  batch_no?: string
  kind?: string
  applicant?: string
  status: '已预约' | '待核' | '申请中' | '已分配' | '未获分配' | '已收回' | string
  reason?: string
  created_at?: string
  updated_at?: string
  events?: WorkflowEvent[]
}

export type ArchiveSlot = {
  id: number
  slot_id: string
  date: string
  weekday: string
  time: string
  label: string
  week_label?: string
  capacity: number
  state?: string
  note?: string
  bookings: SlotBooking[]
  booking_count: number
  credential_holder: SlotBooking | null
}

export type SlotAudit = {
  slot: ArchiveSlot
  current_credential_holder: SlotBooking | null
  original_appointment: SlotBooking | null
  original_can_return_to_a2: boolean
  original_blocked_reason: string | null
  competing_applications: SlotBooking[]
  all_bookings: SlotBooking[]
  check_conclusion: string
}

export type CredentialVerify = {
  query: { credential_no?: string; archive_code?: string }
  current_holder: (SlotBooking & { slot_id: string; slot_label: string; slot_date: string; slot_time: string; valid: boolean }) | null
  matches: (SlotBooking & { slot_id: string; slot_label: string; slot_date: string; slot_time: string; valid: boolean })[]
}

export type ActionOutcome<T = unknown> = { ok: boolean; message: string } & Partial<T>

async function getJson<T>(path: string): Promise<T> {
  const response = await request(path)
  if (!response.ok) throw new Error(`接口返回 ${response.status}`)
  return (await response.json()) as T
}

async function postJson<T>(path: string, body: Record<string, unknown> = {}): Promise<T> {
  const response = await request(path, { method: 'POST', body: JSON.stringify(body) })
  const data = (await response.json()) as T
  return data
}

export const archiveApi = {
  workspace: () =>
    getJson<{
      scenario_archives: EntryRow[]
      evidences: AcceptanceEvidence[]
      batches: ArchiveBatch[]
      receipts: ArchiveReceipt[]
      slots: ArchiveSlot[]
    }>('/api/archive-workspace'),

  listBatches: (params: Record<string, string | number> = {}) => {
    const query = new URLSearchParams()
    Object.entries(params).forEach(([k, v]) => query.set(k, String(v)))
    const qs = query.toString()
    return getJson<{ items: ArchiveBatch[]; total: number; page: number; size: number }>(
      `/api/archive-batches${qs ? `?${qs}` : ''}`,
    )
  },
  getBatch: (ref: string | number) => getJson<ArchiveBatch>(`/api/archive-batches/${encodeURIComponent(String(ref))}`),
  createBatch: (body: {
    batch_no?: string
    archivist?: string
    remark?: string
    slot_id?: string
    items: { archive_id?: number; archive_code?: string; evidence_id?: number; evidence_code?: string }[]
  }) => postJson<{ ok: boolean; message: string; idempotent?: boolean; batch: ArchiveBatch }>('/api/archive-batches', body),
  resendBatch: (ref: string | number) =>
    postJson<{ ok: boolean; message: string; batch: ArchiveBatch }>(
      `/api/archive-batches/${encodeURIComponent(String(ref))}/resend`),
  retryLine: (batchRef: string | number, lineId: number) =>
    postJson<{ ok: boolean; message: string; batch: ArchiveBatch; line: BatchLine }>(
      `/api/archive-batches/${encodeURIComponent(String(batchRef))}/lines/${lineId}/retry`),
  reviewLine: (batchRef: string | number, lineId: number, body: { result: '通过' | '退回'; reviewer?: string; remark?: string }) =>
    postJson<{ ok: boolean; message: string; batch: ArchiveBatch; line: BatchLine; evidence: AcceptanceEvidence }>(
      `/api/archive-batches/${encodeURIComponent(String(batchRef))}/lines/${lineId}/review`, body),

  listEvidences: () => getJson<AcceptanceEvidence[]>('/api/acceptance-evidences'),
  reviewEvidence: (ref: string | number, body: { result: '通过' | '退回'; reviewer?: string; remark?: string }) =>
    postJson<{ ok: boolean; message: string; evidence?: AcceptanceEvidence }>(
      `/api/acceptance-evidences/${encodeURIComponent(String(ref))}/review`, body),

  listReceipts: (archiveCode?: string) =>
    getJson<ArchiveReceipt[]>(`/api/archive-receipts${archiveCode ? `?archive_code=${encodeURIComponent(archiveCode)}` : ''}`),
  getReceipt: (ref: string) => getJson<ArchiveReceipt>(`/api/archive-receipts/${encodeURIComponent(ref)}`),

  listSlots: () => getJson<ArchiveSlot[]>('/api/archive-slots'),
  getSlotAudit: (ref: string) => getJson<SlotAudit>(`/api/archive-slots/${encodeURIComponent(ref)}/audit`),
  bookSlot: (ref: string, body: { archive_code: string; batch_no?: string; kind?: string; applicant?: string; remark?: string }) =>
    postJson<{ ok: boolean; message: string; conflict?: boolean; idempotent?: boolean; slot: ArchiveSlot; booking: SlotBooking }>(
      `/api/archive-slots/${encodeURIComponent(ref)}/book`, body),
  reconcileSlot: (ref: string, body: { decision: 'return_original' | 'assign_application'; application_id?: string; operator?: string; remark?: string }) =>
    postJson<{ ok: boolean; message: string; verdict?: { decision: string; credential_holder: string; credential_no: string | null; a2_need_rebook: boolean; message: string }; slot: ArchiveSlot; audit: SlotAudit }>(
      `/api/archive-slots/${encodeURIComponent(ref)}/reconcile`, body),
  verifyCredential: (params: { credential_no?: string; archive_code?: string }) => {
    const query = new URLSearchParams()
    if (params.credential_no) query.set('credential_no', params.credential_no)
    if (params.archive_code) query.set('archive_code', params.archive_code)
    const qs = query.toString()
    return getJson<CredentialVerify>(`/api/archive-credentials${qs ? `?${qs}` : ''}`)
  },
}
