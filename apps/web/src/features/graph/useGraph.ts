import { useCallback, useState } from "react";

import type {
  GraphCommunity,
  GraphCommunityLink,
  GraphNode,
  GraphPathOut,
  GraphRelation,
  NodeType,
  NodeWithNeighborhood,
  RelationType,
} from "./types";

export interface GraphPath {
  nodeIds: string[];
  relationIds: string[];
}

async function errorMessage(response: Response): Promise<string> {
  try {
    const body = (await response.json()) as { detail?: string };
    if (typeof body.detail === "string") return body.detail;
  } catch {
    // el body no era JSON (o no traía `detail`) — se usa el status.
  }
  return `HTTP ${response.status}`;
}

export interface CommunityMapData {
  communities: GraphCommunity[];
  links: GraphCommunityLink[];
  unclustered: number;
  computedAt: string | null;
}

export interface UseGraphResult {
  nodes: GraphNode[];
  relations: GraphRelation[];
  nodesLoading: boolean;
  nodesError: string | null;
  search: (nodeType: NodeType | null) => Promise<void>;

  // Vista por comunidades (doc 13 §13). `activeCommunityId` es el ancla del
  // grupo cuyos miembros están cargados en `nodes`/`relations`, o null si lo
  // que hay es el resultado de `search`.
  communityMap: CommunityMapData | null;
  communitiesLoading: boolean;
  communitiesError: string | null;
  loadCommunities: (refresh?: boolean) => Promise<void>;
  activeCommunityId: string | null;
  openCommunity: (communityId: string) => Promise<boolean>;

  selected: NodeWithNeighborhood | null;
  selectedLoading: boolean;
  selectedError: string | null;
  selectNode: (nodeId: string) => Promise<void>;

  path: GraphPath | null;
  pathLoading: boolean;
  pathError: string | null;
  findPath: (fromId: string, toId: string) => Promise<void>;
  clearPath: () => void;

  mutating: boolean;
  mutationError: string | null;
  correctNode: (
    nodeId: string,
    patch: { canonical_name?: string; node_type?: NodeType },
  ) => Promise<void>;
  correctRelation: (relationId: string, patch: { relation_type?: RelationType }) => Promise<void>;
  rejectRelation: (relationId: string) => Promise<void>;
}

// Pantalla de corrección del grafo (doc 06 §2, Sprint 9) contra /v1/graph/*
// (proxy de Vite → apps/api): tabla de búsqueda + vecindario + formularios de
// corrección, más la visualización (Sprint 10) sobre el mismo `nodes`/
// `relations` — el template `subgraph` trae ambos en una sola llamada.
export function useGraph(): UseGraphResult {
  const [nodes, setNodes] = useState<GraphNode[]>([]);
  const [relations, setRelations] = useState<GraphRelation[]>([]);
  const [nodesLoading, setNodesLoading] = useState(false);
  const [nodesError, setNodesError] = useState<string | null>(null);

  const [communityMap, setCommunityMap] = useState<CommunityMapData | null>(null);
  const [communitiesLoading, setCommunitiesLoading] = useState(false);
  const [communitiesError, setCommunitiesError] = useState<string | null>(null);
  const [activeCommunityId, setActiveCommunityId] = useState<string | null>(null);

  const [selected, setSelected] = useState<NodeWithNeighborhood | null>(null);
  const [selectedLoading, setSelectedLoading] = useState(false);
  const [selectedError, setSelectedError] = useState<string | null>(null);

  const [path, setPath] = useState<GraphPath | null>(null);
  const [pathLoading, setPathLoading] = useState(false);
  const [pathError, setPathError] = useState<string | null>(null);

  const [mutating, setMutating] = useState(false);
  const [mutationError, setMutationError] = useState<string | null>(null);

  const clearPath = useCallback(() => {
    setPath(null);
    setPathError(null);
  }, []);

  const findPath = useCallback(async (fromId: string, toId: string) => {
    setPathLoading(true);
    setPathError(null);
    try {
      const params = new URLSearchParams({ from_id: fromId, to_id: toId });
      const response = await fetch(`/v1/graph/path?${params.toString()}`);
      if (!response.ok) {
        setPath(null);
        setPathError(await errorMessage(response));
        return;
      }
      const body = (await response.json()) as GraphPathOut;
      setPath({
        nodeIds: body.nodes.map((n) => n.id),
        relationIds: body.relations.map((r) => r.id),
      });
    } catch (cause) {
      setPath(null);
      setPathError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setPathLoading(false);
    }
  }, []);

  const search = useCallback(async (nodeType: NodeType | null) => {
    setNodesLoading(true);
    setNodesError(null);
    try {
      const response = await fetch("/v1/graph/query", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          template: "subgraph",
          node_type: nodeType,
          limit: 20,
        }),
      });
      if (!response.ok) {
        setNodesError(await errorMessage(response));
        return;
      }
      const body = (await response.json()) as {
        nodes?: GraphNode[] | null;
        relations?: GraphRelation[] | null;
      };
      setNodes(body.nodes ?? []);
      setRelations(body.relations ?? []);
      setActiveCommunityId(null);
    } catch (cause) {
      setNodesError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setNodesLoading(false);
    }
  }, []);

  const loadCommunities = useCallback(async (refresh = false) => {
    setCommunitiesLoading(true);
    setCommunitiesError(null);
    try {
      const response = await fetch("/v1/graph/query", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ template: "communities", refresh }),
      });
      if (!response.ok) {
        setCommunitiesError(await errorMessage(response));
        return;
      }
      const body = (await response.json()) as {
        communities?: GraphCommunity[] | null;
        community_links?: GraphCommunityLink[] | null;
        unclustered?: number | null;
        computed_at?: string | null;
      };
      setCommunityMap({
        communities: body.communities ?? [],
        links: body.community_links ?? [],
        unclustered: body.unclustered ?? 0,
        computedAt: body.computed_at ?? null,
      });
    } catch (cause) {
      setCommunitiesError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setCommunitiesLoading(false);
    }
  }, []);

  // Carga los miembros del grupo en `nodes`/`relations`, que es lo que dibuja la
  // vista "Grafo" de siempre (doc 13 §13.5). Devuelve false si falló, para que
  // la página se quede en el mapa.
  const openCommunity = useCallback(async (communityId: string) => {
    setNodesLoading(true);
    setNodesError(null);
    try {
      const response = await fetch("/v1/graph/query", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ template: "community_members", node_id: communityId, limit: 200 }),
      });
      if (!response.ok) {
        setCommunitiesError(await errorMessage(response));
        return false;
      }
      const body = (await response.json()) as {
        nodes?: GraphNode[] | null;
        relations?: GraphRelation[] | null;
      };
      setNodes(body.nodes ?? []);
      setRelations(body.relations ?? []);
      setActiveCommunityId(communityId);
      setSelected(null);
      setPath(null);
      return true;
    } catch (cause) {
      setCommunitiesError(cause instanceof Error ? cause.message : String(cause));
      return false;
    } finally {
      setNodesLoading(false);
    }
  }, []);

  const selectNode = useCallback(async (nodeId: string) => {
    setSelectedLoading(true);
    setSelectedError(null);
    try {
      const response = await fetch(`/v1/graph/nodes/${encodeURIComponent(nodeId)}`);
      if (!response.ok) {
        setSelected(null);
        setSelectedError(await errorMessage(response));
        return;
      }
      setSelected((await response.json()) as NodeWithNeighborhood);
    } catch (cause) {
      setSelected(null);
      setSelectedError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setSelectedLoading(false);
    }
  }, []);

  const correctNode = useCallback(
    async (nodeId: string, patch: { canonical_name?: string; node_type?: NodeType }) => {
      setMutating(true);
      setMutationError(null);
      try {
        const response = await fetch(`/v1/graph/nodes/${encodeURIComponent(nodeId)}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(patch),
        });
        if (!response.ok) {
          setMutationError(await errorMessage(response));
          return;
        }
        await selectNode(nodeId);
      } catch (cause) {
        setMutationError(cause instanceof Error ? cause.message : String(cause));
      } finally {
        setMutating(false);
      }
    },
    [selectNode],
  );

  const correctRelation = useCallback(
    async (relationId: string, patch: { relation_type?: RelationType }) => {
      if (selected === null) return;
      setMutating(true);
      setMutationError(null);
      try {
        const response = await fetch(`/v1/graph/relations/${encodeURIComponent(relationId)}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(patch),
        });
        if (!response.ok) {
          setMutationError(await errorMessage(response));
          return;
        }
        await selectNode(selected.node.id);
      } catch (cause) {
        setMutationError(cause instanceof Error ? cause.message : String(cause));
      } finally {
        setMutating(false);
      }
    },
    [selected, selectNode],
  );

  const rejectRelation = useCallback(
    async (relationId: string) => {
      if (selected === null) return;
      setMutating(true);
      setMutationError(null);
      try {
        const response = await fetch(`/v1/graph/relations/${encodeURIComponent(relationId)}`, {
          method: "DELETE",
        });
        if (!response.ok && response.status !== 204) {
          setMutationError(await errorMessage(response));
          return;
        }
        await selectNode(selected.node.id);
      } catch (cause) {
        setMutationError(cause instanceof Error ? cause.message : String(cause));
      } finally {
        setMutating(false);
      }
    },
    [selected, selectNode],
  );

  return {
    nodes,
    relations,
    nodesLoading,
    nodesError,
    search,
    communityMap,
    communitiesLoading,
    communitiesError,
    loadCommunities,
    activeCommunityId,
    openCommunity,
    selected,
    selectedLoading,
    selectedError,
    selectNode,
    path,
    pathLoading,
    pathError,
    findPath,
    clearPath,
    mutating,
    mutationError,
    correctNode,
    correctRelation,
    rejectRelation,
  };
}
