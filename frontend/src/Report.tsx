import { CarePlan } from './CarePlan'
import { Fragment, type ReactNode } from 'react'
import { attachmentUrl, type Attachment, type DiagnosisResult, type DiagnosisRun } from './api'

export const resultText = {
  candidate: '候选病种待复核',
  no_visible_symptoms: '本次证据未见明显异常',
  pending: '病种待核实',
}

const actionText = { observe: '继续观察', recheck: '复查建议', expert: '人工复核', collect: '需要补证' }

interface CaseSources {
  caseId: string
  attachments: Attachment[]
}

function EvidenceSection({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="evidence-section">
      <h3>{title}</h3>
      {children}
    </section>
  )
}

function PhotoLinks({ ids, caseId, attachments }: CaseSources & { ids: string[] }) {
  if (!ids.length) return null
  return (
    <ul className="source-photos">
      {ids.map((id) => (
        <li key={id}>
          <a href={attachmentUrl(caseId, id)} target="_blank" rel="noreferrer">
            {attachments.find((photo) => photo.attachment_id === id)?.filename ?? '查看原图'}
          </a>
        </li>
      ))}
    </ul>
  )
}

export function SubmittedEvidence({ run, ...sources }: CaseSources & { run: DiagnosisRun }) {
  if (!run.input.user_message && !run.input.attachment_ids.length) return null
  return (
    <EvidenceSection title={run.result?.stop_reason === 'unrelated_evidence' || run.result?.stop_reason === 'unsuitable_photo'
      ? '未纳入诊断的证据' : run.evidence_version === 1 ? '本轮采录' : '本轮补证'}>
      {run.input.user_message && <p className="submitted-note">{run.input.user_message}</p>}
      <PhotoLinks ids={run.input.attachment_ids} {...sources} />
    </EvidenceSection>
  )
}

export function ResultSummary({ result, ...sources }: CaseSources & { result: DiagnosisResult }) {
  return (
    <div className="result-content">
      {(result.stop_reason === 'time_limit' || result.stop_reason === 'call_limit') && (
        <p className="status-detail">
          {result.stop_reason === 'time_limit' ? '已达到本轮 45 秒分析上限。' : '本轮已用完 3 次模型分析机会。'}
        </p>
      )}
      {result.candidates.length > 0 && (
        <EvidenceSection title="候选病种">
          <ul className="candidates">
            {result.candidates.map((candidate) => (
              <li key={candidate.disease_id ?? candidate.name}>{candidate.name}</li>
            ))}
          </ul>
        </EvidenceSection>
      )}
      {result.observations.length > 0 && (
        <EvidenceSection title="可见证据">
          {result.observations.map((item, index) => (
            <div className="observation" key={index}>
              <p>{item.location && <strong>{item.location} · </strong>}{item.description}</p>
              <PhotoLinks
                ids={[...new Set(item.assessment_inputs.map((photo) => photo.original_attachment_id ?? photo.attachment_id))]}
                {...sources}
              />
            </div>
          ))}
        </EvidenceSection>
      )}
      {result.evidence_gaps.length > 0 && (
        <EvidenceSection title="证据缺口">
          {result.evidence_gaps.map((gap, index) => <p key={index}>{gap}</p>)}
        </EvidenceSection>
      )}
      <section className="next-action">
        <h3>{result.followup_question ? '请核对一项信息' : actionText[result.next_action.kind]}</h3>
        <p>{result.followup_question ?? result.next_action.instruction}</p>
        {!result.followup_question && <p className="action-reason">{result.next_action.reason}</p>}
      </section>
      {result.references.length > 0 && (
        <EvidenceSection title="鉴别资料">
          <ul className="references">
            {result.references.map((reference) => (
              <li key={reference.url}>
                <a href={reference.url} target="_blank" rel="noreferrer">{reference.name}</a>
              </li>
            ))}
          </ul>
        </EvidenceSection>
      )}
    </div>
  )
}

function duration(ms: number | null) {
  if (ms === null) return '无记录'
  return ms < 1000 ? `${ms} 毫秒` : `${(ms / 1000).toFixed(2)} 秒`
}

export function RunRecord({ run, caseId }: { run: DiagnosisRun; caseId: string }) {
  return (
    <details className="run-record">
      <summary>运行记录 · 证据版本 {run.evidence_version}</summary>
      <dl>
        <dt>病例 ID</dt><dd>{caseId}</dd>
        <dt>运行 ID</dt><dd>{run.run_id}</dd>
        {run.input.attachment_ids.map((id) => (
          <Fragment key={id}><dt>本轮附件 ID</dt><dd>{id}</dd></Fragment>
        ))}
      </dl>
      {run.timing && (
        <section className="run-timing" aria-label="耗时拆解">
          <h3>耗时拆解</h3>
          <dl>
            <dt>排队</dt><dd>{duration(run.timing.queue_ms)}</dd>
            <dt>后台总执行</dt><dd>{duration(run.timing.execution_ms)}</dd>
          </dl>
          {run.timing.attempts.length > 0 && (
            <ol>
              {run.timing.attempts.map((attempt, index) => (
                <li key={index}>
                  {attempt.image_count} 张 {attempt.image_format.toUpperCase()} · 编码 {duration(attempt.encoding_ms)}
                  {' · '}模型往返 {duration(attempt.roundtrip_ms)}
                  {attempt.request_bytes !== null && ` · 请求体 ${(attempt.request_bytes / 1024).toFixed(1)} KiB`}
                </li>
              ))}
            </ol>
          )}
        </section>
      )}
      {run.events.length > 0 && (
        <ol>{run.events.map((event) => (
          <li key={event.sequence}>{event.message} <small>· {(event.elapsed_ms / 1000).toFixed(1)} 秒</small></li>
        ))}</ol>
      )}
    </details>
  )
}

export function PastRuns({ runs, ...sources }: CaseSources & { runs: DiagnosisRun[] }) {
  if (!runs.length) return null
  return (
    <section className="past-runs" aria-label="先前诊断">
      <h3>先前诊断</h3>
      {[...runs].reverse().map((run) => (
        <details key={run.run_id}>
          <summary>
            第 {run.evidence_version} 轮 · {run.result ? resultText[run.result.status] : '运行失败'}
          </summary>
          <div className="past-run-content">
            <SubmittedEvidence run={run} {...sources} />
            {run.result && <><CarePlan result={run.result} version={run.evidence_version}/><ResultSummary result={run.result} {...sources} /></>}
            {run.error && <p>{run.error.message}</p>}
            <RunRecord run={run} caseId={sources.caseId} />
          </div>
        </details>
      ))}
    </section>
  )
}
