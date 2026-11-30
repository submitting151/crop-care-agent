import type { Readings } from './FieldBook'
export type Capture = { crop:string; fields:Readings; sample:string; file:File|null; maps:File[]; observation:string; saved:number }
export async function captureStore(value?:Capture | null):Promise<Capture | undefined> {
  const db = await new Promise<IDBDatabase>((resolve,reject)=>{
    const req=indexedDB.open('field-station-capture',1)
    req.onupgradeneeded=()=>req.result.createObjectStore('capture')
    req.onsuccess=()=>resolve(req.result)
    req.onerror=()=>reject(req.error)
  })
  try {return await new Promise<Capture|undefined>((resolve,reject)=>{
    const tx=db.transaction('capture',value===undefined?'readonly':'readwrite')
    const store=tx.objectStore('capture')
    const request=value===undefined?store.get('initial'):value===null?store.delete('initial'):store.put(value,'initial')
    tx.oncomplete=()=>resolve(value===undefined ? request.result as Capture|undefined : undefined)
    tx.onabort=()=>reject(tx.error)
    tx.onerror=()=>reject(tx.error)
  })} finally { db.close() }
}

