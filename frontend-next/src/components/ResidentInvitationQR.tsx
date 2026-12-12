"use client";

import { useState } from "react";
import { useAuth } from "@clerk/nextjs";
import { api } from "@/lib/api";
import { horaPresencia } from "@/lib/presencia";

type QR = { visita_id: string; qr_base64: string; qr_vigencia: string };

export default function ResidentInvitationQR({ visitaId, nombre }: { visitaId: string; nombre: string }) {
  const { getToken } = useAuth();
  const [qr, setQr] = useState<QR | null>(null);
  const [busy, setBusy] = useState(false), [error, setError] = useState("");
  async function open() {
    setBusy(true); setError("");
    try {
      const token = await getToken();
      if (!token) throw new Error("Vuelve a iniciar sesión.");
      setQr(await api.get<QR>(`/preregistro/qr/${encodeURIComponent(visitaId)}`, token));
    } catch (e) { setError(e instanceof Error ? e.message : "No se pudo recuperar el QR."); }
    finally { setBusy(false); }
  }
  function download() {
    if (!qr) return;
    const link = document.createElement("a");
    link.href = `data:image/png;base64,${qr.qr_base64}`;
    link.download = `AXS-${visitaId}.png`; link.click();
  }
  async function share() {
    if (!qr) return;
    setError("");
    try {
      const blob = await fetch(`data:image/png;base64,${qr.qr_base64}`).then(r => r.blob());
      const file = new File([blob], `AXS-${visitaId}.png`, { type: "image/png" });
      if (!navigator.canShare?.({ files: [file] })) {
        download(); setError("Adjunta la imagen descargada al mensaje de tu visita."); return;
      }
      await navigator.share({ files: [file], title: "AXS · Invitación",
        text: `Visita: ${nombre}. Válido hasta ${horaPresencia(qr.qr_vigencia)} (CDMX). Presenta el QR en caseta.` });
    } catch (e) {
      if (!(e instanceof Error && e.name === "AbortError")) setError("No se pudo compartir. Puedes descargar el QR.");
    }
  }
  return <div className="mt-3">
    <button type="button" disabled={busy} onClick={open} className="min-h-11 rounded-xl border border-purple-400/40 px-3 py-2 text-sm text-purple-200">{busy ? "Consultando…" : "Ver y compartir QR"}</button>
    {qr && <div className="mt-3 rounded-xl border border-gray-700 p-3 text-center">
      {/* eslint-disable-next-line @next/next/no-img-element */}
      <img src={`data:image/png;base64,${qr.qr_base64}`} alt={`QR de acceso de ${nombre}`} width={224} height={224} className="mx-auto rounded-lg bg-white p-2" />
      <p className="mt-2 text-xs text-gray-400">Válido hasta {horaPresencia(qr.qr_vigencia)} (CDMX)</p>
      <div className="mt-2 flex flex-wrap justify-center gap-2"><button type="button" onClick={share} className="min-h-11 rounded-lg bg-purple-700 px-3 text-sm">Compartir QR</button><button type="button" onClick={download} className="min-h-11 rounded-lg bg-gray-800 px-3 text-sm">Descargar QR</button><button type="button" onClick={() => setQr(null)} className="min-h-11 px-3 text-sm text-gray-400">Ocultar</button></div>
    </div>}
    {error && <p role="status" className="mt-2 text-sm text-amber-200">{error}</p>}
  </div>;
}
