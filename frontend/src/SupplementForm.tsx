import { useEffect, useRef, useState, type FormEvent } from 'react'
import type { PhotoRelation } from './api'

interface SupplementFormProps {
  note: string
  file: File | null
  editable: boolean
  busy: boolean
  hasDraft: boolean
  uploadedPhotoName?: string
  setNote: (note: string) => void
  setFile: (file: File | null) => void
  relation: PhotoRelation | null
  setRelation: (relation: PhotoRelation) => void
  onSubmit: () => void
}

export function usePhotoPreview(file: File | null) {
  const [url, setUrl] = useState('')
  useEffect(() => {
    if (!file) {
      setUrl('')
      return
    }
    const preview = URL.createObjectURL(file)
    setUrl(preview)
    return () => URL.revokeObjectURL(preview)
  }, [file])
  return url
}

export function SupplementForm({
  note, file, editable, busy, hasDraft, uploadedPhotoName, setNote, setFile, relation, setRelation, onSubmit,
}: SupplementFormProps) {
  const fileInput = useRef<HTMLInputElement>(null)
  const preview = usePhotoPreview(file)
  const canSubmit = !busy && (hasDraft || (file ? relation === 'same_leaf' : Boolean(note.trim())))

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (canSubmit) onSubmit()
  }

  return (
    <form className="supplement-form" onSubmit={submit} aria-labelledby="supplement-heading">
      <h3 id="supplement-heading">补充证据</h3>
      <p>可填写现场所见，或补拍同一片叶的清晰近照。</p>
      <label className="form-field">
        <span>补充观察</span>
        <textarea rows={3} maxLength={4000} disabled={!editable} value={note}
          placeholder="例如同一片叶的背面也能看到隆起的小点。"
          onChange={(event) => setNote(event.target.value)} />
      </label>
      {hasDraft && (
        <p role="status">上次提交尚未确认。重新提交时会沿用原来的编号和证据。</p>
      )}
      <div className="supplement-photo">
        <input ref={fileInput} type="file" accept="image/jpeg,image/png,image/webp,.mpo"
          aria-label="选择补证照片" className="screen-reader-only" tabIndex={-1} disabled={!editable}
          onChange={(event) => {
            const selected = event.target.files?.[0]
            if (selected) setFile(selected)
            event.target.value = ''
          }} />
        {!file && uploadedPhotoName && <p className="status-detail">已上传照片 · {uploadedPhotoName}</p>}
        {file && (
          <div className="supplement-preview">
            {preview && <img src={preview} alt="补拍的叶片照片" />}
            <p>{file.name}</p>
            <button type="button" className="text-button" disabled={!editable}
              onClick={() => setFile(null)}>移除照片</button>
          </div>
        )}
        <button type="button" className="secondary-button" disabled={!editable}
          onClick={() => fileInput.current?.click()}>{file ? '更换补证照片' : '添加补证照片'}</button>
      </div>
      {file && (
        <fieldset className="photo-relation" disabled={!editable}>
          <legend>补证照片来自同一片叶吗？</legend>
          <label><input type="radio" name="photo-relation" checked={relation === 'same_leaf'}
            onChange={() => setRelation('same_leaf')} />同一片叶</label>
          <label><input type="radio" name="photo-relation" checked={relation === 'different_leaf'}
            onChange={() => setRelation('different_leaf')} />其他叶片</label>
          <label><input type="radio" name="photo-relation" checked={relation === 'unsure'}
            onChange={() => setRelation('unsure')} />不确定</label>
          {(relation === 'different_leaf' || relation === 'unsure') && (
            <p role="status">请换成同一片叶的照片。要分析其他叶片，请新建巡查。</p>
          )}
        </fieldset>
      )}
      <button type="submit" className="primary-button" disabled={!canSubmit}>
        {busy ? '正在提交补证' : hasDraft ? '重新提交补证' : '提交补证'}
      </button>
    </form>
  )
}
