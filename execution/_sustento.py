import datetime as dt
import json
import re
import unicodedata
from pathlib import Path

REGLAS_DEFECTO = Path(__file__).resolve().parent / "rules" / "sustento_experiencia_v1.json"
EXPERIENCIA = "experiencia_ejecutadas"
EN_EJECUCION = "obras_en_ejecucion"

SIN_SUSTENTO = ("provisional", "excluir")

MOTIVO_EN_EJECUCION = "en ejecución: va en obras en ejecución, no en experiencia"
MOTIVO_MISMA_PAGINA = ("contrato y conformidad citados de la misma página: es un listado,"
                       " no los documentos")
MOTIVO_CONTRATOS_DISTINTOS = "contrato y conformidad de contratos distintos"
MOTIVO_SIN_CONSORCIO = "en consorcio sin contrato de consorcio"
MOTIVO_SIN_ROL = "en consorcio sin ser operadora tributaria ni ejecutora; ser miembro o representante no basta"
MOTIVO_ROL_DESCONOCIDO = "en consorcio: falta acreditar su rol de operadora tributaria o ejecutora"
MOTIVO_ANTIGUA = "fuera de los últimos {anios} años"

_NOMBRES = {"contrato": "contrato", "culminacion": "conformidad", "consorcio": "contrato de consorcio"}
_ARTICULO = {"contrato": "del contrato", "culminacion": "de la conformidad",
             "consorcio": "del contrato de consorcio"}


def cargar_reglas(path: str | Path | None = None) -> dict:
    ruta = Path(path) if path else REGLAS_DEFECTO
    reglas = json.loads(ruta.read_text(encoding="utf-8"))
    for clave in ("soportes", "no_acredita", "roles_que_acreditan", "ventana_anios",
                  "minimo_recientes", "similar_pct_minimo", "conectores", "sin_sustento"):
        if clave not in reglas:
            raise ValueError(f"{ruta}: las reglas de sustento no traen `{clave}`")
    if reglas["sin_sustento"] not in SIN_SUSTENTO:
        raise ValueError(f"{ruta}: `sin_sustento` vale {reglas['sin_sustento']!r}; admite"
                         f" {', '.join(SIN_SUSTENTO)}")
    return reglas


def normalizar(texto) -> str:
    sin = "".join(c for c in unicodedata.normalize("NFKD", str(texto or ""))
                  if not unicodedata.combining(c))
    return " ".join(sin.upper().split())


def valor(fila: dict, campo: str):
    hoja = fila.get(campo)
    if isinstance(hoja, dict):
        return None if hoja.get("no_aplica") else hoja.get("value")
    return hoja


_SIN_CONSORCIO = {"", "NO", "-", "--", "N/A", "NA", "NINGUNO", "NINGUNA"}


def en_consorcio(fila: dict) -> bool:
    return normalizar(valor(fila, "consorcio")) not in _SIN_CONSORCIO


def _contiene(texto: str, patrones) -> str | None:
    return next((p for p in patrones if normalizar(p) in texto), None)


def problema_de_soporte(hoja, clase: str, reglas: dict) -> str | None:
    if not isinstance(hoja, dict) or not str(hoja.get("value") or "").strip() or not hoja.get("source"):
        return "falta"
    if hoja.get("verificado") is False:
        return "sin_verificar"
    if hoja.get("method") == "llm" and not str(hoja.get("evidencia") or "").strip():
        return "sin_verificar"
    fuente = str(hoja.get("source"))
    if Path(fuente).suffix.lower() in {e.lower() for e in reglas.get("extensiones_no_acreditan", [])}:
        return "no_acredita: una hoja de cálculo del cliente no lo acredita"
    if _contiene(normalizar(Path(fuente).name), reglas.get("fuentes_no_acreditan", [])):
        return f"no_acredita: «{Path(fuente).name}» es un listado del cliente"
    titulo = normalizar(hoja.get("value"))
    conf = reglas["soportes"][clase]
    if _contiene(titulo, list(reglas["no_acredita"]) + list(conf.get("no_acredita", []))):
        return f"no_acredita: «{hoja.get('value')}» no lo acredita"
    if not _contiene(titulo + " " + normalizar(hoja.get("evidencia")), conf["acredita"]):
        return f"no_acredita: «{hoja.get('value')}» no lo acredita"
    return None


def _culminacion_antigua(fila: dict) -> bool:
    ev = fila.get("evidencia_culminacion")
    return (isinstance(ev, dict) and bool(ev.get("value")) and bool(ev.get("source"))
            and bool(ev.get("evidencia")) and ev.get("verificado") is not False)


def _texto_motivo(clase: str, problema: str) -> str:
    if problema == "falta":
        return f"falta {_NOMBRES[clase]}"
    if problema == "sin_verificar":
        return f"la cita {_ARTICULO[clase]} no se encontró en su página"
    return f"falta {_NOMBRES[clase]}: {problema.split(': ', 1)[1]}"


_NUMERO = re.compile(r"N\s*[°ºO]\.?\s*(\d[\w./-]*)", re.IGNORECASE)
_NUMERO_CONTRATO = re.compile(r"CONTRATO[^\n]{0,40}?N\s*[°ºO]\.?\s*(\d[\w./-]*)", re.IGNORECASE)


def _grupos(numero: str) -> list[str]:
    return [g.lstrip("0") or "0" for g in re.findall(r"\d+", numero)]


def _mismo_contrato(fila: dict) -> bool:
    contrato = fila.get("soporte_contrato") or {}
    culm = fila.get("soporte_culminacion") or {}
    m1 = _NUMERO.search(str(contrato.get("value") or "")) or _NUMERO.search(str(valor(fila, "numero_contrato") or ""))
    texto_culm = f"{culm.get('value') or ''} {culm.get('evidencia') or ''}"
    m2 = _NUMERO_CONTRATO.search(texto_culm)
    if not m1 or not m2:
        return True
    a, b = _grupos(m1.group(1)), _grupos(m2.group(1))
    corto = min(len(a), len(b))
    return corto == 0 or a[:corto] == b[:corto]


def _misma_pagina(fila: dict) -> bool:
    contrato = fila.get("soporte_contrato") or {}
    culm = fila.get("soporte_culminacion") or {}
    return (contrato.get("page") is not None and contrato.get("page") == culm.get("page")
            and normalizar(contrato.get("source")) == normalizar(culm.get("source")))


def motivo_exclusion(fila: dict, lista: str, reglas: dict) -> str | None:
    return diagnostico(fila, lista, reglas)[0]


def rol_consorcio(fila: dict) -> str:
    rol = str(valor(fila, "rol_consorcio") or "").strip().lower().replace(" ", "_")
    return {"ejecutor": "ejecutora", "operadora_tributaria": "operador_tributario"}.get(rol, rol)


def diagnostico(fila: dict, lista: str, reglas: dict) -> tuple[str | None, list[str]]:
    if lista == EXPERIENCIA and str(valor(fila, "estado_ejecucion") or "").lower() == "en_ejecucion":
        return MOTIVO_EN_EJECUCION, []

    if lista == EXPERIENCIA and en_consorcio(fila):
        rol = rol_consorcio(fila)
        if not rol:
            return MOTIVO_ROL_DESCONOCIDO, ["rol_consorcio"]
        if rol not in reglas["roles_que_acreditan"]:
            return MOTIVO_SIN_ROL, []
    p_contrato = problema_de_soporte(fila.get("soporte_contrato"), "contrato", reglas)
    if lista == EXPERIENCIA:
        p_culm = problema_de_soporte(fila.get("soporte_culminacion"), "culminacion", reglas)
        if p_culm == "falta" and _culminacion_antigua(fila):
            p_culm = None
        if p_contrato == "falta" and p_culm == "falta":
            return "faltan contrato y conformidad", ["contrato", "culminacion"]
        problemas = [(c, p) for c, p in (("contrato", p_contrato), ("culminacion", p_culm)) if p]
        if problemas:
            return "; ".join(_texto_motivo(c, p) for c, p in problemas), [c for c, _ in problemas]

        if fila.get("soporte_culminacion") and _misma_pagina(fila):
            return MOTIVO_MISMA_PAGINA, ["contrato", "culminacion"]
        if fila.get("soporte_culminacion") and not _mismo_contrato(fila):
            return MOTIVO_CONTRATOS_DISTINTOS, ["mismo_contrato"]
    elif p_contrato:
        return _texto_motivo("contrato", p_contrato), ["contrato"]

    if lista == EXPERIENCIA and en_consorcio(fila):
        p_cons = problema_de_soporte(fila.get("soporte_consorcio"), "consorcio", reglas)
        if p_cons == "falta":
            return MOTIVO_SIN_CONSORCIO, ["consorcio"]
        if p_cons:
            return _texto_motivo("consorcio", p_cons), ["consorcio"]
        rol = rol_consorcio(fila)
        if not rol:
            return MOTIVO_ROL_DESCONOCIDO, ["rol_consorcio"]
        if rol not in reglas["roles_que_acreditan"]:
            return MOTIVO_SIN_ROL, []
    return None, []


def textos_pedido(faltan: list[str], reglas: dict) -> list[str]:
    pedir = reglas.get("pedir") or {}
    return [pedir.get(c, c) for c in faltan]


def tiene_liquidacion(fila: dict, reglas: dict) -> bool:
    hoja = fila.get("soporte_culminacion")
    if not isinstance(hoja, dict):
        return False
    texto = normalizar(hoja.get("value")) + " " + normalizar(hoja.get("evidencia"))
    return _contiene(texto, reglas["soportes"]["culminacion"].get("prioridad", [])) is not None


def fecha_de_referencia(fila: dict, parse_fecha) -> dt.date | None:
    for campo in ("fecha_fin", "fecha_inicio"):
        texto = valor(fila, campo)
        fecha = parse_fecha(str(texto)) if texto not in (None, "") else None
        if fecha:
            return fecha
    return None


def limite_ventana(fecha: dt.date, anios: int) -> dt.date:
    try:
        return fecha.replace(year=fecha.year - anios)
    except ValueError:
        return fecha.replace(year=fecha.year - anios, day=28)
