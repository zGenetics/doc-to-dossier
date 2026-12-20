import re
import unicodedata
from decimal import Decimal

import _requisitos

PREFIJO_ID = "socio_"


UMBRAL_MINIMO = Decimal("10")

CAMPOS = {"nombre": "nombre", "documento": "dni", "tipo_documento": "tipo_documento",
          "nacionalidad": "nacionalidad", "fecha_nacimiento": "fecha_nacimiento",
          "profesion": "profesion", "domicilio": "domicilio", "telefono": "telefono",
          "telefono_fijo": "telefono_fijo", "celular": "celular", "correo": "correo"}


def _valor(hoja):
    return hoja.get("value") if isinstance(hoja, dict) else hoja


def _digitos(texto) -> str:
    return re.sub(r"\D", "", str(texto or ""))


def es_empresa(fila: dict) -> bool:
    doc = _digitos(_valor(fila.get("documento")))
    return len(doc) == 11 or str(_valor(fila.get("tipo_documento")) or "").upper() == "RUC"


def id_socio(fila: dict) -> str:
    doc = _digitos(_valor(fila.get("documento")))
    if doc:
        return PREFIJO_ID + doc
    nombre = unicodedata.normalize("NFKD", str(_valor(fila.get("nombre")) or ""))
    nombre = "".join(c for c in nombre if not unicodedata.combining(c)).lower()
    slug = re.sub(r"[^a-z0-9]+", "_", nombre).strip("_")
    return PREFIJO_ID + (slug or "sin_nombre")


def candidatos_a_persona(filas, dni_representante: str | None) -> list[dict]:
    if not isinstance(filas, list):
        return []
    rep = _digitos(dni_representante)
    naturales = [f for f in filas if isinstance(f, dict) and not es_empresa(f)
                 and not (rep and _digitos(_valor(f.get("documento"))) == rep)]
    pcts = [_requisitos._pct(_valor(f.get("pct_participacion"))) for f in naturales]
    con_pct = [p for p in pcts if p is not None]
    mayor = max(con_pct) if con_pct else None
    return [f for f, p in zip(naturales, pcts)
            if p is None or p >= UMBRAL_MINIMO or p == mayor]


FILA_DESDE_PERSONA = {origen: destino for origen, destino in CAMPOS.items()}
FILA_DESDE_PERSONA.update({"pep": "pep", "estado_civil": "estado_civil", "pais_residencia": "pais_residencia"})


def personas_por_documento(plano: dict, prefijo: str, representante: dict | None = None) -> dict[str, dict]:
    por_persona: dict[str, dict] = {}
    for ruta, hoja in plano.items():
        if not prefijo or not ruta.startswith(prefijo) or not isinstance(hoja, dict):
            continue
        pid, _, resto = ruta[len(prefijo):].partition(".")
        if resto.startswith("representante."):
            por_persona.setdefault(pid, {})[resto[len("representante."):]] = hoja
    fuentes = list(por_persona.values())
    if representante:
        fuentes.append(representante)
    salida: dict[str, dict] = {}
    for campos in fuentes:
        doc = _digitos(_valor(campos.get("dni")))
        if doc:
            for campo, hoja in campos.items():
                if _valor(hoja) not in (None, "") and not (isinstance(hoja, dict) and hoja.get("no_aplica")):
                    salida.setdefault(doc, {}).setdefault(campo, hoja)
    return salida


def completar_filas_con_personas(filas, por_documento: dict[str, dict]):
    if not isinstance(filas, list) or not por_documento:
        return filas
    salida = []
    for fila in filas:
        persona = None
        if isinstance(fila, dict) and not es_empresa(fila):
            doc = _digitos(_valor(fila.get("documento")))
            persona = por_documento.get(doc) if doc else None
        if not persona:
            salida.append(fila)
            continue
        nueva = dict(fila)
        for origen, destino in FILA_DESDE_PERSONA.items():
            if origen in persona and _valor(nueva.get(destino)) in (None, ""):
                nueva[destino] = persona[origen]
        salida.append(nueva)
    return salida


def persona_de(fila: dict) -> dict:
    rep = {destino: fila[origen] for origen, destino in CAMPOS.items()
           if origen in fila and _valor(fila[origen]) not in (None, "")}
    return {"representante": rep}


def personas_de_fuente(datos: dict, dni_representante: str | None = None) -> dict:
    rep_dni = dni_representante or _valor((datos.get("representante") or {}).get("dni"))
    return {id_socio(f): persona_de(f) for f in candidatos_a_persona(datos.get("accionistas"), rep_dni)}


def socios_con_dj(case: dict, prefijo: str, aseguradora: str, perfil: dict) -> list[str]:
    socios = _requisitos.socios_de(case, prefijo)
    if not isinstance(socios, list):
        return []
    dj = _requisitos.dj_patrimonial(socios, *_requisitos.umbral_dj(perfil, [aseguradora]))
    rep = _digitos(_requisitos.valor_campo(case, f"{prefijo}representante.dni"))
    base = prefijo + "personas."
    con_persona = {r[len(base):].split(".")[0] for r in case.get("fields", {}) if r.startswith(base)}
    elegidos = []
    for s in dj["socios"]:
        if s["empresa"] or (rep and s["documento"] == rep):
            continue
        sid = id_socio({"documento": s["documento"], "nombre": s["nombre"]})
        if sid in con_persona and sid not in elegidos:
            elegidos.append(sid)
    return elegidos
