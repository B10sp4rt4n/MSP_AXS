'use client';
import {useAuth} from '@clerk/nextjs';
import {useEffect,useState} from 'react';
import {treasuryRequest,type TreasuryContext} from '@/lib/treasury-api';
export default function TreasuryEntry(){
  if(process.env.NEXT_PUBLIC_TREASURY_ENABLED!=='true')return null;
  return <AuthorizedEntry/>;
}
function AuthorizedEntry(){
  const {getToken,userId}=useAuth();
  const [allowed,setAllowed]=useState<string|null>(null);
  useEffect(()=>{const controller=new AbortController();if(!userId)return;
    void(async()=>{try{const token=await getToken();if(!token)return;const contexts=await treasuryRequest<TreasuryContext[]>('/contextos',token,{signal:controller.signal});if(!controller.signal.aborted)setAllowed(contexts.length?userId:null);}catch{if(!controller.signal.aborted)setAllowed(null);}})();
    return()=>controller.abort();},[getToken,userId]);
  if(!userId||allowed!==userId)return null;
  return <a href="/dashboard/tesoreria" className="block rounded-xl border border-teal-800 bg-gray-900 p-5 transition-colors hover:border-teal-400 hover:bg-gray-800"><div aria-hidden="true" className="mb-3 text-2xl">▤</div><h2 className="font-semibold text-white">Tesorería</h2><p className="mt-1 text-sm text-gray-400">Conciliación de cuentas, aclaraciones y documentos de respaldo.</p></a>;
}
