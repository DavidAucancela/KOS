"""Regenera `docs/eval/recomendaciones.md` desde `GET /v1/recommendations` real
(Sprint 26, doc 11 §10, doc 08 Sprint 26).

Registro manual de la ventana de uso real que arranca al cerrar la
construcción de v1.0: no es infraestructura de medición nueva (doc 11 §10 lo
dice explícito), solo un snapshot legible de lo que ya existe en Postgres —
mismo espíritu que `scripts/run_eval.py` para búsqueda, pero sobre datos
reales generados por el propio Recomendador en vez de un set de preguntas
fijo.

Criterio de "útil" (doc 16 §3.5): solo `accepted`. Las descartadas dan la tasa
de ruido; las `pending` se reportan aparte, como "sin revisar".

Requisitos: `make up`, API corriendo (`make dev-api` o equivalente).

Uso: `uv run python scripts/recommendations_report.py`
Variable opcional: `KOS_API_URL` (default `http://localhost:8000`) — útil si
la API corre en otro puerto (ej. varios proyectos compitiendo por el 8000
en la misma máquina).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import httpx

REPO_ROOT = Path(__file__).resolve().parent.parent
OUTPUT_PATH = REPO_ROOT / "docs" / "eval" / "recomendaciones.md"
API_BASE_URL = os.environ.get("KOS_API_URL", "http://localhost:8000")
API_URL = f"{API_BASE_URL}/v1/recommendations"


@dataclass
class Recommendation:
    recommendation_id: str
    type: str
    title: str
    status: str
    created_at: datetime
    resolved_at: datetime | None


def _parse(item: dict[str, object]) -> Recommendation | None:
    """`None` si el ítem no trae los campos mínimos o `created_at` no es una
    fecha ISO válida — se salta esa fila en vez de tirar abajo todo el
    reporte (doc 11 §10: esto es un snapshot de lectura, no debe romper si
    un dato puntual viene raro)."""
    try:
        return Recommendation(
            recommendation_id=str(item["recommendation_id"]),
            type=str(item["type"]),
            title=str(item["title"]),
            status=str(item["status"]),
            created_at=datetime.fromisoformat(str(item["created_at"])),
            resolved_at=(
                datetime.fromisoformat(str(item["resolved_at"]))
                if item.get("resolved_at")
                else None
            ),
        )
    except (KeyError, ValueError) as exc:
        print(f"advertencia: se salta un ítem con forma inesperada ({exc}): {item!r}")
        return None


def _fetch_all() -> list[Recommendation]:
    items: list[Recommendation] = []
    cursor: str | None = None
    with httpx.Client(timeout=10.0) as client:
        while True:
            params = {"limit": 100} | ({"cursor": cursor} if cursor else {})
            try:
                response = client.get(API_URL, params=params)
                response.raise_for_status()
                body = response.json()
            except httpx.HTTPError as exc:
                raise SystemExit(
                    f"no se pudo consultar {API_URL} ({exc}) — ¿está la API corriendo? "
                    "(`make dev-api` o equivalente; KOS_API_URL para otro puerto/host)"
                ) from exc
            if not isinstance(body, dict) or "items" not in body:
                raise SystemExit(
                    f"respuesta inesperada de {API_URL}: falta 'items' en el body ({body!r})"
                )
            items.extend(parsed for item in body["items"] if (parsed := _parse(item)) is not None)
            cursor = body.get("next_cursor")
            if cursor is None:
                break
    return items


def _is_useful(rec: Recommendation) -> bool | None:
    """`True` si se aceptó, `False` si se descartó, `None` si no se decidió
    (`pending`) o quedó fuera del criterio (`expired`/`superseded`)."""
    if rec.status == "accepted":
        return True
    if rec.status == "dismissed":
        return False
    return None


def _render(recs: list[Recommendation], *, now: datetime) -> str:
    accepted = sum(1 for r in recs if r.status == "accepted")
    dismissed = sum(1 for r in recs if r.status == "dismissed")
    pending = sum(1 for r in recs if r.status == "pending")
    decided = accepted + dismissed
    noise = f"{dismissed / decided:.0%}" if decided else "—"
    lines = [
        "# Registro de recomendaciones reales — ventana de uso (v1.0)",
        "",
        f"**Generado por:** `scripts/recommendations_report.py` · **{now:%Y-%m-%d %H:%M} UTC**",
        "",
        "Criterio de éxito de v1.0 (doc 07, doc 16 §3.5): ≥1 recomendación útil por semana "
        "durante un mes de uso real. Útil = `accepted`, y nada más. Este archivo se regenera "
        "corriendo el script — no editar a mano.",
        "",
        f"**Total: {len(recs)} · útiles (aceptadas): {accepted} · tasa de ruido "
        f"(descartadas/decididas): {noise} · sin revisar: {pending}**",
        "",
        "| Creada | Tipo | Título | Estado | Resuelta | Útil |",
        "|---|---|---|---|---|---|",
    ]
    for rec in sorted(recs, key=lambda r: r.created_at, reverse=True):
        verdict = _is_useful(rec)
        useful_label = "✅" if verdict is True else "❌" if verdict is False else "⏳"
        resolved = f"{rec.resolved_at:%Y-%m-%d}" if rec.resolved_at else "—"
        lines.append(
            f"| {rec.created_at:%Y-%m-%d} | {rec.type} | {rec.title} | {rec.status} "
            f"| {resolved} | {useful_label} |"
        )
    lines.append("")
    return "\n".join(lines)


def main() -> None:
    recs = _fetch_all()
    now = datetime.now(UTC)
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_PATH.write_text(_render(recs, now=now), encoding="utf-8")
    print(f"{len(recs)} recomendaciones — escrito en {OUTPUT_PATH.relative_to(REPO_ROOT)}")


if __name__ == "__main__":
    main()
