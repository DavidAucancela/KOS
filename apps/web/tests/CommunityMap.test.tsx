import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { CommunityMap } from "../src/features/graph/CommunityMap";
import type { GraphCommunity, GraphNode } from "../src/features/graph/types";

function node(id: string, name: string): GraphNode {
  return {
    id,
    node_type: "Technology",
    canonical_name: name.toLowerCase(),
    name,
    aliases: [],
    confidence: 0.8,
    sources: [],
    extracted_by: "parser@v1",
    locked: false,
    created_at: null,
    updated_at: null,
    prune_candidate: false,
  };
}

function community(id: string, size: number, names: string[]): GraphCommunity {
  return {
    id,
    size,
    top_nodes: names.map((name, i) => node(`${id}-${i}`, name)),
    type_counts: { Technology: size },
  };
}

const communities = [
  community("a0", 40, ["Django", "React", "Angular"]),
  community("b0", 12, ["Docker", "Python"]),
];
const links = [{ source_id: "a0", target_id: "b0", weight: 7 }];

afterEach(() => {
  cleanup();
});

describe("CommunityMap", () => {
  it("muestra un mensaje si no hay grupos", () => {
    render(
      <CommunityMap
        communities={[]}
        links={[]}
        highlightedId={null}
        onHover={vi.fn()}
        onOpen={vi.fn()}
      />,
    );
    expect(screen.getByText("Sin grupos para dibujar.")).toBeInTheDocument();
  });

  it("dibuja un círculo por grupo con su tamaño y nombre, y una línea por enlace", () => {
    render(
      <CommunityMap
        communities={communities}
        links={links}
        highlightedId={null}
        onHover={vi.fn()}
        onOpen={vi.fn()}
      />,
    );
    expect(
      screen.getByRole("button", { name: /Grupo de 40 nodos: Django, React, Angular/ }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /Grupo de 12 nodos: Docker, Python/ }),
    ).toBeInTheDocument();
    expect(screen.getByText("Django, React")).toBeInTheDocument();
    expect(screen.getAllByTestId("community-link")).toHaveLength(1);
  });

  it("pasar el cursor avisa el grupo y el clic o Enter lo abre", () => {
    const onHover = vi.fn();
    const onOpen = vi.fn();
    render(
      <CommunityMap
        communities={communities}
        links={links}
        highlightedId={null}
        onHover={onHover}
        onOpen={onOpen}
      />,
    );
    const group = screen.getByRole("button", { name: /Grupo de 12 nodos/ });
    fireEvent.pointerEnter(group);
    expect(onHover).toHaveBeenCalledWith("b0");
    fireEvent.click(group);
    expect(onOpen).toHaveBeenCalledWith("b0");
    fireEvent.keyDown(screen.getByRole("button", { name: /Grupo de 40 nodos/ }), { key: "Enter" });
    expect(onOpen).toHaveBeenCalledWith("a0");
  });
});
