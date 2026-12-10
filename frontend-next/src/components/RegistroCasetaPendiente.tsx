"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useAuth } from "@clerk/nextjs";
import { api } from "@/lib/api";
import type { Visita } from "@/lib/types";
import { evaluarVisita } from "@/lib/guardia-flow";
import IdentificacionVisita from "./IdentificacionVisita";
import SolicitudesAcceso from "./SolicitudesAcceso";
import type { Reglas } from "./ReglasAcceso";

const button = "min-h-12 w-full rounded-xl border border-gray-600 px-4 py-3 font-semibold disabled:opacity-50";

export default function RegistroCasetaPendiente({ visitaInicial }: { visitaInicial: Visita }) {
  const { getToken } = useAuth();
  const [visita, setVisita] = useState(visitaInicial);
  const [reglas, setReglas] = useState<Reglas | null>(null);
  const [identificacion, setIdentificacion] = useState(false);
  const [capturando, setCapturando] = useState(false);
  const [busy, setBusy] = useState(false);
  const [incierto, setIncierto] = useState(false);
  const [fresh, setFresh] = useState(false);
  const [error, setError] = useState("");
  const lock = useRef(false);
  const alive = useRef(true);
  const scope = `?condominio_id=${encodeURIComponent(visitaInicial.condominio_id)}`;
  const path = `/visitas/${encodeURIComponent(visitaInicial.visita_id)}`;
  const token = useCallback(async () => {
    const value = await getToken();
    if (!value) throw new Error("Tu sesión terminó. Vuelve a iniciar sesión.");
    return value;
  }, [getToken]);
  const cargar = useCallback(async () => {
    const auth = await token();
    const [actual, config] = await Promise.all([
      api.get<Visita>(path + scope, auth, AbortSignal.timeout(15000)),
      api.get<Reglas>(`/condominios/${encodeURIComponent(visitaInicial.condominio_id)}/reglas-acceso`, auth, AbortSignal.timeout(15000)),
    ]);
    if (alive.current) { setVisita(actual); setReglas(config); setFresh(true); }
    return { actual, config };
  }, [path, scope, token, visitaInicial.condominio_id]);
  useEffect(() => {
    alive.current = true;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      if (!lock.current) {
        try { await cargar(); }
        catch { if (!stopped) setFresh(false); }
      }
      if (!stopped) timer = setTimeout(poll, 5000);
    };
    void poll();
    return () => { stopped = true; alive.current = false; clearTimeout(timer); };
  }, [cargar]);
  async function comprobar() {
    if (lock.current) return;
    lock.current = true; setBusy(true); setError("");
    try { await cargar(); setIncierto(false); }
    catch { setFresh(false); setError("No se pudo comprobar el registro. Conserva esta visita y vuelve a consultar."); }
    finally { lock.current = false; setBusy(false); }
  }
  async function confirmar() {
    if (lock.current || capturando || incierto) return;
    lock.current = true; setBusy(true); setError("");
    let enviado = false;
    try {
      const { actual, config } = await cargar();
      if (actual.entrada_registrada_en) return;
      const revision = evaluarVisita(actual, "entrada", config, null);
      if (!revision.permitida) throw new Error(revision.mensaje);
      if (config.exigir_identificacion_sin_preregistro && !identificacion) throw new Error("Guarda ambas fotos de identificación antes de confirmar la entrada.");
      enviado = true;
      await api.patch(path + "/entrada" + scope, {}, await token(), AbortSignal.timeout(20000));
      await cargar();
    } catch (e) {
      if (enviado) {
        try { const { actual } = await cargar(); if (actual.entrada_registrada_en) return; }
        catch { /* A read must resolve an uncertain write before retrying. */ }
        setIncierto(true);
      }
      setError(e instanceof Error ? e.message : "No se pudo confirmar la entrada.");
    } finally { lock.current = false; setBusy(false); }
  }
  const resultado = evaluarVisita(visita, "entrada", reglas, null);
  const exigeFotos = !!reglas?.exigir_identificacion_sin_preregistro;
  if (visita.entrada_registrada_en) return <section role="status" className="space-y-4 rounded-xl border border-emerald-500 p-4">
    <h2 className="text-xl font-bold">Entrada registrada</h2>
    <p>{visita.nombre_visitante} · {visita.casa_unidad}</p>
    <p>La entrada quedó guardada en el mismo registro de la visita.</p>
    <a href="/dashboard/guardia" className={`${button} inline-block text-center`}>Volver a caseta</a>
  </section>;
  return <section className="space-y-4">
    <h2 className="text-xl font-bold">Visita pendiente: {visita.nombre_visitante}</h2>
    <p>Destino: {visita.casa_unidad}. La entrada todavía no está registrada.</p>
    <p className="text-sm text-amber-200">{exigeFotos ? "La identificación es obligatoria para esta entrada sin prerregistro." : "Captura aquí el frente y reverso de la identificación."}</p>
    <IdentificacionVisita visitaId={visita.visita_id} condominioId={visita.condominio_id}
      nombreInvitado={visita.nombre_visitante} initialOpen onReadyChange={setIdentificacion} onBusyChange={setCapturando} />
    {visita.destino_tipo === "vivienda" && visita.destino_id && !visita.autorizada_por && <SolicitudesAcceso
      condominioId={visita.condominio_id} destinoId={visita.destino_id} visita={visita} onRevisar={() => { void comprobar(); }} />}
    <p role="status">{fresh ? resultado.mensaje : "Comprobando las reglas y el estado de la visita…"}</p>
    {error && <p role="alert" className="text-amber-200">{error}</p>}
    {incierto ? <p className="text-amber-200">No repitas la entrada hasta comprobar qué quedó registrado.</p> : <button
      disabled={busy || capturando || !fresh || !resultado.permitida || (exigeFotos && !identificacion)}
      className={`${button} bg-emerald-800`} onClick={confirmar}>Confirmar entrada de {visita.nombre_visitante}</button>}
    <button disabled={busy || capturando} className={button} onClick={comprobar}>{busy ? "Comprobando…" : "Comprobar registro"}</button>
    <p className="text-xs text-gray-400">Si sales de esta pantalla, recupera esta visita en caseta para continuar con el mismo registro.</p>
  </section>;
}
