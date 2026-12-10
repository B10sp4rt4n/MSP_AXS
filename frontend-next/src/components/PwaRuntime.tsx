"use client";

import { createContext, useContext, useEffect, useState, useSyncExternalStore, type ReactNode } from "react";

interface InstallPrompt extends Event {
  prompt(): Promise<void>;
  userChoice: Promise<{ outcome: "accepted" | "dismissed" }>;
}
type PwaState = {
  registration: ServiceWorkerRegistration | null;
  installed: boolean;
  ios: boolean;
  prompt: InstallPrompt | null;
};
const Context = createContext<PwaState>({ registration: null, installed: false, ios: false, prompt: null });
export const usePwa = () => useContext(Context);
function subscribeDisplay(callback: () => void) {
  const display = window.matchMedia("(display-mode: standalone)");
  display.addEventListener("change", callback);
  window.addEventListener("appinstalled", callback);
  return () => { display.removeEventListener("change", callback); window.removeEventListener("appinstalled", callback); };
}
const noSubscribe = () => () => {};
const notInstalled = () => false;

export default function PwaRuntime({ children }: { children: ReactNode }) {
  const [state, setState] = useState<PwaState>({ registration: null, installed: false, ios: false, prompt: null });
  const installedNow = useSyncExternalStore(subscribeDisplay, () => window.matchMedia("(display-mode: standalone)").matches || !!(navigator as Navigator & { standalone?: boolean }).standalone, notInstalled);
  const ios = useSyncExternalStore(noSubscribe, () => /iPad|iPhone|iPod/.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1), notInstalled);
  useEffect(() => {
    let active = true;
    const standalone = window.matchMedia("(display-mode: standalone)");
    const installed = () => standalone.matches || !!(navigator as Navigator & { standalone?: boolean }).standalone;
    const update = () => setState(s => ({ ...s, installed: installed() }));
    const onPrompt = (event: Event) => {
      event.preventDefault();
      setState(s => ({ ...s, prompt: event as InstallPrompt }));
    };
    const onInstalled = () => setState(s => ({ ...s, installed: true, prompt: null }));
    standalone.addEventListener("change", update);
    window.addEventListener("beforeinstallprompt", onPrompt);
    window.addEventListener("appinstalled", onInstalled);
    if ("serviceWorker" in navigator && window.isSecureContext) {
      navigator.serviceWorker.register("/sw.js", { scope: "/", updateViaCache: "none" })
        .then(() => navigator.serviceWorker.ready)
        .then(registration => { if (active) setState(s => ({ ...s, registration })); })
        .catch(() => { /* The online portal remains usable if registration fails. */ });
    }
    return () => {
      active = false;
      standalone.removeEventListener("change", update);
      window.removeEventListener("beforeinstallprompt", onPrompt);
      window.removeEventListener("appinstalled", onInstalled);
    };
  }, []);
  return <Context.Provider value={{ ...state, installed: installedNow || state.installed, ios }}>{children}</Context.Provider>;
}

export function PwaInstall() {
  const { installed, ios, prompt } = usePwa();
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [consumed, setConsumed] = useState(false);
  if (installed) return <p className="text-xs text-emerald-300">AXS está instalada en este dispositivo.</p>;
  return <section className="rounded-2xl border border-purple-400/30 bg-purple-500/10 p-4" aria-label="Instalar AXS">
    <h2 className="font-semibold">AXS en tu celular</h2>
    <p className="mt-1 text-sm text-gray-300">Agrega AXS a tu pantalla de inicio para abrirla desde su icono.</p>
    {prompt && !consumed ? <button type="button" disabled={busy} className="mt-3 min-h-11 rounded-xl bg-[#E5FF00] px-4 text-sm font-bold text-gray-950 disabled:opacity-50" onClick={async () => {
      setBusy(true);
      try {
        await prompt.prompt();
        const choice = await prompt.userChoice;
        setMessage(choice.outcome === "accepted" ? "Completa la instalación en tu dispositivo." : "Puedes instalar AXS después desde el menú del navegador.");
      } catch { setMessage("Abre el menú del navegador y elige Instalar app o Agregar a pantalla de inicio."); }
      finally { setBusy(false); setConsumed(true); }
    }}>Instalar AXS</button> : <details className="mt-3 text-sm">
      <summary className="min-h-11 cursor-pointer py-2 text-[#E5FF00]">Cómo instalarla</summary>
      <p className="mt-1 text-gray-300">{ios ? "En Safari, abre Compartir y elige Agregar a pantalla de inicio. Después abre AXS desde su icono." : "En el menú del navegador, elige Instalar app o Agregar a pantalla de inicio. Si no aparece, prueba con Chrome, Edge o Safari actualizado."}</p>
    </details>}
    {message && <p role="status" className="mt-2 text-sm text-gray-300">{message}</p>}
  </section>;
}
