import json
from pathlib import Path

import _templates

REGLAS = Path(__file__).parent / "rules" / "formatos_obligatorios_v1.json"


def cargar_reglas() -> dict:
    return json.loads(REGLAS.read_text(encoding="utf-8"))


def comprobar(asignaciones: list[dict], base_marcadores: Path,
              contexto: list[dict] | None = None) -> None:

    reglas = cargar_reglas()

    for a in asignaciones:
        aseguradora = a["insurer"]

        if aseguradora not in reglas or aseguradora == "version":
            continue
        perfil = reglas[aseguradora]
        obligatorios = {alias for lista in perfil.values() for alias in lista}
        receta = _templates.ruta_de_marcadores(base_marcadores, aseguradora, a["template"])
        alias = _templates.nombre_corto(receta)
        if alias not in obligatorios and a.get("pedido_explicito") is not True:
            raise ValueError(
                f"{a['id']}: {aseguradora}/{alias} solo se genera a pedido explícito. "
                "Declara el formato con --adicional al crear el manifiesto.")
