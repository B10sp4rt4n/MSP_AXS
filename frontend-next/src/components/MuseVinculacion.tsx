"use client";

import { useCallback, useEffect, useState } from "react";
import { useAuth } from "@clerk/nextjs";
import { api } from "@/lib/api";

type Estado = {
  estado: "no_vinculado" | "esperando_codigo" | "vinculado";
  disponible?: boolean;
  vence_en?: string;
  fuente_habilitada?: boolean;
  publicador_habilitado?: boolean;
  nombre_visitante_incluido?: boolean;
};

export default function MuseVinculacion({ condominioId }: { condominioId: string }) {
  const { getToken } = useAuth();
  const [estado, setEstado] = useState<Estado | null>(null);
  const [consentimiento, setConsentimiento] = useState(false);
  const [codigo, setCodigo] = useState("");
  const [ocupado, setOcupado] = useState(false);
  const [mensaje, setMensaje] = useState("");
  const [error, setError] = useState("");
  const ruta = `/muse/piloto/${encodeURIComponent(condominioId)}/vinculacion`;

  const actualizar = useCallback(async () => {
    const token = await getToken();
    if (!token) throw new Error("Inicia sesión para continuar.");
    setEstado(await api.get<Estado>(ruta, token));
  }, [getToken, ruta]);

  useEffect(() => {
    let vigente = true;
    getToken().then(token => token ? api.get<Estado>(ruta, token) : null)
      .then(result => { if (vigente) setEstado(result); })
      .catch(() => { if (vigente) setEstado(null); });
    return () => { vigente = false; };
  }, [getToken, ruta]);

  async function accion(tipo: "iniciar" | "confirmar" | "revocar") {
    setOcupado(true); setError(""); setMensaje("");
    try {
      const token = await getToken();
      if (!token) throw new Error("Inicia sesión para continuar.");
      const body = tipo === "iniciar" ? { consentimiento: estado?.estado === "esperando_codigo" || consentimiento }
        : tipo === "confirmar" ? { codigo } : {};
      const result = await api.post<{ publicacion?: string }>(`${ruta}/${tipo}`, body, token);
      setCodigo("");
      await actualizar();
      if (tipo === "iniciar") setMensaje(result.publicacion === "incierta"
        ? "No se confirmó el envío. Si Muse te envía el código, puedes escribirlo aquí."
        : "Revisa tu conversación con Muse en WhatsApp y escribe aquí el código que recibas.");
      if (tipo === "confirmar") setMensaje("Vivienda vinculada. Los avisos duran hasta 48 horas.");
      if (tipo === "revocar") setMensaje("La vinculación quedó cancelada.");
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "No se pudo completar la operación.");
    } finally { setOcupado(false); }
  }

  if (!estado || (estado.estado === "no_vinculado" && !estado.disponible && !mensaje)) return null;
  const vencimiento = estado.vence_en ? new Date(estado.vence_en).toLocaleString("es-MX", {
    dateStyle: "short", timeStyle: "short", timeZone: "America/Mexico_City",
  }) : "";

  return (
    <section className="mb-4 rounded-xl border border-gray-700 bg-gray-900 p-4" aria-labelledby="muse-titulo">
      <h2 id="muse-titulo" className="font-semibold">Avisos de tu vivienda con Muse</h2>
      <p className="mt-2 text-sm text-gray-300">
        Recibe por WhatsApp avisos de tus visitas hasta por 48 horas, también de noche.
      </p>
      <p className="mt-1 text-sm text-gray-300">{estado.nombre_visitante_incluido
        ? "Los avisos incluyen el nombre registrado de la visita y el movimiento."
        : "Los avisos son genéricos y no incluyen el nombre de la visita."}</p>
      <p className="mt-1 text-sm text-gray-300">Los avisos pasan por tu repositorio privado de GitHub y permanecen en su historial.</p>
      {estado.estado === "no_vinculado" && estado.disponible && <div className="mt-3">
        <label className="flex items-start gap-2 text-sm text-gray-200">
          <input type="checkbox" checked={consentimiento} onChange={e => setConsentimiento(e.target.checked)} />
          {estado.nombre_visitante_incluido
            ? "Acepto recibir avisos y compartir con Muse el nombre registrado de mis visitas mediante el repositorio privado."
            : "Acepto recibir avisos genéricos de esta vivienda en mi conversación con Muse."}
        </label>
        <button type="button" disabled={!consentimiento || ocupado} onClick={() => accion("iniciar")}
          className="mt-3 rounded bg-blue-600 px-3 py-2 text-sm font-semibold disabled:opacity-50">
          Conectar con Muse
        </button>
      </div>}
      {estado.estado === "esperando_codigo" && <form className="mt-3" onSubmit={e => { e.preventDefault(); accion("confirmar"); }}>
        <label htmlFor="muse-codigo" className="block text-sm">Código recibido por WhatsApp</label>
        <input id="muse-codigo" value={codigo} onChange={e => setCodigo(e.target.value.toUpperCase())}
          autoComplete="one-time-code" maxLength={10} pattern="[0-9A-Fa-f]{10}" required
          className="mt-1 w-full rounded border border-gray-600 bg-gray-950 px-3 py-2 text-white" />
        <button type="submit" disabled={ocupado || codigo.length !== 10}
          className="mt-3 rounded bg-blue-600 px-3 py-2 text-sm font-semibold disabled:opacity-50">
          Confirmar vinculación
        </button>
        <button type="button" disabled={ocupado} onClick={() => accion("iniciar")}
          className="ml-3 text-sm text-blue-300 underline disabled:opacity-50">
          Solicitar otro código
        </button>
        <button type="button" disabled={ocupado} onClick={() => accion("revocar")}
          className="ml-3 text-sm text-red-300 underline disabled:opacity-50">
          Cancelar vinculación
        </button>
      </form>}
      {estado.estado === "vinculado" && <div className="mt-3 text-sm">
        <p>Vinculación verificada hasta {vencimiento} (hora de Ciudad de México).</p>
        <p className="mt-1 text-gray-300">{estado.fuente_habilitada && estado.publicador_habilitado
          ? "Los avisos dependen de que Muse esté vigilando el canal."
          : "La conexión está verificada; los avisos aún no están activados."}</p>
        <button type="button" disabled={ocupado} onClick={() => accion("revocar")}
          className="mt-3 rounded border border-red-700 px-3 py-2 text-red-300 disabled:opacity-50">
          Cancelar avisos
        </button>
      </div>}
      {mensaje && <p role="status" className="mt-3 text-sm text-green-300">{mensaje}</p>}
      {error && <p role="alert" className="mt-3 text-sm text-red-300">{error}</p>}
    </section>
  );
}
