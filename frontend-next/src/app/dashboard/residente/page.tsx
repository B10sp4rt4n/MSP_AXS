import { auth } from "@clerk/nextjs/server";
import { redirect } from "next/navigation";
import ResidenteClient from "./ResidenteClient";
import { Suspense } from "react";

export default async function ResidentePage() {
  const { userId } = await auth();
  if (!userId) redirect("/sign-in");
  return <Suspense fallback={<p role="status" className="bg-gray-950 p-6 text-white">Abriendo AXS…</p>}><ResidenteClient /></Suspense>;
}

