import { auth } from '@clerk/nextjs/server';
import { redirect } from 'next/navigation';
import TesoreriaClient from '@/components/TesoreriaClient';
export default async function TreasuryPage(){
  const {userId}=await auth();
  if(!userId)redirect('/sign-in');
  return <TesoreriaClient/>;
}
