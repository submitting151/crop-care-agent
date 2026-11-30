import type { Readings } from './FieldBook'

interface Props { fields: Readings; crop: string; sample: string; health: string; editing: boolean }
export function openModule(name: string) {
  const target = Array.from(document.querySelectorAll<HTMLDetailsElement>('#capture .module')).find(item => item.querySelector('.module-title b')?.textContent === name)
  if (target) { target.open = true; target.scrollIntoView({block:'center'}); target.querySelector('summary')?.focus({preventScroll:true}) }
}
export function FieldOverview({ fields:f, crop, sample, health, editing }:Props) {
  const m = [
    ['土壤含水量', f['含水量（%）'] ? f['含水量（%）']+'%' : '待测量','土壤情况','≋'],
    ['天气', [f['光照'], f['温度（℃）'] && f['温度（℃）']+'℃'].filter(Boolean).join(' ') || '待记录','气象与环境','☼'],
    ['作物健康',health,'现场观察','✧'],
    ['灌溉',f['灌溉状态'] || '待记录','灌溉与设备','◉'],
    ['设备',f['设备状态'] || '未登记','灌溉与设备','◈'],
    ['传感器',f['传感器编号'] || '未接入','灌溉与设备','⌁']
  ]
  return <section id="overview" className="station-overview" aria-label="田地概况">
    <div className="station-hero"><div><p>田地概况</p><h1>{f['地块编号'] || '田间巡查工作台'}</h1><span>{[crop,f['生育期'],sample && '样点 '+sample].filter(Boolean).join('　 /　 ')}</span>
    {editing && <button type="button" onClick={()=>openModule('地块与位置')}>{f['地块编号']?'编辑地块':'登记地块'}　＋</button>}</div>
    <div className="plot-map" aria-label="田垄示意图"><span>{f['地块编号'] || '巡查地块'}</span><small>田垄示意</small></div></div>
    <div className="reading-head"><h2>田间读数</h2><span>本次采录 · 人工更新</span></div>
    <div className="reading-grid">{m.map(([label,value,mod,icon])=><button type="button" key={label} disabled={!editing && label!=='作物健康'} onClick={()=>label==='作物健康' && !editing ? document.getElementById('plan')?.scrollIntoView():openModule(mod)}><span className="reading-label"><i aria-hidden="true">{icon}</i>{label}</span><strong>{value}</strong></button>)}</div>
    {f['设备状态']==='中断' && <p className="station-alert" role="alert">设备中断　{f['传感器编号'] || '当前设备'} 的采样需人工核对。</p>}
  </section>
}

