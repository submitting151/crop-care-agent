import { useState } from 'react'
import type { DiagnosisResult } from './api'

const levels = { observe:'持续观察', collect:'补采证据', recheck:'田间复查', expert:'专家复核' }
const conclusions = { candidate:'候选病种，待复核', pending:'证据不足，病种待核实', no_visible_symptoms:'本轮未见明显病征' }

export function CarePlan({result,version}:{result:DiagnosisResult;version:number}) {
  const [feedback,setFeedback] = useState('')
  const disease = result.candidates.map(c=>c.name).join('、')
  const care = result.care_review
  const lines = [disease,conclusions[result.status],levels[result.next_action.kind],result.next_action.instruction,result.next_action.reason,result.followup_question,...result.references.map(r=>r.name+' '+r.url)].filter(Boolean)
  async function copy() {
    if (care?.source) lines.push('地域管护依据：'+care.source.name+' '+care.source.url)
    try { await navigator.clipboard.writeText(['第 '+version+' 轮管护方案',...lines].join('\n'));setFeedback('方案已复制') }
    catch { setFeedback('无法访问剪贴板，可选中方案文字手动复制。') }
  }
  return <details className="care-plan" open><summary><b>本轮管护方案</b><span data-level={result.next_action.kind}>{levels[result.next_action.kind]}</span></summary>
    <h3>{disease || conclusions[result.status]}</h3>{disease && <p>{conclusions[result.status]}</p>}
    <ul><li>{result.next_action.instruction}</li>{result.followup_question && result.followup_question!==result.next_action.instruction && <li>{result.followup_question}</li>}</ul>
    {result.next_action.reason && <p>判断依据：{result.next_action.reason}</p>}
    {care && <p>{care.status === 'completed' ? '管护模型已复核本轮动作。' : '本轮采用基础巡查规则。'}
      {care.source && <> 地域管护依据　<a href={care.source.url} target="_blank" rel="noreferrer">{care.source.name}</a></>}
    </p>}
    {result.references.map(r=><a key={r.url} href={r.url} target="_blank" rel="noreferrer">{r.name}</a>)}
    <button className="secondary-button" onClick={copy} type="button">复制方案</button><small role="status">{feedback}</small>
  </details>
}

