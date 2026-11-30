import { useRef, useState, type ReactNode } from 'react'
import { usePhotoPreview } from './SupplementForm'

export type Readings = Record<string, string>

export function noteFor(fields: Readings, files: File[], observation: string) {
  const rows = Object.entries(fields).filter(([,v]) => v.trim()).map(([k,v]) => k + '：' + v)
  if (files.length) rows.push('遥感图件（仅本地预览，未上传）：' + files.map(f => f.name).join('、'))
  return [observation.trim(), rows.length ? '【田间采录】\n' + rows.join('\n') : ''].filter(Boolean).join('\n\n')
}

export function Module({name, description, required, filled, symbol, children, initial}: {
  name: string; description: string; required?: boolean; filled: boolean; symbol: string; children: ReactNode; initial?: boolean
}) {
  const [open,setOpen] = useState(Boolean(initial))
  return <details className="module" open={open} onToggle={e=>setOpen(e.currentTarget.open)}>
    <summary><span className="module-icon" aria-hidden="true">{symbol}</span><span className="module-title"><b>{name}</b><small>{description}</small></span>
      <span className={'flag ' + (filled ? 'filled' : '')}>{required ? '必填' : '选填'} · {filled ? '已录入' : '未填'}</span><i aria-hidden="true" /></summary>
    <div className="module-content">{children}</div></details>
}

function Thumb({file,remove,disabled}: {file:File;remove:()=>void;disabled:boolean}) {
  const url = usePhotoPreview(file)
  return <li><img src={url || undefined} alt={file.name}/><span>{file.name}</span><button type="button" onClick={remove} disabled={disabled} aria-label={'移除 ' + file.name}>移除</button></li>
}

interface Props {
  fields: Readings; change:(fields:Readings)=>void; files:File[]; changeFiles:(files:File[])=>void
  disabled:boolean; sample:string; setSample:(v:string)=>void; sampleLocked:boolean; observation:string; setObservation:(v:string)=>void
}
export function FieldModules({fields,change,files,changeFiles,disabled,sample,setSample,sampleLocked,observation,setObservation}:Props) {
  const picker = useRef<HTMLInputElement>(null)
  const [imageError,setImageError] = useState('')
  const [over,setOver] = useState(false)
  const set = (key:string,value:string) => change({...fields,[key]:value})
  const any = (keys:string[]) => keys.some(key=>Boolean(fields[key]))
  function add(list:FileList | null) {
    if (disabled || !list) return
    const valid = Array.from(list).filter(f=>['image/png','image/jpeg','image/webp'].includes(f.type))
    const merged = [...files]
    valid.forEach(f=>{if(!merged.some(old=>old.name===f.name && old.size===f.size && old.lastModified===f.lastModified)) merged.push(f)})
    setImageError(valid.length!==list.length ? '支持 JPEG、PNG 和 WebP，请重新选择图件。' : '')
    changeFiles(merged)
  }
  const select = (key:string,options:string[]) => <label>{key}<select value={fields[key] || ''} onChange={e=>set(key,e.target.value)}><option value="">未记录</option>{options.map(v=><option key={v}>{v}</option>)}</select></label>
  const number = (key:string,min:number,max:number) => <label>{key}<input type="number" min={min} max={max} step="any" placeholder="未测量" value={fields[key] || ''} onChange={e=>set(key,e.target.value)} /></label>
  const text = (key:string,placeholder:string,locked=false) => <label>{key}<input disabled={locked} maxLength={100} value={fields[key] || ''} placeholder={placeholder} onChange={e=>set(key,e.target.value)}/></label>
  return <>
    <Module name="雷达与遥感" symbol="▧" description="雷达扫描图、无人机影像" filled={!!files.length}>
      <div className={'remote-drop ' + (over?'over':'')} onDragOver={e=>{e.preventDefault();setOver(!disabled)}} onDragLeave={()=>setOver(false)} onDrop={e=>{e.preventDefault();setOver(false);add(e.dataTransfer.files)}}>
        <input hidden ref={picker} type="file" multiple accept="image/jpeg,image/png,image/webp" disabled={disabled} onChange={e=>{add(e.target.files);e.target.value=''}}/>
        <button className="secondary-button" type="button" disabled={disabled} onClick={()=>picker.current?.click()}>选择遥感图件</button><p>支持多张拖入。图像仅在本页预览，文件名随观察文字提交。</p>
      </div>
      {imageError && <p role="alert">{imageError}</p>}
      <ul className="thumbs">{files.map((f,i)=><Thumb key={f.name+f.size+f.lastModified} file={f} disabled={disabled} remove={()=>changeFiles(files.filter((_,j)=>j!==i))}/>)}</ul>
    </Module>
    <Module name="土壤情况" symbol="≋" description="土质、含水量与养分" filled={any(['土壤类型','含水量（%）','pH','养分情况','墒情'])}>
      <fieldset disabled={disabled} className="field-grid">{select('土壤类型',['砂土','壤土','黏土'])}{number('pH',0,14)}
        <label>含水量（%）<input type="number" min="0" max="100" step="any" value={fields['含水量（%）'] || ''} placeholder="未测量" onChange={e=>set('含水量（%）',e.target.value)}/></label>
        <label>调节含水量<input aria-label="调节含水量" type="range" min="0" max="100" value={fields['含水量（%）'] || '0'} onChange={e=>set('含水量（%）',e.target.value)}/></label>
        {select('养分情况',['偏低','适中','偏高'])}{select('墒情',['干旱','适宜','过湿','积水'])}</fieldset>
    </Module>
    <Module name="地块与位置" symbol="⌖" description="区域、地块与样点编号" filled={!!sample || any(['区域','地块编号'])}>
      <fieldset disabled={disabled} className="field-grid">{text('区域','乡镇或试验站',sampleLocked)}{text('地块编号','如 B-02',sampleLocked)}<label>样点编号<input maxLength={128} disabled={sampleLocked} value={sample} placeholder="如 A1" onChange={e=>setSample(e.target.value)}/></label></fieldset>
    </Module>
    <Module name="气象与环境" symbol="☼" description="温湿度、降雨与光照" filled={any(['温度（℃）','空气湿度（%）','近期降雨','光照'])}>
      <fieldset disabled={disabled} className="field-grid">{number('温度（℃）',-70,65)}{number('空气湿度（%）',0,100)}{select('近期降雨',['无降雨','小雨','中雨','大雨'])}{select('光照',['晴','多云','阴','遮阴'])}</fieldset>
    </Module>
    <Module name="灌溉与设备" symbol="◉" description="现场灌溉记录、传感器编号与中断" filled={any(['灌溉状态','设备状态','传感器编号'])}>
      <fieldset disabled={disabled} className="field-grid">{select('灌溉状态',['未灌溉','已滴灌','已喷灌','已漫灌'])}{select('设备状态',['现场正常','中断','待核查'])}{text('传感器编号','现场读取的编号')}{text('采样时间','如 11 月 25 日 09:30')}</fieldset>
    </Module>
    <Module name="现场观察" symbol="✎" description="生育期、植株部位与病征" filled={!!observation || any(['生育期','观察部位'])}>
      <fieldset disabled={disabled} className="field-grid">{text('生育期','如苗期、开花期')}{text('观察部位','如叶背、茎部、穗部')}
        <label className="wide">观察描述<textarea rows={3} maxLength={4000} value={observation} placeholder="记录叶片部位、病斑形态或分布" onChange={e=>setObservation(e.target.value)}/></label></fieldset>
    </Module>
  </>
}

