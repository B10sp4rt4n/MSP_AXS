import type { Visita } from "./types";
import { instante } from "./presencia";

export type ResidentTab = "inicio" | "invitaciones" | "movimientos" | "vivienda";
export function residentTab(value: string | null): ResidentTab {
  return value === "invitaciones" || value === "movimientos" || value === "vivienda" ? value : "inicio";
}
export function movimientosResidente(visitas: Visita[]) {
  return visitas.flatMap(visita => {
    const entrada = instante(visita.entrada_registrada_en);
    const salida = instante(visita.salida_registrada_en);
    return [
      ...(entrada !== null ? [{ visita, tipo: "Entrada" as const, fecha: visita.entrada_registrada_en!, timestamp: entrada }] : []),
      ...(salida !== null ? [{ visita, tipo: "Salida" as const, fecha: visita.salida_registrada_en!, timestamp: salida }] : []),
    ];
  }).sort((a, b) => b.timestamp - a.timestamp || a.visita.visita_id.localeCompare(b.visita.visita_id));
}
export function invitacionesResidente(visitas: Visita[], now: number) {
  return visitas.filter(visita => {
    if (visita.entrada_registrada_en || !["pendiente", "activa"].includes(visita.estado)) return false;
    const expiry = instante(visita.qr_vigencia ?? visita.vigencia ?? null);
    return !visita.qr_token || (expiry !== null && expiry > now);
  }).sort((a, b) => (instante(b.created_at) ?? 0) - (instante(a.created_at) ?? 0));
}
