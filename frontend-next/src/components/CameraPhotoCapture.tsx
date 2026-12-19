"use client";

import { useEffect, useId, useRef, useState } from "react";

export default function CameraPhotoCapture({ side, onCapture, onClose }: {
  side: "frente" | "reverso" | "salida";
  onCapture: (file: File) => void;
  onClose: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const video = useRef<HTMLVideoElement>(null);
  const mounted = useRef(false);
  const titleId = useId();
  const [ready, setReady] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [cameras, setCameras] = useState<MediaDeviceInfo[]>([]);
  const [deviceId, setDeviceId] = useState("");
  const [activeDeviceId, setActiveDeviceId] = useState("");
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    mounted.current = true;
    const modal = dialog.current;
    const previousFocus = document.activeElement;
    modal?.showModal();
    return () => {
      mounted.current = false;
      modal?.close();
      if (previousFocus instanceof HTMLElement && previousFocus.isConnected) previousFocus.focus();
    };
  }, []);

  useEffect(() => {
    let cancelled = false;
    let stream: MediaStream | undefined;
    const target = video.current;
    const stop = () => stream?.getTracks().forEach(track => track.stop());
    async function start() {
      try {
        if (!navigator.mediaDevices?.getUserMedia) {
          throw new Error("unsupported");
        }
        stream = await navigator.mediaDevices.getUserMedia({
          audio: false,
          video: {
            ...(deviceId ? { deviceId: { exact: deviceId } } : { facingMode: { ideal: "environment" } }),
            width: { ideal: 1920 }, height: { ideal: 1080 },
          },
        });
        if (cancelled || !target) { stop(); return; }
        target.srcObject = stream;
        await target.play();
        if (cancelled) { stop(); return; }
        setReady(true);
        setActiveDeviceId(stream.getVideoTracks()[0]?.getSettings().deviceId ?? "");
        // Device discovery is optional; a working camera can still capture.
        try {
          const devices = await navigator.mediaDevices.enumerateDevices();
          if (!cancelled) setCameras(devices.filter(device => device.kind === "videoinput"));
        } catch { /* Keep the active camera. */ }
      } catch (cause) {
        stop();
        if (cancelled) return;
        setReady(false);
        const name = cause instanceof Error ? cause.name : "";
        setError(name === "NotAllowedError" || name === "SecurityError"
          ? "Permite el uso de la cámara para AXS en tu navegador y vuelve a intentar."
          : name === "NotFoundError" || name === "OverconstrainedError"
            ? "No encontramos esa cámara. Conecta una cámara o elige otra."
            : "No pudimos abrir la cámara. Comprueba que esté conectada y que otra aplicación no la esté usando.");
      }
    }
    void start();
    return () => { cancelled = true; stop(); if (target) target.srcObject = null; };
  }, [deviceId, attempt]);

  function capture() {
    const source = video.current;
    if (!ready || busy || !source?.videoWidth || !source.videoHeight) return;
    setBusy(true);
    const canvas = document.createElement("canvas");
    const scale = Math.min(1, 1920 / Math.max(source.videoWidth, source.videoHeight));
    canvas.width = Math.round(source.videoWidth * scale);
    canvas.height = Math.round(source.videoHeight * scale);
    const context = canvas.getContext("2d");
    if (!context) { setBusy(false); setError("No pudimos capturar la foto. Vuelve a intentar."); return; }
    context.drawImage(source, 0, 0, canvas.width, canvas.height);
    canvas.toBlob(blob => {
      if (!mounted.current) return;
      if (!blob) { setBusy(false); setError("No pudimos capturar la foto. Vuelve a intentar."); return; }
      onCapture(new File([blob], side === "salida" ? "evidencia-salida.jpg" : `identificacion-${side}.jpg`, { type: "image/jpeg" }));
      onClose();
    }, "image/jpeg", 0.9);
  }

  return <dialog ref={dialog} aria-labelledby={titleId}
    onCancel={event => { event.preventDefault(); onClose(); }}
    className="fixed inset-0 m-auto max-h-[95dvh] w-[96vw] max-w-3xl overflow-auto rounded-xl border border-gray-600 bg-gray-950 p-4 text-white backdrop:bg-black/80">
    <div className="flex items-center justify-between gap-3">
      <h2 id={titleId} className="text-lg font-semibold">Cámara · {side === "frente" ? "Frente" : side === "reverso" ? "Reverso" : "Salida"}</h2>
      <button type="button" autoFocus onClick={onClose} className="min-h-12 rounded-lg border border-gray-500 px-4">Cerrar cámara</button>
    </div>
    <p className="mt-3 text-sm text-gray-300">{side === "salida" ? "Encuadra la evidencia de salida y captura la foto con buena luz." : `Coloca el ${side} de la identificación frente a la cámara, con buena luz y sin reflejos.`}</p>
    {cameras.length > 1 && <label className="mt-3 block text-sm">Cámara
      <select value={deviceId || activeDeviceId} disabled={busy} onChange={event => { setReady(false); setError(""); setDeviceId(event.target.value); }}
        className="mt-1 min-h-12 w-full rounded-lg border border-gray-600 bg-gray-800 px-3">
        {cameras.map((device, index) => <option key={device.deviceId} value={device.deviceId}>{device.label || `Cámara ${index + 1}`}</option>)}
      </select>
    </label>}
    <video ref={video} autoPlay muted playsInline aria-label={side === "salida" ? "Cámara en vivo de la salida" : `Cámara en vivo del ${side}`} className="mt-3 max-h-[60dvh] w-full rounded-lg bg-black object-contain" />
    {error ? <div className="mt-3"><p role="alert" className="text-amber-200">{error}</p>
      <button type="button" onClick={() => { setReady(false); setError(""); setAttempt(value => value + 1); }} className="mt-2 min-h-12 rounded-lg border border-gray-500 px-4">Reintentar cámara</button>
    </div> : !ready && <p role="status" className="mt-3 text-sm text-gray-300">Abriendo cámara…</p>}
    <button type="button" disabled={!ready || busy} onClick={capture} className="mt-4 min-h-12 w-full rounded-lg bg-blue-600 px-4 py-3 font-semibold disabled:opacity-40">{busy ? "Capturando…" : `Capturar ${side}`}</button>
    <p className="mt-3 text-xs text-gray-400">La foto quedará en la vista previa. {side === "salida" ? "Se enviará al confirmar la salida." : "Se enviará al guardar ambas fotos de la identificación."}</p>
  </dialog>;
}
