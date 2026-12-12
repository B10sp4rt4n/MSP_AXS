"use client";

import { useEffect, useState } from "react";
import { useAuth } from "@clerk/nextjs";
import { api } from "@/lib/api";
import { usePwa } from "./PwaRuntime";

type Config = { enabled: boolean; public_key: string | null };
const button = "mt-3 min-h-12 w-full rounded-xl border border-purple-400/50 px-4 text-sm font-semibold disabled:opacity-50";
function applicationKey(value: string): Uint8Array<ArrayBuffer> {
  const decoded = atob(value.replace(/-/g, "+").replace(/_/g, "/") + "=".repeat((4 - value.length % 4) % 4));
  return Uint8Array.from(decoded, c => c.charCodeAt(0));
}

export default function ResidentNotifications() {
  const { getToken } = useAuth();
  const { registration, ios, installed } = usePwa();
  const [config, setConfig] = useState<Config | null>(null);
  const [active, setActive] = useState(false);
  const [includeName, setIncludeName] = useState(false);
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [supported, setSupported] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [revision, setRevision] = useState(0);

  useEffect(() => {
    let live = true;
    async function load() {
      const token = await getToken();
      if (!live) return;
      setLoading(true); setError("");
      setSupported("PushManager" in window && "Notification" in window && "serviceWorker" in navigator);
      if (!token) throw new Error("Vuelve a iniciar sesión.");
      const result = await api.get<Config>("/notificaciones/configuracion", token);
      const sub = await registration?.pushManager.getSubscription();
      const status = sub ? await api.post<{ active: boolean; include_name: boolean }>("/notificaciones/estado", { endpoint: sub.endpoint }, token) : { active: false, include_name: false };
      if (live) { setConfig(result); setActive(status.active); setIncludeName(status.include_name); }
    }
    load().catch(e => { if (live) setError(e instanceof Error ? e.message : "No pudimos consultar tus avisos."); })
      .finally(() => { if (live) setLoading(false); });
    return () => { live = false; };
  }, [getToken, registration, revision]);

  async function activate() {
    if (!registration || !config?.public_key || busy) return;
    setBusy(true); setError(""); setMessage("");
    let created: PushSubscription | null = null;
    try {
      // Request permission in the tap handler, before network calls, for iOS.
      const permission = await Notification.requestPermission();
      if (permission !== "granted") throw new Error("Los avisos no se activaron. Puedes permitirlos desde los ajustes del navegador o de AXS.");
      const existing = await registration.pushManager.getSubscription();
      const sub = existing ?? await registration.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: applicationKey(config.public_key) });
      if (!existing) created = sub;
      const token = await getToken();
      if (!token) throw new Error("Vuelve a iniciar sesión.");
      await api.post("/notificaciones/suscripciones", { subscription: sub.toJSON(), include_name: includeName, consent: true }, token);
      setActive(true); setMessage("Avisos activados en este dispositivo.");
    } catch (e) {
      if (created) await created.unsubscribe().catch(() => false);
      setError(e instanceof Error ? e.message : "No se pudieron activar los avisos.");
    } finally { setBusy(false); }
  }

  async function deactivate() {
    if (busy) return;
    setBusy(true); setError(""); setMessage("");
    try {
      const sub = await registration?.pushManager.getSubscription();
      const token = await getToken();
      if (!token) throw new Error("Vuelve a iniciar sesión.");
      if (sub) {
        await api.post("/notificaciones/desactivar", { endpoint: sub.endpoint }, token);
        await sub.unsubscribe();
      }
      setActive(false); setMessage("Avisos desactivados en este dispositivo.");
    } catch (e) { setError(e instanceof Error ? e.message : "No se pudieron desactivar los avisos."); }
    finally { setBusy(false); }
  }

  return <section aria-label="Avisos en este dispositivo" className="rounded-2xl border border-gray-800 bg-gray-900/80 p-4">
    <h2 className="font-semibold">Avisos en este dispositivo</h2>
    <p className="mt-2 text-sm leading-6 text-gray-300">Recibe entradas y salidas de tu vivienda, también para visitas sin preregistro.</p>
    {loading ? <p role="status" className="mt-3 text-sm text-gray-400">Consultando avisos…</p> : <>
      {ios && !installed ? <p className="mt-3 text-sm text-amber-200">Primero agrega AXS a la pantalla de inicio y ábrela desde su icono.</p>
        : !supported ? <p className="mt-3 text-sm text-amber-200">Este navegador no admite avisos push. Prueba con un navegador actualizado.</p>
        : !config?.enabled ? <p className="mt-3 text-sm text-gray-400">Los avisos directos aún no están habilitados para tu residencial.</p>
        : <>
          <p className={`mt-3 text-sm ${active ? "text-emerald-300" : "text-gray-400"}`}>{active ? "Activados" : "Desactivados"}</p>
          <label className="mt-3 flex min-h-11 items-center gap-3 text-sm"><input type="checkbox" checked={includeName} onChange={e => setIncludeName(e.target.checked)} disabled={busy} className="h-5 w-5" />Mostrar nombre de la visita en el aviso</label>
          <p className="mt-1 text-xs leading-5 text-gray-500">El nombre podría verse en la pantalla bloqueada. Activa los avisos en tu dispositivo personal.</p>
          <button type="button" className={button} disabled={busy || !registration || (ios && !installed)} onClick={activate}>{busy ? "Guardando…" : active ? "Guardar preferencia" : "Activar avisos"}</button>
        </>}
      {active && <button type="button" onClick={deactivate} disabled={busy} className={button}>Desactivar avisos</button>}
    </>}
    {error && <div role="alert" className="mt-3 text-sm text-red-300"><p>{error}</p><button type="button" onClick={() => setRevision(v => v + 1)} className="min-h-11 underline">Reintentar</button></div>}
    {message && <p role="status" className="mt-3 text-sm text-emerald-300">{message}</p>}
  </section>;
}
