import json
import re
from pathlib import Path

RE_MARCADOR = re.compile(r"\{\{([^}]+)\}\}")


def _leer(receta: str | Path) -> dict:
    p = Path(receta)
    if not p.is_file():
        raise FileNotFoundError(f"No existe el archivo de marcadores: {p}")
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"El JSON de marcadores no es valido ({p}): {exc}") from exc


def _ruta(opcion: str) -> str:
    opcion = opcion.strip()
    if opcion.startswith("x:"):
        opcion = opcion[2:].split("=", 1)[0]
    if opcion.startswith("pn:"):
        opcion = opcion[3:]
    return re.split(r"\[\d*\]", opcion)[0] if "[" in opcion else opcion


def grupos_de_plantilla(path: str | Path) -> list[tuple[str, ...]]:
    doc = _leer(path)

    grupos: list[tuple[str, ...]] = []
    vistos: set[tuple[str, ...]] = set()
    for marca in doc.get("marcas", []):
        if marca.get("tipo") == "bloque_xlsx":

            grupo = (marca.get("lista") or "", *marca.get("listas_adicionales", []))
            if grupo[0] and grupo not in vistos:
                vistos.add(grupo)
                grupos.append(grupo)
            continue
        if marca.get("tipo") == "casilla":

            campo = (marca.get("campo") or "").strip()
            if campo:
                grupo = tuple(_ruta(o) for o in campo.split("|") if _ruta(o))
                if grupo and grupo not in vistos:
                    vistos.add(grupo)
                    grupos.append(grupo)
            continue

        textos = [marca.get("texto", "") or ""] + [h for h in (marca.get("huecos") or []) if h]
        for texto in textos:
            for cuerpo in RE_MARCADOR.findall(texto):
                grupo = tuple(_ruta(o) for o in cuerpo.split("|") if _ruta(o))
                if grupo and grupo not in vistos:
                    vistos.add(grupo)
                    grupos.append(grupo)
    return grupos


def grupos_de_plantillas(paths) -> list[tuple[str, ...]]:
    grupos: list[tuple[str, ...]] = []
    vistos: set[tuple[str, ...]] = set()
    for path in paths:
        for grupo in grupos_de_plantilla(path):
            if grupo not in vistos:
                vistos.add(grupo)
                grupos.append(grupo)
    return grupos


def nombre_corto(receta: str | Path) -> str | None:
    return _leer(receta).get("nombre_corto")


def tipo_persona(datos: dict) -> str | None:
    def valor(campo):
        hoja = datos.get(campo)
        if isinstance(hoja, dict) and "candidates" in hoja:
            candidatos = hoja["candidates"]
            return candidatos[0].get("value") if len(candidatos) == 1 else None
        return hoja.get("value") if isinstance(hoja, dict) else hoja
    ruc = str(valor("tomador.ruc") or "")
    if re.fullmatch(r"\d{11}", ruc):
        if ruc.startswith("20"):
            return "persona_juridica"
        if ruc[:2] in ("10", "15", "16", "17"):
            return "persona_natural"
    tipo = str(valor("tomador.tipo_contribuyente") or "").upper()
    if "PERSONA NATURAL" in tipo:
        return "persona_natural"
    if "PERSONA JUR" in tipo:
        return "persona_juridica"
    return None


def comprobar_destinatario(receta: str | Path, scope: str, datos: dict) -> None:
    doc = _leer(receta)
    ambito = scope.split(":", 1)[0]
    if doc.get("ambitos") and ambito not in doc["ambitos"]:
        raise ValueError(f"{doc['nombre_corto']} no corresponde al ámbito {scope}: "
                         "cada conocimiento del cliente es del titular o integrante, y la consolidada del consorcio es conjunta")
    tipo = tipo_persona(datos)
    if doc.get("solo_para") and tipo and tipo != doc["solo_para"]:
        raise ValueError(f"{doc['nombre_corto']} es para {doc['solo_para']}, pero {scope} es {tipo}; "
                         "selecciona el formato de conocimiento correspondiente (PN/PJ)")


def valores_por_defecto(receta: str | Path) -> dict:
    return _leer(receta).get("valores_por_defecto") or {}


def archivo_plantilla(receta: str | Path) -> str:
    doc = _leer(receta)
    nombre = doc.get("salida") or doc.get("template")
    if not nombre:
        raise ValueError(f"La receta no declara ni `salida` ni `template`: {receta}")
    return nombre


def ruta_de_marcadores(base: str | Path, aseguradora: str, plantilla: str) -> Path:
    carpeta = Path(base) / aseguradora
    if not carpeta.is_dir():
        raise FileNotFoundError(f"No hay marcadores de la aseguradora {aseguradora!r}: {carpeta}")
    recetas = sorted(carpeta.glob("*.json"))
    tallo = Path(plantilla).stem.lower()

    por_alias = [f for f in recetas if (nombre_corto(f) or "").lower() == tallo]
    if len(por_alias) == 1:
        return por_alias[0]
    if len(por_alias) > 1:
        raise ValueError(
            f"{len(por_alias)} recetas de {aseguradora} declaran el mismo nombre_corto"
            f" {plantilla!r}: {', '.join(f.stem for f in por_alias)}. Un alias identifica"
            " una plantilla o no sirve de nada.")

    exactos = [f for f in recetas if f.stem.lower() == tallo]
    if len(exactos) == 1:
        return exactos[0]
    parciales = [f for f in recetas if tallo in f.stem.lower()]
    if len(parciales) == 1:
        return parciales[0]
    alias = ", ".join(sorted(a for a in (nombre_corto(f) for f in recetas) if a))
    disponibles = ", ".join(f.stem for f in recetas)
    raise ValueError(
        f"{'Ninguna' if not parciales else len(parciales)} plantilla de {aseguradora}"
        f" coincide con {plantilla!r}. Nombres cortos: {alias or 'ninguno'}."
        f" Archivos: {disponibles}")


ARCHIVO_HUELLAS = "_huellas.json"


def sha256_archivo(path: str | Path) -> str:
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for bloque in iter(lambda: f.read(1 << 20), b""):
            h.update(bloque)
    return h.hexdigest()


def huella_receta(recipe: dict) -> str:
    import hashlib
    relevante = {"template": recipe.get("template"), "salida": recipe.get("salida"),
                 "marcado": recipe.get("marcado"), "marcas": recipe.get("marcas", [])}
    if "parrafos_enteros" in recipe:
        relevante["parrafos_enteros"] = recipe["parrafos_enteros"]
    if "rayas_respuesta_vacias" in recipe:
        relevante["rayas_respuesta_vacias"] = recipe["rayas_respuesta_vacias"]
    if 'tablas_con_contexto_anterior' in recipe:
        relevante['tablas_con_contexto_anterior'] = recipe['tablas_con_contexto_anterior']
    if 'presentacion_xlsx' in recipe:
        relevante['presentacion_xlsx'] = recipe['presentacion_xlsx']
    if 'anexos_condicionales' in recipe:
        relevante['anexos_condicionales'] = recipe['anexos_condicionales']
    if "parrafos_juntos" in recipe:
        relevante["parrafos_juntos"] = recipe["parrafos_juntos"]
    if "margenes_verticales_docx_cm" in recipe:
        relevante["margenes_verticales_docx_cm"] = recipe["margenes_verticales_docx_cm"]
    if "parrafos_vacios_compactos" in recipe:
        relevante["parrafos_vacios_compactos"] = recipe["parrafos_vacios_compactos"]
    if "cuadros_espacio_despues_pt" in recipe:
        relevante["cuadros_espacio_despues_pt"] = recipe["cuadros_espacio_despues_pt"]
    return hashlib.sha256(
        json.dumps(relevante, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def leer_huellas(carpeta_marcadas: str | Path) -> dict:
    p = Path(carpeta_marcadas) / ARCHIVO_HUELLAS
    if not p.is_file():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"{p} no es JSON valido: {exc}") from exc


def anotar_huella(carpeta_marcadas: str | Path, salida: str, huella: dict) -> None:
    huellas = leer_huellas(carpeta_marcadas)
    huellas[salida] = huella
    p = Path(carpeta_marcadas) / ARCHIVO_HUELLAS
    p.write_text(json.dumps(dict(sorted(huellas.items())), ensure_ascii=False, indent=2) + "\n",
                 encoding="utf-8")


def revision_manual(receta: str | Path) -> list[str]:
    notas = _leer(receta).get("revision_manual", [])
    if not isinstance(notas, list) or any(not isinstance(n, str) or not n.strip() for n in notas):
        raise ValueError("revision_manual debe ser una lista de avisos no vacíos")
    return notas


def orden_listas(receta: str | Path) -> dict[str, str]:
    reglas = _leer(receta).get("orden_listas", {})
    if not isinstance(reglas, dict) or any(k not in ("experiencia_ejecutadas", "obras_en_ejecucion")
        or v not in ("fecha_inicio", "fecha_fin") for k, v in reglas.items()):
        raise ValueError("orden_listas admite solo las listas de obras y fechas de inicio o fin")
    return reglas
