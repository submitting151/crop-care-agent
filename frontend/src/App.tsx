import { FieldOverview } from './FieldOverview'
import { captureStore, type Capture } from './localCapture'
import { FieldModules, Module, noteFor, type Readings } from './FieldBook'
import { CarePlan } from './CarePlan'
import { useEffect, useRef, useState, type DragEvent, type FormEvent } from 'react'
import { attachmentUrl, type DiagnosisRun } from './api'
import { PastRuns, ResultSummary, RunRecord, SubmittedEvidence, resultText } from './Report'
import { SupplementForm, usePhotoPreview } from './SupplementForm'
import { useInspection } from './useInspection'

const phaseText = {
  ready: '',
  restoring: '正在读取病例',
  creating: '正在创建病例',
  uploading: '正在上传原图',
  submitting: '正在提交诊断',
  tracking: '正在诊断',
}

function sizeText(bytes: number) {
  return bytes >= 1024 * 1024 ? `${(bytes / (1024 * 1024)).toFixed(1)} MiB` : `${Math.round(bytes / 1024)} KiB`
}

function DiagnosisProgress({ run }: { run: DiagnosisRun }) {
  const [now, setNow] = useState(Date.now)
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(timer)
  }, [])

  const elapsed = Math.max(0, Math.floor((now - Date.parse(run.created_at)) / 1000))
  const latest = run.events.at(-1)
  return (
    <section className="diagnosis-progress" aria-label="诊断进度">
      <div className="progress-heading">
        <h3>诊断进度</h3>
        <span>已等待 {elapsed} 秒</span>
      </div>
      <p className="screen-reader-only" role="status">{latest?.message || '诊断已排队，等待处理。'}</p>
      {run.events.length ? (
        <ol>
          {run.events.map((event) => <li key={event.sequence} aria-current={event === latest ? 'step' : undefined}>
            <span>{event.message}</span>
            <time dateTime={`PT${event.elapsed_ms / 1000}S`}>{(event.elapsed_ms / 1000).toFixed(1)} 秒</time>
          </li>)}
        </ol>
      ) : <p className="status-detail">诊断已排队，等待处理。</p>}
    </section>
  )
}

export function App() {
  const inspection = useInspection()
  const inputRef = useRef<HTMLInputElement>(null)
  const resultsRef = useRef<HTMLElement>(null)
  const [dragging, setDragging] = useState(false)
  const { attachment, caseId, file, run, phase } = inspection

  const [enteredCrop,setCrop] = useState('')
  const savedCrop = inspection.caseInfo?.crop_id
  const legacyLabels: Record<string,string> = {wheat:'小麦',corn:'玉米',tomato:'番茄',unknown:'不确定'}
  const crop = savedCrop ? (Object.prototype.hasOwnProperty.call(legacyLabels, savedCrop) ? legacyLabels[savedCrop] : savedCrop) : enteredCrop
  const [fields,setFields] = useState<Readings>({})
  const [maps,setMaps] = useState<File[]>([])
  const [observation,setObservation] = useState('')
  const [editedAt,setEditedAt] = useState<Date | null>(null)
  const [bookVersion,setBookVersion] = useState(0)

  const [online,setOnline] = useState(navigator.onLine)
  const [localDraft,setLocalDraft] = useState<Capture>()
  const [draftMessage,setDraftMessage] = useState('')
  const [saving,setSaving] = useState(false)
  useEffect(()=>{
    const sync=()=>setOnline(navigator.onLine)
    window.addEventListener('online',sync)
    window.addEventListener('offline',sync)
    captureStore().then(setLocalDraft).catch(()=>setDraftMessage('浏览器本地存储不可用'))
    return ()=>{window.removeEventListener('online',sync);window.removeEventListener('offline',sync)}
  },[])
  async function saveLocal() {
    setSaving(true)
    const snapshot={crop,fields,sample:inspection.sampleId,file,maps,observation,saved:Date.now()}
    try { await captureStore(snapshot);setLocalDraft(snapshot);setDraftMessage('本次采录及附件已保存到此设备') }
    catch { setDraftMessage('保存失败，请检查本机存储空间并保留本页') }
    finally {setSaving(false)}
  }
  function restoreLocal() {
    if(!localDraft || caseId || run || !editing) return
    if ((file || maps.length || inspection.note || inspection.sampleId) && !window.confirm('使用保存的草稿替换当前采录？')) return
    inspection.reset()
    setCrop(localDraft.crop)
    update(localDraft.fields,localDraft.maps,localDraft.observation)
    inspection.setSampleId(localDraft.sample)
    if(localDraft.file) inspection.selectFile(localDraft.file)
    setDraftMessage('已恢复草稿，请核对后提交')
  }

  function update(nextFields:Readings, nextMaps:File[], nextObservation:string) {
    setFields(nextFields)
    setMaps(nextMaps)
    setObservation(nextObservation)
    inspection.setNote(noteFor(nextFields,nextMaps,nextObservation))
    setEditedAt(new Date())
  }

  function reset() {
    if (!run && (file || inspection.sampleId || inspection.note || maps.length) && !window.confirm('清空本次采录并开始新的记录？')) return
    inspection.reset()
    update({}, [], '')
    setCrop('')
    setEditedAt(null)
    setBookVersion(v=>v+1)
  }

  const objectUrl = usePhotoPreview(file)

  const busy = phase !== 'ready'
  const editing = !busy && !run && !inspection.draft
  const rebuilding = Boolean(caseId && !inspection.caseInfo)
  const canStart = online && Boolean(crop.trim()) && inspection.note.length <= 4000 && !busy && !rebuilding && !run && Boolean(file || attachment || inspection.draft)
  const hasCase = Boolean(caseId || file || inspection.note || inspection.sampleId || crop)
  const activeRun = run?.status === 'queued' || run?.status === 'running'
  const result = run?.result
  const displayPhoto = file ? objectUrl : caseId && attachment ? attachmentUrl(caseId, attachment.attachment_id) : ''
  const filename = file?.name ?? attachment?.filename
  const status = busy ? phaseText[phase] : result ? resultText[result.status] :
    activeRun && !busy ? '等待查看进度' :
    run?.status === 'failed' && !busy ? '诊断运行失败' :
    '等待提交'
  const step = phase === 'tracking' || phase === 'submitting' ? 2 : result ? 3 : run ? 2 : 1

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (canStart) {
      void inspection.submitRound('initial', {crop_id: crop.trim(), region_id: fields['区域']?.trim() || null, plot_id: fields['地块编号']?.trim() || null})
      if (window.matchMedia('(max-width: 760px)').matches) resultsRef.current?.scrollIntoView({ block: 'start' })
    }
  }

  function drop(event: DragEvent<HTMLDivElement>) {
    event.preventDefault()
    setDragging(false)
    const photo = event.dataTransfer.files[0]
    if (editing && photo) { inspection.selectFile(photo); setEditedAt(new Date()) }
  }

  return (
    <>
      <header className="site-header">
        <div className="shell header-content">
          <div className="wordmark"><span className="brand-icon" aria-hidden="true"/><span>田间巡查站</span></div>
          <nav aria-label="工作台导航"><a href="#overview">田地概况</a><a href="#capture">田间采录</a><a href="#plan">管护方案</a></nav>
          <span className="local-label">{online?'网络已连接':'离线采录'}</span>
        </div>
      </header>
      <main className="shell field-book">
        <FieldOverview fields={Object.keys(fields).length || !run ? fields : Object.fromEntries((run.input.user_message || '').split('【田间采录】').slice(1).join('').trim().split('\n').map(line=>{const i=line.indexOf('：');return i>0?[line.slice(0,i),line.slice(i+1)]:['','']}))} crop={crop} sample={inspection.sampleId} health={result ? resultText[result.status] : run?.status==='failed' ? '诊断中断' : activeRun ? '分析中' : '待初筛'} editing={editing}/>
        {!online && <p className="station-alert" role="status">网络中断。可继续采录并保存本机草稿，恢复连接后再提交诊断。</p>}
        {(inspection.error || run?.status === 'failed' || result?.next_action.kind === 'expert') && <div className="alert-bar" role="alert">
          <strong>{inspection.error || run?.error?.message || (run?.status==='failed' ? '本轮诊断未完成' : '本轮建议专家复核')}</strong><a href="#plan">查看处理方式</a></div>}
        <div className="book-bar"><div><span className="status-dot"/> {run ? '病例记录' : '本次采录'}<small>{editedAt ? '最近编辑 '+editedAt.toLocaleTimeString('zh-CN',{hour:'2-digit',minute:'2-digit'}) : run ? '本轮创建 '+new Date(run.created_at).toLocaleString('zh-CN') : '尚未提交'}</small></div>
          {hasCase && <button className="text-button" type="button" onClick={()=>reset()} disabled={busy}>新建巡查</button>}</div>
        {editing && !caseId && <div className="draft-tools">
          <button type="button" disabled={saving || !hasCase && !maps.length} onClick={saveLocal}>保存本机草稿</button>
          {localDraft && <button type="button" onClick={restoreLocal}>恢复草稿 · {new Date(localDraft.saved).toLocaleString('zh-CN',{month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit'})}</button>}
          <span role="status">{draftMessage}</span>
        </div>}
        <div className="workspace">
          <section id="capture" className="card input-card" aria-labelledby="input-heading">
            <form id="initial-inspection" onSubmit={submit} onInvalidCapture={e=>{const el=e.target as HTMLElement; const section=el.closest('details');if(section)section.open=true}}>
              <div className="section-heading"><h2 id="input-heading">田间数据采录</h2><span className="section-aside">初诊记录</span></div>
              <label className="crop-row">巡查作物<input required maxLength={128} value={crop} disabled={!editing || !!caseId} placeholder="输入作物名称，如水稻" onChange={e=>setCrop(e.target.value)}/></label>
              <div key={bookVersion}>
              <Module name="叶片照片" description="清晰近照，保留原始病征" symbol="◩" required filled={!!filename} initial>
              <div
                className={`photo-area ${displayPhoto ? 'has-preview' : ''} ${dragging ? 'is-dragging' : ''}`}
                onDragOver={(event) => { event.preventDefault(); if (editing) setDragging(true) }}
                onDragLeave={() => setDragging(false)}
                onDrop={drop}
              >
                <input
                  ref={inputRef}
                  type="file"
                  accept="image/jpeg,image/png,image/webp,.mpo"
                  aria-label={'选择'+crop+'叶片照片'}
                  className="screen-reader-only"
                  tabIndex={-1}
                  disabled={!editing}
                  onChange={(event) => {
                    const photo = event.target.files?.[0]
                    if (photo) { inspection.selectFile(photo); setEditedAt(new Date()) }
                    event.target.value = ''
                  }}
                />
                {displayPhoto ? (
                  <img className="photo-preview" src={displayPhoto} alt="本次巡查的叶片照片" />
                ) : (
                  <div className="upload-empty">
                    <span className="upload-icon" aria-hidden="true">↑</span>
                    <button type="button" className="select-button" disabled={!editing} onClick={() => inputRef.current?.click()}>选择照片</button>
                    <p>也可将 JPEG、PNG 或 WebP 拖到这里</p>
                  </div>
                )}
              </div>
              {filename && (
                <div className="photo-caption">
                  <div className="file-meta">
                    <strong>{filename}</strong>
                    <small>{sizeText(file?.size ?? attachment!.size_bytes)}{attachment && ` · ${attachment.width} × ${attachment.height}`}</small>
                  </div>
                  {editing && <button type="button" className="text-button" onClick={() => inputRef.current?.click()}>更换照片</button>}
                </div>
              )}
              </Module>
              {run || inspection.draft ? <details className="archived-note"><summary>已提交或待确认的采录记录</summary><p>样点：{inspection.sampleId || '未填写'}</p><p>{inspection.note || '仅叶片照片'}</p></details>
                : <FieldModules fields={inspection.caseInfo ? {...fields,'区域':inspection.caseInfo.region_id ?? fields['区域'] ?? '', '地块编号':inspection.caseInfo.plot_id ?? fields['地块编号'] ?? ''} : fields} change={v=>update(v,maps,observation)} files={maps} changeFiles={v=>update(fields,v,observation)}
                  disabled={!editing} sample={inspection.sampleId} sampleLocked={!!inspection.caseInfo} setSample={v=>{inspection.setSampleId(v);setEditedAt(new Date())}}
                  observation={observation} setObservation={v=>update(fields,maps,v)}/>}
              </div>
              {inspection.note.length>4000 && <p role="alert" className="notice">合并后的采录文字超过 4000 字，请缩短描述或移除部分图件。</p>}
            </form>
          </section>

          <section id="plan" className="card result-card" aria-labelledby="result-heading" ref={resultsRef}>
            <div className="result-header">
              <div className="section-heading"><h2 id="result-heading">管护方案</h2><span className="plan-mark" aria-hidden="true">❧</span></div>
              <ol className="stages" aria-label="诊断步骤">
                {['证据采录', '病征分析', '管护行动'].map((label, index) => (
                  <li key={label} data-current={step === index + 1} data-complete={step > index + 1}
                    aria-current={step === index + 1 ? 'step' : undefined}>{label}</li>
                ))}
              </ol>
            </div>
            <div className="result-body">
              <div className="status-line" role="status">
                <span className={`status-dot ${busy ? 'pulsing' : ''}`} />{status}
                {run && <span className="round-version">第 {run.evidence_version} 轮</span>}
              </div>
              {inspection.error && (
                <div className="error-box" role="alert">
                  <p>{inspection.error}</p>
                  {caseId && <button type="button" className="text-button" onClick={inspection.refreshCase}>
                    {activeRun ? '继续查看进度' : '重新读取病例'}
                  </button>}
                </div>
              )}
              {phase === 'tracking' && run && <DiagnosisProgress key={run.run_id} run={run} />}
              {!busy && !run && !inspection.error && <p className="status-detail">{filename ? '叶片照片已就绪，可补充田间记录后开始诊断。' : '先添加一张叶片照片。你也可以补充土壤、气象和地块记录，供本轮判断参考。'}</p>}
              {!run && import.meta.env.VITE_SHARED_DEMO === '1' && <p className="status-detail">共享试用 · 每个浏览器会话每天可分析 3 轮。提交后，照片与巡查描述会发送给 DeepSeek。请使用有权分享的作物照片。病例临时保存，服务重启后可能清空。</p>}
              {!run && <button type="submit" form="initial-inspection" className="diagnose" disabled={!canStart}>{busy ? phaseText[phase] : inspection.draft ? '重新提交诊断' : '开始诊断'}</button>}
              {!result && !run && <div className="plan-outline"><b>方案内容</b><span>病征判断</span><span>下一步行动</span><span>证据与来源</span></div>}
              {!busy && run?.status === 'failed' && (
                <div className="error-box" role="alert">
                  <p>{run.error?.message ?? '诊断未完成。'}</p>
                  <button className="secondary-button" type="button" disabled={!online} onClick={() => void inspection.retry()}>用原证据重试</button>
                </div>
              )}
              {run && caseId && (
                <>
                  {run.evidence_version > 1 && (
                    <div className="round-input">
                      <SubmittedEvidence run={run} caseId={caseId} attachments={inspection.attachments} />
                    </div>
                  )}
                  {result && <><CarePlan key={run.run_id} result={result} version={run.evidence_version}/><details className="evidence-details"><summary>查看诊断证据与缺口</summary><ResultSummary result={result} caseId={caseId} attachments={inspection.attachments} /></details></>}
                  <RunRecord run={run} caseId={caseId} />
                  {run.status === 'completed' && (
                    <SupplementForm
                      note={inspection.draft?.user_message ?? inspection.supplementNote}
                      file={inspection.supplementFile}
                      editable={online && !busy && !inspection.draft}
                      busy={busy}
                      hasDraft={Boolean(inspection.draft)}
                      uploadedPhotoName={inspection.attachments.find((photo) =>
                        photo.attachment_id === inspection.draft?.attachment_ids[0],
                      )?.filename}
                      setNote={inspection.setSupplementNote}
                      setFile={inspection.selectSupplementFile}
                      relation={inspection.photoRelation}
                      setRelation={inspection.setPhotoRelation}
                      onSubmit={() => {if(online) void inspection.submitRound('supplement')}}
                    />
                  )}
                  <PastRuns runs={inspection.pastRuns} caseId={caseId} attachments={inspection.attachments} />
                </>
              )}
            </div>
          </section>
        </div>
      </main>
      {!run && <div className="mobile-action"><button className="diagnose" form="initial-inspection" type="submit" disabled={!canStart}>{busy ? phaseText[phase] : inspection.draft ? '重新提交诊断' : '开始诊断'}</button></div>}
    </>
  )
}
