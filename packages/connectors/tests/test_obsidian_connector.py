from pathlib import Path

import pytest

from kos_connectors.base import Connector
from kos_connectors.obsidian import ObsidianConnector


def _refs_por_id(connector: ObsidianConnector) -> dict[str, str]:
    return {ref.source_id: ref.content_hash for ref in connector.discover()}


def test_discover_encuentra_las_notas_e_ignora_ocultos(mini_vault: Path) -> None:
    connector = ObsidianConnector(mini_vault)
    refs = _refs_por_id(connector)
    assert set(refs) == {
        "Docker.md",
        "FastAPI.md",
        "Ideas sueltas.md",
        "proyectos/Proyecto KOS.md",
    }
    assert all("\\" not in source_id for source_id in refs)  # rutas POSIX


def test_discover_hashes_estables(mini_vault: Path) -> None:
    connector = ObsidianConnector(mini_vault)
    assert _refs_por_id(connector) == _refs_por_id(connector)


def test_fetch_nota_con_frontmatter_completo(mini_vault: Path) -> None:
    connector = ObsidianConnector(mini_vault)
    ref = next(r for r in connector.discover() if r.source_id == "FastAPI.md")
    raw = connector.fetch(ref)

    assert raw.connector == "obsidian"
    assert raw.mime_type == "text/markdown"
    assert isinstance(raw.content, str)
    assert raw.content.startswith("---\n")  # contenido íntegro, con frontmatter

    meta = raw.source_metadata
    assert meta["frontmatter"]["title"] == "FastAPI"
    assert meta["frontmatter"]["author"] == "David"
    assert meta["tags"] == ["python", "frameworks", "backend"]
    assert meta["links"] == ["Proyecto KOS", "Docker"]
    assert meta["path"] == "FastAPI.md"
    assert meta["content_hash"] == ref.content_hash


def test_fetch_tags_de_frontmatter_string_y_cuerpo(mini_vault: Path) -> None:
    connector = ObsidianConnector(mini_vault)
    ref = next(r for r in connector.discover() if r.source_id == "Docker.md")
    raw = connector.fetch(ref)
    assert raw.source_metadata["tags"] == ["contenedores", "infraestructura", "devops"]
    assert raw.source_metadata["links"] == ["FastAPI", "Docker"]


def test_fetch_nota_sin_frontmatter(mini_vault: Path) -> None:
    connector = ObsidianConnector(mini_vault)
    ref = next(r for r in connector.discover() if r.source_id == "Ideas sueltas.md")
    raw = connector.fetch(ref)
    assert raw.source_metadata["frontmatter"] == {}
    assert raw.source_metadata["tags"] == ["ideas"]
    assert raw.source_metadata["links"] == ["Proyecto KOS"]


def test_vault_sin_configurar_da_error_claro() -> None:
    connector = ObsidianConnector(vault_path="")
    with pytest.raises(ValueError, match="OBSIDIAN_VAULT_PATH"):
        list(connector.discover())


def test_vault_inexistente(tmp_path: Path) -> None:
    connector = ObsidianConnector(tmp_path / "no-existe")
    with pytest.raises(FileNotFoundError):
        list(connector.discover())


def test_watch_devuelve_iterador_vacio(mini_vault: Path) -> None:
    connector = ObsidianConnector(mini_vault)
    assert list(connector.watch()) == []


def test_cumple_el_protocolo_connector(mini_vault: Path) -> None:
    assert isinstance(ObsidianConnector(mini_vault), Connector)


def test_fetch_traduce_tipo_del_frontmatter_a_declared_kind(tmp_path: Path) -> None:
    # doc 16 §3.2a: el núcleo lee `declared_kind`, nunca el frontmatter de Obsidian.
    (tmp_path / "Reunion.md").write_text("---\ntipo: transcripción\n---\nHola.\n", encoding="utf-8")
    (tmp_path / "Libre.md").write_text("Sin frontmatter.\n", encoding="utf-8")
    connector = ObsidianConnector(tmp_path)
    metas = {ref.source_id: connector.fetch(ref).source_metadata for ref in connector.discover()}
    assert metas["Reunion.md"]["declared_kind"] == "transcripción"
    assert metas["Libre.md"]["declared_kind"] is None


def test_plantilla_no_se_declara_como_tipo_de_nota(tmp_path: Path) -> None:
    (tmp_path / "Base.md").write_text("---\ntipo: plantilla\n---\n# Título\n", encoding="utf-8")
    connector = ObsidianConnector(tmp_path)
    [ref] = list(connector.discover())
    meta = connector.fetch(ref).source_metadata
    assert meta["doc_type"] == "template"
    assert meta["declared_kind"] is None


def test_nota_sin_descargar_de_icloud_se_marca_no_disponible(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Hallazgo del 2026-10-06: un archivo `dataless` se leía como texto vacío.
    from kos_connectors.base import SourceUnavailableError
    from kos_connectors.obsidian import connector as connector_module

    (tmp_path / "Nube.md").write_text("contenido real", encoding="utf-8")
    (tmp_path / "Local.md").write_text("contenido local", encoding="utf-8")
    monkeypatch.setattr(connector_module, "_is_dataless", lambda path: path.name == "Nube.md")
    connector = ObsidianConnector(tmp_path)

    refs = {ref.source_id: ref for ref in connector.discover()}
    assert refs["Nube.md"].available is False
    assert refs["Local.md"].available is True
    with pytest.raises(SourceUnavailableError):
        connector.fetch(refs["Nube.md"])


def test_is_dataless_lee_el_flag_de_macos(tmp_path: Path) -> None:
    from kos_connectors.obsidian.connector import _is_dataless

    nota = tmp_path / "Local.md"
    nota.write_text("texto", encoding="utf-8")
    assert _is_dataless(nota) is False
