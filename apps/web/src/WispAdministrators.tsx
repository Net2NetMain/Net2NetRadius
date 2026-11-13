import { FormEvent, useEffect, useState } from 'react'

type Administrator = { id:number; username:string; display_name:string; enabled:boolean; role:string }

export default function WispAdministrators() {
  const [users,setUsers]=useState<Administrator[]>([])
  const [selected,setSelected]=useState<Administrator|null>(null)
  const [error,setError]=useState(''),[notice,setNotice]=useState(''),[busy,setBusy]=useState(false)
  const [confirmation,setConfirmation]=useState(''),[removing,setRemoving]=useState(false)
  async function load() {
    const response=await fetch('/api/admin/users',{cache:'no-store'})
    if(!response.ok)throw new Error('Could not load administrators')
    setUsers((await response.json()).filter((user:Administrator)=>user.role==='wisp_admin'))
  }
  useEffect(()=>{load().catch(error=>setError(error.message))},[])
  async function request(path:string,method:string,body:unknown) {
    const response=await fetch(path,{method,headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})
    if(!response.ok){const result=await response.json();throw new Error(typeof result.detail==='string'?result.detail:'Check the supplied fields')}
  }
  async function save(event:FormEvent<HTMLFormElement>) {
    event.preventDefault();const form=event.currentTarget
    const data=Object.fromEntries(new FormData(form)) as Record<string,unknown>
    if(!data.password)delete data.password
    setBusy(true);setError('');setNotice('')
    try {
      await request(`/api/admin/users${selected?`/${selected.id}`:''}`,selected?'PATCH':'POST',data)
      form.reset();setSelected(null);setRemoving(false);await load();setNotice('Administrator saved')
    }catch(error){setError((error as Error).message)}finally{setBusy(false)}
  }
  async function toggle(user:Administrator) {
    if(!user.enabled||window.confirm(`Disable ${user.display_name}? They will lose access immediately.`)) {
      setBusy(true);setError('');setNotice('')
      try {await request(`/api/admin/users/${user.id}`,'PATCH',{enabled:!user.enabled});await load();setNotice(user.enabled?'Administrator disabled':'Administrator enabled')}
      catch(error){setError((error as Error).message)}finally{setBusy(false)}
    }
  }
  async function remove() {
    if(!selected||confirmation!=='Delete')return
    setBusy(true);setError('');setNotice('')
    try {await request(`/api/admin/users/${selected.id}`,'DELETE',{confirmation});setSelected(null);setRemoving(false);setConfirmation('');await load();setNotice('Administrator removed')}
    catch(error){setError((error as Error).message)}finally{setBusy(false)}
  }
  return <section className="form-card wisp-administrators">
    <h2>WISP administrators</h2><p>Manage network administrator accounts. Only Super Admins can manage portal users.</p>
    {error&&<div className="form-error" role="alert">{error}</div>}{notice&&<p role="status">{notice}</p>}
    <form key={selected?.id??'new'} onSubmit={save}>
      <h3>{selected?'Edit administrator':'Add administrator'}</h3>
      <label>Display name<input name="display_name" defaultValue={selected?.display_name??''} minLength={2} maxLength={150} required disabled={busy}/></label>
      <label>Login username<input name="username" defaultValue={selected?.username??''} minLength={3} maxLength={150} autoComplete="off" required disabled={busy}/></label>
      <label>{selected?'Set new password':'Password'}<input name="password" type="password" minLength={12} maxLength={256} autoComplete="new-password" required={!selected} disabled={busy} placeholder={selected?'Leave blank to keep the current password':''}/></label>
      <div className="row-actions"><button className="primary" disabled={busy||removing}>{selected?'Save changes':'Add WISP user'}</button>{selected&&<button type="button" className="secondary" disabled={busy} onClick={()=>{setSelected(null);setRemoving(false)}}>Cancel editing</button>}</div>
    </form>
    <div className="admin-list">{users.map(user=><article key={user.id}>
      <p><b>{user.display_name}</b><br/><span>{user.username} · {user.enabled?'Enabled':'Disabled'}</span></p>
      <div className="row-actions"><button className="secondary" disabled={busy} onClick={()=>{setSelected(user);setRemoving(false);setError('')}}>Edit / set password</button><button className="secondary" disabled={busy} onClick={()=>toggle(user)}>{user.enabled?'Disable':'Enable'}</button><button className="danger-btn" disabled={busy} onClick={()=>{setSelected(user);setRemoving(true);setConfirmation('');setError('')}}>Remove</button></div>
    </article>)}{!users.length&&<p>No WISP administrators yet.</p>}</div>
    {removing&&selected&&<div><p>Remove <b>{selected.username}</b>? This permanently removes their portal access. Type <code>Delete</code> to confirm.</p><label>Confirmation<input value={confirmation} onChange={event=>setConfirmation(event.target.value)} disabled={busy}/></label><div className="row-actions"><button className="danger-btn" disabled={busy||confirmation!=='Delete'} onClick={remove}>Delete administrator</button><button className="secondary" disabled={busy} onClick={()=>setRemoving(false)}>Cancel</button></div></div>}
  </section>
}
