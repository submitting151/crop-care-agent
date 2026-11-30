import { useEffect, useRef, useState } from 'react'
import {
  ApiError, createCase, getCase, getRun, retryRun, runEventsUrl, submitTurn, uploadPhoto,
  type Attachment, type CaseFields, type CaseRef, type DiagnosisRun, type PhotoRelation, type ProgressEvent, type TurnInput,
} from './api'

type Phase = 'ready' | 'restoring' | 'creating' | 'uploading' | 'submitting' | 'tracking'
type TurnKind = 'initial' | 'supplement'
const POLL_RETRY_DELAYS = [500, 1200, 2500]

function draftKey(caseId: string) {
  return `crop-care:pending-submission:${caseId}`
}

function readDraft(caseId: string): TurnInput | null {
  try {
    const saved = window.sessionStorage.getItem(draftKey(caseId))
    if (!saved) return null
    const draft = JSON.parse(saved) as TurnInput | null
    return draft && typeof draft.submission_id === 'string' && typeof draft.user_message === 'string' &&
      Number.isInteger(draft.base_evidence_version) && Array.isArray(draft.attachment_ids)
      ? draft : null
  } catch {
    return null
  }
}

function writeDraft(caseId: string, draft: TurnInput | null) {
  try {
    const key = draftKey(caseId)
    if (draft) window.sessionStorage.setItem(key, JSON.stringify(draft))
    else window.sessionStorage.removeItem(key)
  } catch {
    // The in-memory draft and server-side version check still protect the open page.
  }
}

function writeCaseUrl(caseId: string | null) {
  const url = new URL(window.location.href)
  if (caseId) url.searchParams.set('case', caseId)
  else url.searchParams.delete('case')
  window.history.replaceState(null, '', url)
}

function describeError(error: unknown): string {
  return error instanceof Error ? error.message : '请求未完成，请重试。'
}

function isActive(run: DiagnosisRun) {
  return run.status === 'queued' || run.status === 'running'
}

function saveRun(runs: DiagnosisRun[], run: DiagnosisRun) {
  return runs.some((item) => item.run_id === run.run_id)
    ? runs.map((item) => item.run_id === run.run_id ? run : item)
    : [...runs, run]
}

export function useInspection() {
  const [caseId, setCaseId] = useState(() => new URLSearchParams(window.location.search).get('case'))
  const [caseInfo, setCaseInfo] = useState<CaseRef | null>(null)
  const [attachments, setAttachments] = useState<Attachment[]>([])
  const [initialAttachmentId, setInitialAttachmentId] = useState<string | null>(null)
  const [runs, setRuns] = useState<DiagnosisRun[]>([])
  const [file, setFile] = useState<File | null>(null)
  const [sampleId, setSampleId] = useState('')
  const [note, setNote] = useState('')
  const [supplementNote, setSupplementNote] = useState('')
  const [supplementFile, setSupplementFile] = useState<File | null>(null)
  const [photoRelation, setPhotoRelation] = useState<PhotoRelation | null>(null)
  const [phase, setPhase] = useState<Phase>(() => caseId ? 'restoring' : 'ready')
  const [error, setError] = useState('')
  const [draft, setDraft] = useState<TurnInput | null>(() => caseId ? readDraft(caseId) : null)
  const writing = useRef(false)

  const run = runs.at(-1) ?? null
  const attachment = attachments.find((item) => item.attachment_id === initialAttachmentId) ?? null

  useEffect(() => {
    if (phase !== 'restoring' || !caseId) return
    const controller = new AbortController()
    getCase(caseId, controller.signal).then((detail) => {
      if (controller.signal.aborted) return
      const initial = detail.runs[0]
      const latest = detail.runs.at(-1)
      setCaseInfo(detail.case)
      setAttachments(detail.attachments)
      setInitialAttachmentId(initial ? initial.input.attachment_ids[0] ?? null
        : draft?.attachment_ids[0] ?? detail.attachments.at(-1)?.attachment_id ?? null)
      if (initial || detail.attachments.length) setFile(null)
      setRuns(detail.runs)
      setSampleId(detail.case.sample_id ?? '')
      if (initial) setNote(initial.input.user_message)
      else if (draft) setNote(draft.user_message)
      if (draft) {
        const accepted = detail.runs.some((item) => item.input.submission_id === draft.submission_id)
        if (accepted) {
          setSupplementNote('')
          selectSupplementFile(null)
        } else {
          if (initial) setSupplementNote(draft.user_message)
          if (detail.evidence_version > draft.base_evidence_version) {
            setError('病例已有新一轮记录，上次提交尚未受理。请核对最新结果，再确认要补充的文字和照片。')
          }
        }
        if (accepted || detail.evidence_version > draft.base_evidence_version) {
          writeDraft(caseId, null)
          setDraft(null)
        }
      }
      setPhase(latest && isActive(latest) ? 'tracking' : 'ready')
    }).catch((failure: unknown) => {
      if (controller.signal.aborted) return
      setError(describeError(failure))
      setPhase('ready')
    })
    return () => controller.abort()
  }, [caseId, phase, draft])

  const runId = run?.run_id
  useEffect(() => {
    if (phase !== 'tracking' || !caseId || !runId) return
    const controller = new AbortController()
    const currentCase = caseId
    const currentRun = runId
    let timer: number | undefined
    let source: EventSource | undefined
    let polling = false
    let failures = 0

    async function poll() {
      try {
        const latest = await getRun(currentCase, currentRun, controller.signal)
        if (controller.signal.aborted) return
        failures = 0
        setRuns((previous) => saveRun(previous, latest))
        if (isActive(latest)) timer = window.setTimeout(poll, 1100)
        else setPhase('ready')
      } catch (failure) {
        if (controller.signal.aborted) return
        const transient = !(failure instanceof ApiError) || failure.status >= 500 || failure.status === 429
        if (transient && failures < POLL_RETRY_DELAYS.length) {
          timer = window.setTimeout(poll, POLL_RETRY_DELAYS[failures++])
          return
        }
        setError(describeError(failure))
        setPhase('ready')
      }
    }

    function readStatus() {
      if (polling || controller.signal.aborted) return
      polling = true
      source?.close()
      void poll()
    }

    if (typeof EventSource === 'undefined') {
      readStatus()
    } else {
      source = new EventSource(runEventsUrl(currentCase, currentRun))
      source.onmessage = (message) => {
        if (controller.signal.aborted) return
        try {
          const event: ProgressEvent = JSON.parse(message.data)
          if (event.run_id !== currentRun) return
          setRuns((previous) => previous.map((item) =>
            item.run_id === currentRun && event.sequence > (item.events.at(-1)?.sequence ?? 0)
              ? { ...item, status: item.status === 'queued' ? 'running' : item.status, events: [...item.events, event] }
              : item,
          ))
        } catch {
          readStatus()
        }
      }
      source.addEventListener('finished', readStatus)
      source.onerror = readStatus
    }

    return () => {
      controller.abort()
      source?.close()
      window.clearTimeout(timer)
    }
  }, [caseId, phase, runId])

  function selectFile(next: File) {
    if (phase !== 'ready' || writing.current || run || draft) return
    setFile(next)
    setInitialAttachmentId(null)
    setError('')
  }

  function selectSupplementFile(next: File | null) {
    setSupplementFile(next)
    setPhotoRelation(null)
  }

  async function submitRound(kind: TurnKind, fields?: CaseFields) {
    if (phase !== 'ready' || writing.current || (caseId && !caseInfo)) return
    const followup = kind === 'supplement'
    const nextFile = followup ? supplementFile : file
    const text = (followup ? supplementNote : note).trim()
    if (followup) {
      if (run?.status !== 'completed' || !caseInfo || (!draft && !nextFile && !text)) return
      if (!draft && nextFile && photoRelation !== 'same_leaf') return
    } else if (run || (!draft && !nextFile && !attachment)) {
      return
    }

    writing.current = true
    setError('')
    let currentCase = caseInfo
    try {
      if (!currentCase) {
        setPhase('creating')
        if (!fields?.crop_id.trim()) throw new Error('请填写本次巡查的作物名称。')
        currentCase = await createCase(sampleId, fields)
        setCaseInfo(currentCase)
        setCaseId(currentCase.case_id)
        writeCaseUrl(currentCase.case_id)
      }

      let input = draft
      if (!input) {
        let photo = followup ? null : attachment
        if (!photo && nextFile) {
          setPhase('uploading')
          photo = await uploadPhoto(currentCase.case_id, nextFile)
          const uploaded = photo
          setAttachments((previous) => previous.some((item) => item.attachment_id === uploaded.attachment_id)
            ? previous : [...previous, uploaded])
          if (!followup) setInitialAttachmentId(photo.attachment_id)
        }

        input = {
          submission_id: crypto.randomUUID(),
          base_evidence_version: run?.evidence_version ?? 0,
          attachment_ids: photo ? [photo.attachment_id] : [],
          user_message: text,
          ...(followup && photo && { photo_relation: 'same_leaf' as const }),
        }
        writeDraft(currentCase.case_id, input)
        setDraft(input)
      }

      setPhase('submitting')
      const accepted = await submitTurn(currentCase.case_id, input)
      setRuns((previous) => saveRun(previous, accepted))
      writeDraft(currentCase.case_id, null)
      setDraft(null)
      if (followup) {
        setSupplementNote('')
        selectSupplementFile(null)
      }
      setPhase(isActive(accepted) ? 'tracking' : 'ready')
    } catch (failure) {
      if (failure instanceof ApiError && [400, 404, 413, 422].includes(failure.status)) {
        if (currentCase) writeDraft(currentCase.case_id, null)
        setDraft(null)
      }
      setError(describeError(failure))
      setPhase('ready')
    } finally {
      writing.current = false
    }
  }

  async function retry() {
    if (phase !== 'ready' || writing.current || !caseId || run?.status !== 'failed') return
    writing.current = true
    setPhase('submitting')
    setError('')
    try {
      const accepted = await retryRun(caseId, run.run_id)
      setRuns((previous) => saveRun(previous, accepted))
      setPhase(isActive(accepted) ? 'tracking' : 'ready')
    } catch (failure) {
      setError(describeError(failure))
      setPhase('ready')
    } finally {
      writing.current = false
    }
  }

  function refreshCase() {
    if (phase !== 'ready' || writing.current || !caseId) return
    setError('')
    setPhase('restoring')
  }

  function reset() {
    if (phase !== 'ready' || writing.current) return
    writeCaseUrl(null)
    setCaseId(null)
    setCaseInfo(null)
    setAttachments([])
    setInitialAttachmentId(null)
    setRuns([])
    setFile(null)
    setError('')
    setNote('')
    setSampleId('')
    setSupplementNote('')
    selectSupplementFile(null)
    setDraft(null)
  }

  return {
    caseId, caseInfo, attachment, attachments, run, pastRuns: runs.slice(0, -1),
    file, sampleId, note, supplementNote, supplementFile, photoRelation, phase, error, draft,
    selectFile, setSampleId, setNote, setSupplementNote, selectSupplementFile, setPhotoRelation,
    submitRound, retry, refreshCase, reset,
  }
}
