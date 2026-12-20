import copy
import hashlib
import json
import itertools
import math
import unicodedata

from _campos import tipo_de
from _derivados import normalizar_tipado, FormatoTipadoError


def valor(hoja):
    return hoja.get("value") if isinstance(hoja, dict) else hoja


def normal(texto):
    texto = unicodedata.normalize("NFKD", str(texto or ""))
    return " ".join("".join(c.lower() if c.isalnum() else " "
                            for c in texto if not unicodedata.combining(c)).split())


def identidad(nombre, fila):
    documento = normal(valor(fila.get("documento")))

    if nombre.split('.')[-1] in ("accionistas", "administradores", "representantes_legales", "beneficiarios_finales") and documento:
        raw = json.dumps([nombre, [documento]], ensure_ascii=False, sort_keys=True)
        return "r-" + hashlib.sha256(raw.encode()).hexdigest()[:16]
    explicita = valor(fila.get("_id"))
    if explicita:
        return str(explicita)
    entidad = normal(valor(fila.get("entidad")))
    contrato = normal(valor(fila.get("numero_contrato")))
    objeto = normal(valor(fila.get("licitacion_objeto")))
    documento = normal(valor(fila.get("documento")))
    if entidad and contrato:
        clave = [entidad, contrato]
    elif entidad and objeto:

        clave = [entidad, objeto, normal(valor(fila.get("fecha_inicio")))]
    elif documento:
        clave = [documento]
    else:
        clave = fila
    raw = json.dumps([nombre, clave], ensure_ascii=False, sort_keys=True)
    return "r-" + hashlib.sha256(raw.encode()).hexdigest()[:16]


def equivalente(nombre, campo, a, b):
    tipo = tipo_de(f"{nombre.split('.')[-1]}[].{campo}")
    if tipo:
        try:
            return normalizar_tipado(tipo, str(valor(a))) == normalizar_tipado(tipo, str(valor(b)))
        except (FormatoTipadoError, ValueError):
            pass

    return str(valor(a)).strip().casefold() == str(valor(b)).strip().casefold()


def combinar_listas(nombre, fuentes):
    grupos = {}
    for metodo, filas in fuentes:
        for original in filas:
            if not isinstance(original, dict):
                raise ValueError(f"{nombre}: una fila no es un objeto")
            fila = copy.deepcopy(original)
            rid = identidad(nombre, fila)
            campos = grupos.setdefault(rid, {})
            for campo, hoja in fila.items():
                if campo == "_id" or valor(hoja) in (None, ""):
                    continue
                opciones = campos.setdefault(campo, [])
                igual = next((o for o in opciones if equivalente(nombre, campo, o, hoja)), None)
                if igual is None:
                    opciones.append(hoja)
                elif isinstance(igual, dict) and isinstance(hoja, dict):
                    evidencias = igual.setdefault("evidences", [])
                    for h in (igual, hoja):
                        ev = {k: h[k] for k in ("source", "page", "method", "evidencia", "verificado") if k in h}
                        if ev and ev not in evidencias:
                            evidencias.append(ev)
                    if igual.get("verificado") is False and hoja.get("verificado") is not False and hoja.get("evidencia"):
                        igual.update({k: hoja.get(k) for k in ("source", "page", "method", "evidencia", "verificado")})
    base = []
    alternativas = []
    for rid, campos in grupos.items():
        fila = {campo: copy.deepcopy(opciones[0]) for campo, opciones in campos.items()}
        fila["_id"] = {"value": rid, "method": "registro", "source": "identidad del registro"}
        indice = len(base)
        base.append(fila)
        for campo, opciones in campos.items():
            if len(opciones) > 1:
                alternativas.append([(indice, campo, opcion) for opcion in opciones])
    if math.prod(len(opciones) for opciones in alternativas) > 256:
        raise ValueError(f"{nombre}: demasiadas combinaciones en conflicto; revisar las fuentes antes de continuar. Los registros originales se conservan.")
    versiones = []
    for combinacion in itertools.product(*alternativas):
        variante = copy.deepcopy(base)
        for indice, campo, opcion in combinacion:
            variante[indice][campo] = copy.deepcopy(opcion)
        versiones.append(variante)
    return versiones
