"use client";

import { useCallback, useEffect, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { useAuth, UserButton } from "@clerk/nextjs";
import SolicitudesAcceso from "@/components/SolicitudesAcceso";
import { AutorizarVisita } from "@/components/ReglasAcceso";
import { PwaInstall } from "@/components/PwaRuntime";
import ResidentNotifications from "@/components/ResidentNotifications";
import ResidentInvitationQR from "@/components/ResidentInvitationQR";
import { api } from "@/lib/api";
import { horaPresencia, resumirPresencia } from "@/lib/presencia";
import { invitacionesResidente, movimientosResidente, residentTab, type ResidentTab } from "@/lib/residente-app";
import type { Visita, Condominio } from "@/lib/types";

interface Profile { nombre: string; rol: string; condominio_id: string | null; casa_unidad: string | null; }
type Data = { profile: Profile; condos: Condominio[]; tenant: string; visitas: Visita[]; historial: Visita[]; updated: number };
const TABS: { id: ResidentTab; label: string; icon: string }[] = [
  { id: "inicio", label: "Inicio", icon: "⌂" }, { id: "invitaciones", label: "Invitaciones", icon: "+" },
  { id: "movimientos", label: "Movimientos", icon: "⇄" }, { id: "vivienda", label: "Mi vivienda", icon: "▦" },
];
const action = "inline-flex min-h-12 items-center justify-center rounded-2xl px-4 py-3 text-sm font-semibold focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-[#E5FF00] disabled:opacity-50";
const box = "rounded-2xl border border-gray-800 bg-gray-900/80 p-4";

export default function ResidenteClient() {
  const { userId } = useAuth();
  return <ResidentApp key={userId ?? "signed-out"} />;
}
function ResidentApp() {
  const router = useRouter(), params = useSearchParams();
  const tab = residentTab(params.get("vista")), selectedVisit = params.get("visita");
  const { getToken } = useAuth();
  const [data, setData] = useState<Data | null>(null);
  const [revision, setRevision] = useState(0), [tenant, setTenant] = useState("");
  const [error, setError] = useState(""), [loading, setLoading] = useState(true);
  const [online, setOnline] = useState(true), [cancelId, setCancelId] = useState<string | null>(null);
  const [busy, setBusy] = useState(false), [actionError, setActionError] = useState("");
  const refresh = useCallback(() => setRevision(value => value + 1), []);
  useEffect(() => {
    const update = () => setOnline(navigator.onLine);
    const reconnect = () => { update(); refresh(); };
    update(); window.addEventListener("online", reconnect); window.addEventListener("offline", update);
    return () => { window.removeEventListener("online", reconnect); window.removeEventListener("offline", update); };
  }, [refresh]);
  useEffect(() => {
    const visible = () => { if (document.visibilityState === "visible" && navigator.onLine) refresh(); };
    document.addEventListener("visibilitychange", visible);
    const timer = window.setInterval(visible, 30000);
    return () => { document.removeEventListener("visibilitychange", visible); window.clearInterval(timer); };
  }, [refresh]);
  useEffect(() => {
    const controller = new AbortController(); let active = true;
    async function load() {
      const token = await getToken();
      if (!active) return;
      setLoading(true); setError("");
      if (!token) throw new Error("Tu sesión no está disponible. Vuelve a iniciar sesión.");
      const profile = await api.get<Profile>("/auth/me", token, controller.signal);
      const condos = await api.get<Condominio[]>("/condominios/", token, controller.signal);
      const id = profile.rol === "RESIDENTE" ? profile.condominio_id ?? "" : condos.find(c => c.condominio_id === tenant)?.condominio_id ?? profile.condominio_id ?? condos[0]?.condominio_id ?? "";
      if (!id || (profile.rol === "RESIDENTE" && !profile.casa_unidad)) throw new Error("Tu cuenta aún no tiene una vivienda asignada. Contacta a tu administrador.");
      const visitas = await api.get<Visita[]>(`/visitas/mis-visitas/${encodeURIComponent(id)}`, token, controller.signal);
      const historial = await api.get<Visita[]>(`/visitas/movimientos-residente/${encodeURIComponent(id)}`, token, controller.signal);
      if (active) setData({ profile, condos, tenant: id, visitas, historial, updated: Date.now() });
    }
    load().catch(e => { if (active) setError(e instanceof Error ? e.message : "No pudimos cargar tus visitas."); }).finally(() => { if (active) setLoading(false); });
    return () => { active = false; controller.abort(); };
  }, [getToken, revision, tenant]);
  function navigate(id: ResidentTab) {
    setCancelId(null); setActionError("");
    router.replace(`/dashboard/residente${id === "inicio" ? "" : `?vista=${id}`}`, { scroll: false });
  }
  async function cancel() {
    if (!data || !cancelId || busy) return;
    setBusy(true); setActionError("");
    try {
      const token = await getToken(); if (!token) throw new Error("Vuelve a iniciar sesión.");
      await api.patch(`/visitas/${encodeURIComponent(cancelId)}/cancelar?condominio_id=${encodeURIComponent(data.tenant)}`, {}, token);
      setCancelId(null); refresh();
    } catch (e) { setActionError(e instanceof Error ? e.message : "No se pudo cancelar la visita."); } finally { setBusy(false); }
  }
  const summary = data ? resumirPresencia(data.historial, data.updated) : null;
  const invitations = data ? invitacionesResidente(data.visitas, data.updated) : [];
  const movements = data ? movimientosResidente(data.historial) : [];
  const condo = data?.condos.find(c => c.condominio_id === data.tenant), activeResident = data?.profile.rol === "RESIDENTE";
  function visitCard(v: Visita) {
    return <article key={v.visita_id} className={box}>
      <div className="flex items-start justify-between gap-3"><div className="min-w-0"><h3 className="break-words font-semibold">{v.nombre_visitante}</h3><p className="mt-1 text-xs text-gray-400">{v.tipo_visita.replaceAll("_", " ")}</p></div><span className="shrink-0 rounded-full bg-purple-400/15 px-2.5 py-1 text-xs text-purple-200">Por llegar</span></div>
      {v.proposito && <p className="mt-3 break-words text-sm text-gray-300">{v.proposito}</p>}
      <p className="mt-3 text-xs text-gray-400">Creada: {horaPresencia(v.created_at)}</p>
      {v.qr_vigencia && <p className="mt-1 text-xs text-gray-400">QR válido hasta: {horaPresencia(v.qr_vigencia)}</p>}
      <ResidentInvitationQR visitaId={v.visita_id} nombre={v.nombre_visitante} />
      {!v.solicitud_remota_id && (!v.autorizada_por || !v.proposito) && data && <AutorizarVisita visitaId={v.visita_id} condominioId={data.tenant} proposito={v.proposito} onSaved={refresh} />}
      {cancelId === v.visita_id ? <div className="mt-3 rounded-xl border border-red-400/40 p-3"><p className="text-sm">¿Cancelar la visita de {v.nombre_visitante}?</p><div className="mt-2 flex flex-wrap gap-2"><button type="button" disabled={busy || !online} onClick={cancel} className={`${action} bg-red-700`}>{busy ? "Cancelando…" : "Sí, cancelar visita"}</button><button type="button" disabled={busy} onClick={() => setCancelId(null)} className={`${action} bg-gray-800`}>Conservar visita</button></div></div> : <button type="button" disabled={!online} onClick={() => { setCancelId(v.visita_id); setActionError(""); }} className="mt-3 min-h-11 rounded-lg px-2 text-sm text-red-300 hover:bg-red-500/10">Cancelar visita</button>}
    </article>;
  }
  return <div data-resident-app className="min-h-dvh bg-gray-950 text-white">
    <header className="border-b border-gray-800 bg-gray-950 px-4 pb-4 pt-[max(1rem,env(safe-area-inset-top))]"><div className="mx-auto flex max-w-2xl items-center justify-between gap-3"><a href="/dashboard" aria-label="AXS, abrir portal" className="flex items-center gap-3 rounded-lg focus-visible:outline-2 focus-visible:outline-purple-400">
      {/* eslint-disable-next-line @next/next/no-img-element */}
      <img src="/brand/axs-icon-192.png" alt="" width={44} height={44} className="rounded-xl" /><div><p className="text-lg font-bold tracking-wide">AXS</p><p className="text-xs text-gray-400">{condo?.nombre ?? "Mi residencial"}</p></div></a><div className="flex items-center gap-3"><a href="/dashboard/configuracion" className="min-h-11 content-center text-xs text-gray-400">Mi cuenta</a><UserButton /></div></div></header>
    <main className="mx-auto max-w-2xl space-y-5 px-4 pt-5 pb-[calc(7rem+env(safe-area-inset-bottom))]">
      {!online && <p role="status" className="rounded-xl border border-amber-600/50 bg-amber-950/30 p-3 text-sm text-amber-200">Sin conexión. Conéctate para actualizar movimientos y crear invitaciones.</p>}
      <div className="flex items-start justify-between gap-3"><div><p className="text-sm text-gray-400">{activeResident ? data?.profile.casa_unidad : "Portal del residente"}</p><h1 className="mt-1 text-2xl font-bold">{TABS.find(t => t.id === tab)?.label}</h1></div><button type="button" onClick={refresh} disabled={loading || !online} className={`${action} border border-gray-700 text-gray-300`}>{loading ? "Cargando…" : "Actualizar"}</button></div>
      {loading && !data && <p role="status" className="py-8 text-center text-gray-400">Cargando tu información…</p>}
      {error && <div role="alert" className="rounded-2xl border border-red-700 bg-red-950/20 p-4"><p>{error}</p><button type="button" disabled={!online} onClick={refresh} className={`${action} mt-3 bg-gray-800`}>Reintentar</button></div>}
      {actionError && <p role="alert" className="text-sm text-red-300">{actionError}</p>}
      {data && <>
        {!activeResident && <div className={box}><p className="text-sm text-amber-200">Estás en una cuenta de administración. Las visitas de esta vista corresponden a la vivienda vinculada a tu cuenta.</p>{data.condos.length > 1 && <label className="mt-3 block text-sm">Condominio<select className="mt-2 min-h-12 w-full rounded-xl border border-gray-700 bg-gray-800 px-3 text-base" value={data.tenant} onChange={e => setTenant(e.target.value)}>{data.condos.map(c => <option key={c.condominio_id} value={c.condominio_id}>{c.nombre}</option>)}</select></label>}<a className="mt-3 inline-block min-h-11 content-center text-sm text-purple-300" href="/dashboard">Abrir mis portales</a></div>}
        {tab === "inicio" && <>
          <section className="rounded-3xl border border-purple-400/30 bg-[radial-gradient(ellipse_at_top_right,rgba(139,44,255,0.4),rgba(17,24,39,0.9))] p-5"><p className="text-sm text-purple-200">Hola, {data.profile.nombre?.split(" ")[0] || "bienvenido"}</p><h2 className="mt-2 text-xl font-semibold">¿Esperas a alguien?</h2><p className="mt-2 text-sm leading-6 text-gray-300">Crea una invitación y comparte su QR de acceso.</p><a href="/dashboard/residente/nueva" aria-disabled={!online} onClick={e => { if (!online) e.preventDefault(); }} className={`${action} mt-5 w-full bg-[#E5FF00] text-gray-950`}>+ Invitar una visita</a></section>
          <div className="grid grid-cols-3 gap-2" aria-label="Resumen de visitas">{[{ label: "Dentro", value: summary?.dentro.length ?? 0 }, { label: "Entradas hoy", value: summary?.entradasHoy ?? 0 }, { label: "Salidas hoy", value: summary?.salidasHoy ?? 0 }].map(item => <button key={item.label} type="button" onClick={() => navigate("movimientos")} className="min-h-24 rounded-2xl border border-gray-800 bg-gray-900 p-3 text-left"><span className="block text-2xl font-bold text-[#E5FF00]">{item.value}</span><span className="mt-1 block text-xs text-gray-300">{item.label}</span></button>)}</div>
          {summary?.revisar.length ? <p role="status" className="text-sm text-amber-200">Hay {summary.revisar.length} registro(s) con horarios por revisar. Consulta a administración.</p> : null}
          <SolicitudesAcceso key={data.tenant} condominioId={data.tenant} residente />
          <section className={box}><h2 className="font-semibold">Último movimiento</h2>{summary?.ultimo ? <><p className="mt-3 break-words">{summary.ultimo.visita.nombre_visitante}</p><p className="mt-1 text-sm text-gray-400">{summary.ultimo.tipo} · {horaPresencia(summary.ultimo.fecha)}</p></> : <p className="mt-3 text-sm text-gray-400">Aún no hay entradas o salidas registradas.</p>}<button type="button" onClick={() => navigate("movimientos")} className="mt-2 min-h-11 text-sm text-purple-300">Ver movimientos →</button></section><PwaInstall />
        </>}
        {tab === "invitaciones" && <><a href="/dashboard/residente/nueva" aria-disabled={!online} onClick={e => { if (!online) e.preventDefault(); }} className={`${action} w-full bg-[#E5FF00] text-gray-950`}>+ Invitar una visita</a><p className="text-sm text-gray-400">Visitas pendientes de entrada. Los QR vencidos dejan de aparecer aquí.</p>{invitations.length ? invitations.map(visitCard) : <div className={`${box} py-8 text-center text-gray-400`}>No tienes invitaciones vigentes por llegar.</div>}</>}
        {tab === "movimientos" && <>
          {summary && summary.dentro.length > 0 && <section className={box}><h2 className="font-semibold text-emerald-300">Dentro ahora · {summary.dentro.length}</h2><ul className="mt-3 space-y-2">{summary.dentro.map(v => <li key={v.visita_id} className="break-words text-sm">{v.nombre_visitante}<span className="block text-xs text-gray-400">Entrada: {horaPresencia(v.entrada_registrada_en!)}</span></li>)}</ul></section>}
          {selectedVisit && !data.historial.some(v => v.visita_id === selectedVisit) && <p role="status" className="text-sm text-amber-200">Este movimiento no está disponible en tu vivienda actual.</p>}
          <h2 className="font-semibold">Entradas y salidas</h2>{movements.length ? movements.map(m => <article key={`${m.visita.visita_id}:${m.tipo}`} className={`${box} ${selectedVisit === m.visita.visita_id ? "ring-2 ring-purple-400" : ""}`}><p className="break-words font-semibold">{m.visita.nombre_visitante}</p><p className={`mt-2 text-sm ${m.tipo === "Entrada" ? "text-emerald-300" : "text-purple-300"}`}>{m.tipo} registrada</p><p className="mt-1 text-sm text-gray-400">{horaPresencia(m.fecha)}</p></article>) : <p className={`${box} text-sm text-gray-400`}>Aún no hay entradas o salidas registradas.</p>}
        </>}
        {tab === "vivienda" && <>
          <section className={box}><h2 className="font-semibold">Mi vivienda</h2><dl className="mt-4 space-y-3 text-sm"><div><dt className="text-gray-400">Residencial</dt><dd className="mt-1 break-words">{condo?.nombre ?? "Condominio asignado"}</dd></div><div><dt className="text-gray-400">Casa o departamento</dt><dd className="mt-1 break-words">{data.profile.casa_unidad ?? "Sin vivienda vinculada"}</dd></div><div><dt className="text-gray-400">Mi cuenta</dt><dd className="mt-1 break-words">{data.profile.nombre}</dd></div></dl><p className="mt-4 text-xs leading-5 text-gray-500">Administración gestiona las personas vinculadas a tu vivienda.</p></section>
          {activeResident && <ResidentNotifications key={data.tenant} />}<PwaInstall />
          <a href="/dashboard/configuracion" className={`${action} w-full border border-gray-700`}>Configuración de mi cuenta</a>
        </>}
        <p className="text-center text-xs leading-5 text-gray-500">Actualizado: {horaPresencia(new Date(data.updated).toISOString())}<br />Horarios de Ciudad de México</p>
      </>}
    </main>
    <nav aria-label="Navegación del residente" className="fixed inset-x-0 bottom-0 z-30 border-t border-gray-800 bg-gray-950/95 px-2 pb-[max(0.5rem,env(safe-area-inset-bottom))] pt-2 backdrop-blur-lg"><div className="mx-auto grid max-w-2xl grid-cols-4 gap-1">{TABS.map(item => <button key={item.id} type="button" aria-current={tab === item.id ? "page" : undefined} onClick={() => navigate(item.id)} className={`flex min-h-14 flex-col items-center justify-center gap-1 rounded-xl px-1 py-2 focus-visible:outline-2 focus-visible:outline-purple-400 ${tab === item.id ? "bg-purple-500/15 text-[#E5FF00]" : "text-gray-400 hover:bg-gray-900"}`}><span aria-hidden="true" className="text-xl leading-5">{item.icon}</span><span className="text-[11px] font-medium sm:text-xs">{item.label}</span></button>)}</div></nav>
  </div>;
}

