import { ApiError } from './api';
const BASE=process.env.NEXT_PUBLIC_API_URL;
export async function treasuryRequest<T>(path:string,token:string,options:{method?:string;body?:unknown;signal?:AbortSignal;file?:boolean}={}):Promise<T>{
  if(!BASE)throw new ApiError('Tesorería aún no está configurada.',503);
  const form=options.body instanceof FormData;
  const response=await fetch(`${BASE}/tesoreria${path}`,{method:options.method||'GET',cache:'no-store',signal:options.signal,
    headers:{Authorization:`Bearer ${token}`,...(!form&&options.body?{'Content-Type':'application/json'}:{})},
    body:form?options.body as FormData:options.body?JSON.stringify(options.body):undefined});
  if(!response.ok){const data=await response.json().catch(()=>({}));throw new ApiError(typeof data.detail==='string'?data.detail:'No se pudo completar la operación.',response.status);}
  return (options.file?response.blob():response.json()) as Promise<T>;
}
export type TreasuryContext={id:string;tenant_id:string;label:string;role:'consulta'|'conciliador';release_stage:'piloto'|'productivo';timezone:string};
export type ReportSummary={report_id:string;title:string;period_start:string;period_end:string;currency:'MXN'|'USD'|null;reference_casa_id:string|null;reference_unit:string|null;source_sha256:string};
export type Month={id:string;label:string;opening:number;maintenance:number;regularizations:number;extraordinary:number;expenses:number;yearEndFund:number;gardenFund:number;reportedFunds:number;reportedIncome:number;reportedClosing:number;calculated:{income:number;funds:number;monthly_flow:number;closing:number;funds_difference:number;closing_difference:number;income_difference:number}};
export type Observation={case_id:string;title:string;category:string;period:string;finding:string;action:string;requires_support:boolean};
export type TreasuryReview={review_id:string;case_id:string;version:number;status:'pendiente'|'en_revision'|'validada';note:string;method:'pdf_fuente'|'soporte_adjunto';document_ids:string[];created_by:string;created_at:string;actor_name?:string};
export type TreasuryDocument={document_id:string;case_id:string|null;kind:'source'|'support';name:string;mime_type:string;size_bytes:number;sha256:string;created_at:string};
export type ReportDetail=ReportSummary&{months:Month[];totals:{income:number;expenses:number;funds:number;closing:number};observations:Observation[];reviews:TreasuryReview[];history:TreasuryReview[];history_has_more:boolean;documents:TreasuryDocument[]};
export function treasuryPath(ctx:TreasuryContext,path=''){return `/${encodeURIComponent(ctx.tenant_id)}${path}?access_id=${encodeURIComponent(ctx.id)}`;}
export function money(value:number){return `${value<0?'−':''}$${new Intl.NumberFormat('es-MX',{minimumFractionDigits:2,maximumFractionDigits:2}).format(Math.abs(value)/100)}`;}
