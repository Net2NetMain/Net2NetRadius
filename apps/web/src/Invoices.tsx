import { useEffect, useState } from 'react'

export default function Invoices({subscriberId}:{subscriberId?:number}) {
  const [billing,setBilling]=useState<any>(null),[error,setError]=useState(''),[busy,setBusy]=useState(false)
  const endpoint=subscriberId?`/api/subscribers/${subscriberId}/invoices`:'/api/client/invoices'
  async function load(){setBusy(true);setError('');try{const response=await fetch(endpoint,{cache:'no-store'});const data=await response.json();if(!response.ok)throw new Error(data.detail??'Invoices could not be loaded');setBilling(data)}catch(error){setError((error as Error).message)}finally{setBusy(false)}}
  useEffect(()=>{setBilling(null);load()},[endpoint])
  const amount=(value:unknown,currency:string)=>`${currency} ${Number(value??0).toFixed(2)}`
  return <section className="client-panel"><h2>Invoices</h2><p>View invoices from your WISP billing account.</p><button className="secondary" disabled={busy} onClick={load}>{busy?'Loading…':'Refresh invoices'}</button>{error&&<p className="form-error" role="alert">{error}</p>}{billing&&!billing.linked&&<p>{billing.message}</p>}{billing?.linked&&<><p><b>{billing.customer.name}</b> · Outstanding {amount(billing.outstanding,billing.currency)}</p>{billing.system_suspended&&<p>Account marked suspended in Net2Net. PPPoE service is managed separately.</p>}<div className="invoice-list">{billing.invoices.map((invoice:any)=><details key={invoice.id}><summary><b>{invoice.number}</b> · {invoice.status} · {amount(invoice.amount_due,invoice.currency)} due</summary><p>Issued: {invoice.issued_at?.slice(0,10)??'—'} · Due: {invoice.due_at?.slice(0,10)??'—'}</p><p>Total {amount(invoice.total,invoice.currency)}</p><a className="secondary" href={`${endpoint}/${invoice.id}/pdf`}>Download invoice PDF</a></details>)}</div>{!billing.invoices.length&&<p>No issued invoices for this account yet.</p>}</>}</section>
}
