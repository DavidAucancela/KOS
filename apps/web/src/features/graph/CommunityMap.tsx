import { useEffect, useMemo, useRef, useState } from "react";

import { forceCenter, forceCollide, forceLink, forceManyBody, forceSimulation } from "d3-force";
import type { SimulationLinkDatum, SimulationNodeDatum } from "d3-force";

import { Button } from "@/components/ui/button";
import {
  communityColor,
  communityLabel,
  type GraphCommunity,
  type GraphCommunityLink,
} from "./types";
import { useZoomPan, type Point } from "./useZoomPan";

// Mapa de comunidades (doc 13 §13.5): un círculo por grupo, con área según su
// tamaño, y una línea por cada enlace entre grupos que devuelve la API. Mismo
// criterio que `GraphCanvas` (doc 13 §5.3): `d3-force` solo para la física y
// SVG de React para el render. Son pocas decenas de círculos, así que el layout
// se resuelve en una sola pasada síncrona y no queda ninguna simulación viva.
const WIDTH = 800;
const HEIGHT = 520;
const TICKS = 300;
const LABEL_MAX_CHARS = 32;

interface SimNode extends SimulationNodeDatum {
  id: string;
  radius: number;
}

function radiusFor(size: number): number {
  return 10 + Math.sqrt(size) * 2.2;
}

function truncate(text: string, max: number): string {
  return text.length > max ? `${text.slice(0, max - 1)}…` : text;
}

export function CommunityMap({
  communities,
  links,
  highlightedId,
  onHover,
  onOpen,
}: {
  communities: GraphCommunity[];
  links: GraphCommunityLink[];
  // Grupo bajo el cursor o con foco: se marca y el resto de enlaces se atenúa.
  highlightedId: string | null;
  onHover: (communityId: string | null) => void;
  onOpen: (communityId: string) => void;
}) {
  const [positions, setPositions] = useState<Record<string, Point>>({});
  const svgRef = useRef<SVGSVGElement>(null);
  const { transform, resetTransform, startPan, movePan, endPan } = useZoomPan(
    svgRef,
    WIDTH,
    HEIGHT,
    communities.length > 0,
  );

  const maxWeight = useMemo(() => Math.max(1, ...links.map((link) => link.weight)), [links]);

  useEffect(() => {
    if (communities.length === 0) {
      setPositions({});
      return;
    }
    const simNodes: SimNode[] = communities.map((community) => ({
      id: community.id,
      radius: radiusFor(community.size),
    }));
    const byId = new Map(simNodes.map((node) => [node.id, node]));
    const simLinks = links
      .filter((link) => byId.has(link.source_id) && byId.has(link.target_id))
      .map((link) => ({ source: link.source_id, target: link.target_id }));

    const simulation = forceSimulation<SimNode>(simNodes)
      .force("charge", forceManyBody<SimNode>().strength(-220))
      .force(
        "link",
        forceLink<SimNode, SimulationLinkDatum<SimNode>>(simLinks)
          .id((node) => node.id)
          .distance((link) => {
            const source = link.source as SimNode;
            const target = link.target as SimNode;
            return source.radius + target.radius + 40;
          })
          .strength(0.3),
      )
      .force("center", forceCenter(WIDTH / 2, HEIGHT / 2))
      .force(
        "collide",
        forceCollide<SimNode>((node) => node.radius + 18),
      )
      .stop();
    for (let i = 0; i < TICKS; i += 1) simulation.tick();

    const next: Record<string, Point> = {};
    for (const simNode of simNodes) {
      next[simNode.id] = { x: simNode.x ?? WIDTH / 2, y: simNode.y ?? HEIGHT / 2 };
    }
    setPositions(next);
  }, [communities, links]);

  if (communities.length === 0) {
    return (
      <div className="text-muted-foreground border-border flex h-[520px] w-full items-center justify-center rounded-lg border text-sm">
        Sin grupos para dibujar.
      </div>
    );
  }

  return (
    <div className="relative">
      <svg
        ref={svgRef}
        viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
        className="border-border bg-card h-[520px] w-full touch-none rounded-lg border"
        onPointerMove={(event) => movePan(event)}
        onPointerUp={endPan}
        onPointerLeave={endPan}
        role="img"
        aria-label="Mapa de comunidades del grafo"
      >
        <rect
          x={0}
          y={0}
          width={WIDTH}
          height={HEIGHT}
          fill="transparent"
          onPointerDown={startPan}
          className="cursor-grab active:cursor-grabbing"
        />
        <g transform={`translate(${transform.x}, ${transform.y}) scale(${transform.k})`}>
          <g>
            {links.map((link) => {
              const from = positions[link.source_id];
              const to = positions[link.target_id];
              if (!from || !to) return null;
              const touchesHighlight =
                highlightedId === link.source_id || highlightedId === link.target_id;
              return (
                <line
                  key={`${link.source_id}-${link.target_id}`}
                  data-testid="community-link"
                  x1={from.x}
                  y1={from.y}
                  x2={to.x}
                  y2={to.y}
                  stroke={touchesHighlight ? "var(--primary)" : "var(--border)"}
                  strokeWidth={1 + (link.weight / maxWeight) * 6}
                  opacity={highlightedId !== null && !touchesHighlight ? 0.25 : 0.8}
                />
              );
            })}
          </g>
          <g>
            {communities.map((community, index) => {
              const point = positions[community.id];
              if (!point) return null;
              const radius = radiusFor(community.size);
              const label = communityLabel(community, 2);
              const isHighlighted = community.id === highlightedId;
              return (
                <g
                  key={community.id}
                  transform={`translate(${point.x}, ${point.y})`}
                  onClick={() => onOpen(community.id)}
                  onPointerEnter={() => onHover(community.id)}
                  onFocus={() => onHover(community.id)}
                  role="button"
                  aria-label={`Grupo de ${community.size} nodos: ${communityLabel(community)}`}
                  tabIndex={0}
                  onKeyDown={(event) => {
                    if (event.key === "Enter" || event.key === " ") onOpen(community.id);
                  }}
                  className="cursor-pointer"
                >
                  <circle
                    r={radius}
                    fill={communityColor(index)}
                    fillOpacity={0.85}
                    stroke={isHighlighted ? "var(--foreground)" : "var(--border)"}
                    strokeWidth={isHighlighted ? 3 : 1}
                  />
                  <text
                    textAnchor="middle"
                    dominantBaseline="central"
                    fontSize={Math.min(14, 8 + radius / 8)}
                    fontWeight={600}
                    fill="#111827"
                    className="pointer-events-none select-none"
                  >
                    {community.size}
                  </text>
                  <text
                    y={radius + 13}
                    textAnchor="middle"
                    fontSize={11}
                    fill="var(--foreground)"
                    className="pointer-events-none select-none"
                  >
                    {truncate(label, LABEL_MAX_CHARS)}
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
