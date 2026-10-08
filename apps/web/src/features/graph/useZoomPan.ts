import type { PointerEvent as ReactPointerEvent, RefObject } from "react";
import { useEffect, useRef, useState } from "react";

// Zoom/pan manual sobre un `viewBox` fijo (doc 13 §5.3: sin `d3-zoom`/
// `d3-selection`). Compartido por `GraphCanvas` y `CommunityMap` (doc 13 §13.5).
export const MIN_ZOOM = 0.3;
export const MAX_ZOOM = 3;

export interface Point {
  x: number;
  y: number;
}

export interface Transform {
  x: number;
  y: number;
  k: number;
}

export const IDENTITY_TRANSFORM: Transform = { x: 0, y: 0, k: 1 };

export function useZoomPan(
  svgRef: RefObject<SVGSVGElement | null>,
  width: number,
  height: number,
  // El `<svg>` no existe hasta que hay algo que dibujar: el listener de rueda se
  // ata cuando esto pasa a `true`.
  hasContent: boolean,
) {
  const [transform, setTransform] = useState<Transform>(IDENTITY_TRANSFORM);
  const panStart = useRef<{ x: number; y: number; tx: number; ty: number } | null>(null);

  // Listener nativo (no `onWheel` de React): React marca `wheel` como pasivo
  // por defecto en el listener raíz, así que `preventDefault()` en un
  // handler JSX no evita el scroll de la página — hace falta un listener
  // agregado a mano con `{ passive: false }`.
  useEffect(() => {
    const svg = svgRef.current;
    if (!svg) return;
    function onWheel(event: WheelEvent) {
      event.preventDefault();
      const rect = svg!.getBoundingClientRect();
      if (rect.width === 0 || rect.height === 0) return;
      const viewX = ((event.clientX - rect.left) / rect.width) * width;
      const viewY = ((event.clientY - rect.top) / rect.height) * height;
      setTransform((current) => {
        const factor = event.deltaY < 0 ? 1.1 : 1 / 1.1;
        const nextK = Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, current.k * factor));
        // Mantiene el punto bajo el cursor fijo mientras cambia el zoom.
        const nextX = viewX - ((viewX - current.x) / current.k) * nextK;
        const nextY = viewY - ((viewY - current.y) / current.k) * nextK;
        return { x: nextX, y: nextY, k: nextK };
      });
    }
    svg.addEventListener("wheel", onWheel, { passive: false });
    return () => svg.removeEventListener("wheel", onWheel);
  }, [svgRef, width, height, hasContent]);

  function toWorldPoint(clientX: number, clientY: number): Point | null {
    const svg = svgRef.current;
    if (!svg) return null;
    const rect = svg.getBoundingClientRect();
    if (rect.width === 0 || rect.height === 0) return null;
    const viewX = ((clientX - rect.left) / rect.width) * width;
    const viewY = ((clientY - rect.top) / rect.height) * height;
    return {
      x: (viewX - transform.x) / transform.k,
      y: (viewY - transform.y) / transform.k,
    };
  }

  function startPan(event: ReactPointerEvent<Element>) {
    panStart.current = {
      x: event.clientX,
      y: event.clientY,
      tx: transform.x,
      ty: transform.y,
    };
    event.currentTarget.setPointerCapture(event.pointerId);
  }

  // `true` si había un pan en curso y lo movió.
  function movePan(event: ReactPointerEvent<Element>): boolean {
    if (!panStart.current) return false;
    const svg = svgRef.current;
    if (!svg) return false;
    const rect = svg.getBoundingClientRect();
    if (rect.width === 0 || rect.height === 0) return false;
    const dx = ((event.clientX - panStart.current.x) / rect.width) * width;
    const dy = ((event.clientY - panStart.current.y) / rect.height) * height;
    const start = panStart.current;
    setTransform((current) => ({ ...current, x: start.tx + dx, y: start.ty + dy }));
    return true;
  }

  function endPan() {
    panStart.current = null;
  }

  return {
    transform,
    resetTransform: () => setTransform(IDENTITY_TRANSFORM),
    toWorldPoint,
    startPan,
    movePan,
    endPan,
  };
}
