import type { PointerEvent as ReactPointerEvent } from "react";
import { useEffect, useMemo, useRef, useState } from "react";

import { forceCenter, forceCollide, forceLink, forceManyBody, forceSimulation } from "d3-force";
import type { SimulationNodeDatum } from "d3-force";

import { Button } from "@/components/ui/button";
import { NODE_TYPE_COLORS, type GraphNode, type GraphRelation } from "./types";
import { useZoomPan, type Point } from "./useZoomPan";

// Visualización del grafo (doc 06 §2 `subgraph`, Sprint 10): layout de fuerzas
// con d3-force solo para la física (el render lo controla React vía SVG).
//
// doc 13 §5.1: en la primera carga el layout se resuelve de una sola pasada
// síncrona (como desde Sprint 10). Cuando llegan datos nuevos y ya había un
// layout en pantalla (re-fetch tras `graph.updated`), el reacomodo se anima
// unos frames desde las posiciones actuales y se detiene solo al estabilizarse
// — nunca queda una simulación corriendo en reposo. Los nodos que el usuario
// arrastró quedan fijados (`fx`/`fy`) para que la animación no se los mueva.
// `prefers-reduced-motion` fuerza la pasada síncrona.
//
// Zoom/pan (mejora de interfaz posterior): manual sobre el `viewBox` fijo, sin
// traer `d3-zoom`/`d3-selection` — mismo criterio que el arrastre de nodos.
// Vive en `useZoomPan`, compartido con el mapa de comunidades (doc 13 §13.5).
const WIDTH = 800;
const HEIGHT = 520;
const TICKS = 300;
const TICKS_PER_FRAME = 3;

function prefersReducedMotion(): boolean {
  return (
    typeof window !== "undefined" &&
    typeof window.matchMedia === "function" &&
    window.matchMedia("(prefers-reduced-motion: reduce)").matches
  );
}

interface SimNode extends SimulationNodeDatum {
  id: string;
}

export function GraphCanvas({
  nodes,
  relations,
  selectedId,
  onSelect,
  highlightNodeIds,
  highlightRelationIds,
  endpointIds,
}: {
  nodes: GraphNode[];
  relations: GraphRelation[];
  selectedId: string | null;
  onSelect: (nodeId: string) => void;
  // doc 13 §5.2: resaltado de un camino (`GET /v1/graph/path`). Con un set no
  // vacío, lo que no está en él se atenúa.
  highlightNodeIds?: ReadonlySet<string>;
  highlightRelationIds?: ReadonlySet<string>;
  // Nodos elegidos como extremos mientras se está armando el camino.
  endpointIds?: readonly string[];
}) {
  const [positions, setPositions] = useState<Record<string, Point>>({});
  const positionsRef = useRef(positions);
  positionsRef.current = positions;
  const svgRef = useRef<SVGSVGElement>(null);
  const draggingId = useRef<string | null>(null);
  // Posiciones de los nodos que el usuario arrastró a mano: se fijan (`fx`/`fy`)
  // al reanimar el layout con datos nuevos (doc 13 §5.1) para no moverlos.
  const pinnedRef = useRef<Record<string, Point>>({});

  const highlightActive = highlightNodeIds !== undefined && highlightNodeIds.size > 0;

  const degree = useMemo(() => {
    const counts = new Map<string, number>();
    for (const rel of relations) {
      counts.set(rel.source_id, (counts.get(rel.source_id) ?? 0) + 1);
      counts.set(rel.target_id, (counts.get(rel.target_id) ?? 0) + 1);
    }
    return counts;
  }, [relations]);

  useEffect(() => {
    if (nodes.length === 0) {
      setPositions({});
      return;
    }
    // Conserva la posición si el nodo ya estaba (re-fetch tras una corrección):
    // evita que el layout entero salte cuando solo cambió un campo.
    const previous = positionsRef.current;
    const pinned = pinnedRef.current;
    const simNodes: SimNode[] = nodes.map((node) => {
      const base: SimNode = { id: node.id, ...previous[node.id] };
      const pin = pinned[node.id];
      if (pin) {
        base.fx = pin.x;
        base.fy = pin.y;
      }
      return base;
    });
    const nodeIds = new Set(nodes.map((node) => node.id));
    const simLinks = relations
      .filter((rel) => nodeIds.has(rel.source_id) && nodeIds.has(rel.target_id))
      .map((rel) => ({ source: rel.source_id, target: rel.target_id }));

    const simulation = forceSimulation<SimNode>(simNodes)
      .force("charge", forceManyBody().strength(-260))
      .force(
        "link",
        forceLink<SimNode, { source: string; target: string }>(simLinks)
          .id((node) => node.id)
          .distance(100),
      )
      .force("center", forceCenter(WIDTH / 2, HEIGHT / 2))
      .force("collide", forceCollide(32))
      .stop();

    const flush = () => {
      const next: Record<string, Point> = {};
      for (const simNode of simNodes) {
        next[simNode.id] = { x: simNode.x ?? WIDTH / 2, y: simNode.y ?? HEIGHT / 2 };
      }
      setPositions(next);
    };

    // Anima solo si ya había un layout en pantalla para animar desde él
    // (doc 13 §5.1). Primera carga o `prefers-reduced-motion` → pasada síncrona.
    const hadLayout = nodes.some((node) => previous[node.id] !== undefined);
    if (!hadLayout || prefersReducedMotion()) {
      for (let i = 0; i < TICKS; i += 1) simulation.tick();
      flush();
      return;
    }

    simulation.alpha(0.6).alphaDecay(0.05);
    let raf = 0;
    const step = () => {
      for (let i = 0; i < TICKS_PER_FRAME; i += 1) simulation.tick();
      flush();
      if (simulation.alpha() > simulation.alphaMin()) {
        raf = requestAnimationFrame(step);
      }
    };
    raf = requestAnimationFrame(step);
    return () => {
      cancelAnimationFrame(raf);
      simulation.stop();
    };
  }, [nodes, relations]);

  const { transform, resetTransform, toWorldPoint, startPan, movePan, endPan } = useZoomPan(
    svgRef,
    WIDTH,
    HEIGHT,
    nodes.length > 0,
  );

  function handleNodePointerDown(nodeId: string) {
    return (event: ReactPointerEvent<SVGCircleElement>) => {
      draggingId.current = nodeId;
      event.currentTarget.setPointerCapture(event.pointerId);
    };
  }

  function handleBackgroundPointerDown(event: ReactPointerEvent<SVGRectElement>) {
    startPan(event);
  }

  function handleSvgPointerMove(event: ReactPointerEvent<SVGSVGElement>) {
    if (draggingId.current !== null) {
      const point = toWorldPoint(event.clientX, event.clientY);
      if (point) {
        const id = draggingId.current;
        pinnedRef.current[id] = point;
        setPositions((current) => ({ ...current, [id]: point }));
      }
      return;
    }
    movePan(event);
  }

  function handleSvgPointerUp() {
    draggingId.current = null;
    endPan();
  }

  if (nodes.length === 0) {
    return (
      <div className="text-muted-foreground border-border flex h-[520px] w-full items-center justify-center rounded-lg border text-sm">
        Sin nodos para dibujar.
      </div>
    );
  }

  return (
    <div className="relative">
      <svg
        ref={svgRef}
        viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
        className="border-border bg-card h-[520px] w-full touch-none rounded-lg border"
        onPointerMove={handleSvgPointerMove}
        onPointerUp={handleSvgPointerUp}
        onPointerLeave={handleSvgPointerUp}
        role="img"
        aria-label="Visualización del grafo de conocimiento"
      >
        <rect
          x={0}
          y={0}
          width={WIDTH}
          height={HEIGHT}
          fill="transparent"
          onPointerDown={handleBackgroundPointerDown}
          className="cursor-grab active:cursor-grabbing"
        />
        <g transform={`translate(${transform.x}, ${transform.y}) scale(${transform.k})`}>
          <g>
            {relations.map((rel) => {
              const from = positions[rel.source_id];
              const to = positions[rel.target_id];
              if (!from || !to) return null;
              const onPath = highlightRelationIds?.has(rel.id) ?? false;
              return (
                <line
                  key={rel.id}
                  x1={from.x}
                  y1={from.y}
                  x2={to.x}
                  y2={to.y}
                  stroke={onPath ? "var(--primary)" : "var(--border)"}
                  strokeWidth={onPath ? 2.5 : 1}
                  opacity={highlightActive && !onPath ? 0.12 : 1}
                />
              );
            })}
          </g>
          <g>
            {nodes.map((node) => {
              const point = positions[node.id];
              if (!point) return null;
              const radius = 10 + Math.min(degree.get(node.id) ?? 0, 8) * 1.5;
              const isSelected = node.id === selectedId;
              const onPath = highlightNodeIds?.has(node.id) ?? false;
              const isEndpoint = endpointIds?.includes(node.id) ?? false;
              return (
                <g
                  key={node.id}
                  transform={`translate(${point.x}, ${point.y})`}
                  onClick={() => onSelect(node.id)}
                  role="button"
                  aria-label={node.canonical_name}
                  tabIndex={0}
                  onKeyDown={(event) => {
                    if (event.key === "Enter" || event.key === " ") onSelect(node.id);
                  }}
                  className="cursor-pointer"
                  opacity={highlightActive && !onPath ? 0.2 : 1}
                >
                  {isEndpoint && (
                    <circle
                      r={radius + 4}
                      fill="none"
                      stroke="var(--primary)"
                      strokeWidth={1.5}
                      strokeDasharray="3 2"
                    />
                  )}
                  <circle
                    r={radius}
                    fill={NODE_TYPE_COLORS[node.node_type]}
                    stroke={
                      isSelected
                        ? "var(--foreground)"
                        : node.locked
                          ? "var(--primary)"
                          : "var(--border)"
                    }
                    strokeWidth={isSelected ? 3 : node.locked ? 2 : 1}
                    onPointerDown={handleNodePointerDown(node.id)}
                  />
                  <text
                    y={radius + 14}
                    textAnchor="middle"
                    fontSize={11}
                    fill="var(--foreground)"
                    className="pointer-events-none select-none"
                  >
                    {node.canonical_name}
                  </text>
                </g>
              );
            })}
          </g>
        </g>
      </svg>
      <Button
        type="button"
        size="sm"
        variant="outline"
        className="bg-card/80 absolute top-2 right-2 backdrop-blur-sm"
        onClick={resetTransform}
      >
        Restablecer vista
      </Button>
    </div>
  );
}
