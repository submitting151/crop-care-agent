export interface CaseFields {
  crop_id: string
  region_id: string | null
  plot_id: string | null
}

export interface CaseRef extends CaseFields {
  case_id: string
  sample_id: string | null
}

export interface Attachment {
  attachment_id: string
  filename: string
  size_bytes: number
  width: number
  height: number
}

interface AttachmentRef {
  attachment_id: string
  original_attachment_id: string | null
}

export type PhotoRelation = 'same_leaf' | 'different_leaf' | 'unsure'

export interface DiagnosisResult {
  care_review?: {status: string; selected: string | null; source: {name:string; url:string} | null} | null
  evidence_version: number
  status: 'candidate' | 'no_visible_symptoms' | 'pending'
  candidates: { disease_id: string | null; name: string }[]
  observations: { location: string; description: string; assessment_inputs: AttachmentRef[] }[]
  evidence_gaps: string[]
  next_action: { kind: 'collect' | 'observe' | 'recheck' | 'expert'; reason: string; instruction: string }
  followup_question: string | null
  references: { name: string; url: string }[]
  stop_reason?: 'unrelated_evidence' | 'unsuitable_photo' | 'time_limit' | 'call_limit' | null
}

export interface TurnInput {
  submission_id: string
  base_evidence_version: number
  attachment_ids: string[]
  user_message: string
  photo_relation?: PhotoRelation
}

export interface ProgressEvent {
  run_id: string
  sequence: number
  stage: string
  elapsed_ms: number
  message: string
}

interface ModelAttemptTiming {
  image_format: 'png' | 'jpeg'
  image_count: number
  encoding_ms: number
  image_bytes: number
  request_bytes: number | null
  roundtrip_ms: number | null
}

export interface DiagnosisRun {
  run_id: string
  evidence_version: number
  created_at: string
  status: 'queued' | 'running' | 'completed' | 'failed'
  input: TurnInput
  events: ProgressEvent[]
  result: DiagnosisResult | null
  error: { code: string; message: string } | null
  timing?: { queue_ms: number | null; execution_ms: number; attempts: ModelAttemptTiming[] } | null
}

interface CaseDetail {
  case: CaseRef
  attachments: Attachment[]
  evidence_version: number
  runs: DiagnosisRun[]
}

export class ApiError extends Error {
  constructor(public readonly status: number, message: string) {
    super(message)
  }
}

function errorMessage(detail: unknown, fallback: string): string {
  if (typeof detail === 'string') return detail
  if (detail && typeof detail === 'object' && 'message' in detail && typeof detail.message === 'string') {
    return detail.message
  }
  if (Array.isArray(detail)) {
    const messages = detail.flatMap((entry) => typeof entry?.msg === 'string' ? [entry.msg] : [])
    if (messages.length) return messages.join('；')
  }
  return fallback
}

async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  let response: Response
  try {
    response = await fetch('/api' + path, { ...options, cache: 'no-store' })
  } catch (error) {
    if (options.signal?.aborted) throw error
    throw new Error('无法连接后端，请确认 FastAPI 已启动。')
  }

  if (!response.headers.get('content-type')?.includes('application/json')) {
    throw new ApiError(response.status, '无法读取后端响应，请确认 FastAPI 已启动。')
  }
  const data = await response.json()
  if (!response.ok) {
    throw new ApiError(response.status, errorMessage(data.detail, `请求失败（HTTP ${response.status}）`))
  }
  return data as T
}

function postJson(data: object): RequestInit {
  return {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(data),
  }
}

function casePath(caseId: string): string {
  return '/cases/' + encodeURIComponent(caseId)
}

export function createCase(sampleId: string, fields: CaseFields) {
  return request<CaseRef>('/cases', postJson({ ...fields, sample_id: sampleId.trim() || null }))
}

export function getCase(caseId: string, signal?: AbortSignal) {
  return request<CaseDetail>(casePath(caseId), { signal })
}

export function uploadPhoto(caseId: string, file: File) {
  const form = new FormData()
  form.append('file', file)
  return request<Attachment>(casePath(caseId) + '/attachments', { method: 'POST', body: form })
}

export function attachmentUrl(caseId: string, attachmentId: string) {
  return '/api' + casePath(caseId) + '/attachments/' + encodeURIComponent(attachmentId)
}

export function submitTurn(caseId: string, input: TurnInput) {
  return request<DiagnosisRun>(casePath(caseId) + '/runs', postJson(input))
}

export function getRun(caseId: string, runId: string, signal: AbortSignal) {
  return request<DiagnosisRun>(casePath(caseId) + '/runs/' + encodeURIComponent(runId), { signal })
}

export function runEventsUrl(caseId: string, runId: string) {
  return '/api' + casePath(caseId) + '/runs/' + encodeURIComponent(runId) + '/events'
}

export function retryRun(caseId: string, runId: string) {
  return request<DiagnosisRun>(casePath(caseId) + '/runs/' + encodeURIComponent(runId) + '/retry', { method: 'POST' })
}
