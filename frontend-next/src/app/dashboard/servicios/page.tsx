import { auth } from '@clerk/nextjs/server';
import { redirect } from 'next/navigation';
import ServiciosClient from '@/components/ServiciosClient';

export default async function ServiciosPage() {
  const { userId } = await auth();
  if (!userId) redirect('/sign-in');
  return <ServiciosClient />;
}
