import copy
import hashlib
import json
import re
import unicodedata

import _campos
from _derivados import FormatoTipadoError, normalizar_tipado
from _scopes import raiz_canonica

SCHEMA_VERSION = 2


RESERVADAS = ("cliente_dir", "warnings", "_raw_documents")


CANONICOS = _campos.namespaces()


LISTAS = _campos.listas()


def candidate_id(path: str, value) -> str:
    canonico = (value if isinstance(value, str)
                else json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
    h = hashlib.sha1(f"{path}\x00{canonico}".encode("utf-8")).hexdigest()
    return f"c_{h[:12]}"


def list_candidate_id(name: str, rows: list) -> str:
    h = hashlib.sha1(
        json.dumps([name, rows], ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()
    return f"l_{h[:12]}"


def normalizar(value) -> str:
    return re.sub(r"\s+", " ", str(value)).strip()


def _evidencia(metodo: str, hoja: dict, literal: str) -> dict:
    return {
        "method": metodo,
        "source": hoja.get("source"),
        "page": hoja.get("page"),
        "evidence": hoja.get("evidence") or hoja.get("evidencia"),
        "extractor": hoja.get("method"),
        "literal": literal,
    }


def _clave_ubicacion(literal: str) -> str | None:
    from _derivados import ubigeo_de_domicilio
    partes = ubigeo_de_domicilio(literal)
    if not partes:
        return None
    sin_tildes = ["".join(c for c in unicodedata.normalize("NFKD", p) if not unicodedata.combining(c))
                  for p in partes]
    return "ubigeo:" + "|".join(" ".join(p.upper().split()) for p in sin_tildes)


def _grupos_tipados(ruta: str, entradas: list[tuple[str, dict]]) -> list[dict]:
    tipo = _campos.tipo_de(ruta)
    preparados = []
    for metodo, hoja in entradas:
        literal = normalizar(hoja["value"])
        normalizado = error = None
        if tipo:
            try:
                normalizado = normalizar_tipado(tipo, literal)
            except (FormatoTipadoError, ValueError) as exc:
                error = str(exc)
        preparados.append({"literal": literal, "normalizado": normalizado, "error": error,
                           "evidencia": _evidencia(metodo, hoja, literal)})

    grupos: list[list[dict]] = []
    if tipo == "monto":
        por_importe: dict[str, list[dict]] = {}
        invalidos = []
        for p in preparados:
            if p["normalizado"] is None:
                invalidos.append(p)
            else:
                por_importe.setdefault(p["normalizado"]["amount"], []).append(p)
        for importe in sorted(por_importe, key=lambda x: (len(x), x)):
            lote = por_importe[importe]
            monedas = sorted({p["normalizado"]["currency"] for p in lote
                              if p["normalizado"]["currency"]})
            if len(monedas) <= 1:
                moneda = monedas[0] if monedas else None
                for p in lote:
                    p["normalizado"] = {"type": "monto", "amount": importe,
                                        "currency": moneda}
                grupos.append(lote)
            else:

                for moneda in monedas:
                    grupos.append([p for p in lote if p["normalizado"]["currency"] == moneda])
                sin_moneda = [p for p in lote if p["normalizado"]["currency"] is None]
                if sin_moneda:
                    grupos.append(sin_moneda)
        invalidos_por_literal: dict[str, list[dict]] = {}
        for p in invalidos:
            invalidos_por_literal.setdefault(p["literal"], []).append(p)
        grupos.extend(invalidos_por_literal.values())
    else:
        por_clave: dict[str, list[dict]] = {}
        for p in preparados:
            clave = (json.dumps(p["normalizado"], ensure_ascii=False, sort_keys=True)
                     if p["normalizado"] is not None
                     else (_clave_ubicacion(p["literal"]) if ruta == "obra.ubicacion" else None)
                     or f"literal:{p['literal']}")
            por_clave.setdefault(clave, []).append(p)
        grupos = list(por_clave.values())

    salida = []
    for grupo in grupos:
        normalizado = grupo[0]["normalizado"]
        identidad = normalizado if normalizado is not None else grupo[0]["literal"]
        if ruta == "obra.ubicacion" and _clave_ubicacion(grupo[0]["literal"]):

            grupo.sort(key=lambda p: (p["evidencia"]["method"] != "llm", -len(p["literal"])))
            identidad = _clave_ubicacion(grupo[0]["literal"])
        candidato = {
            "id": candidate_id(ruta, identidad),
            "value": grupo[0]["literal"],
            "evidences": [p["evidencia"] for p in grupo],
        }
        literales = list(dict.fromkeys(p["literal"] for p in grupo))
        if len(literales) > 1:
            candidato["literals"] = literales
        if tipo:
            candidato["type"] = tipo
        if normalizado is not None:
            candidato["normalized"] = normalizado
        if grupo[0]["error"]:
            candidato["normalization_error"] = grupo[0]["error"]
        salida.append(candidato)
    return sorted(salida, key=lambda c: c["id"])


def es_hoja(nodo) -> bool:
    return isinstance(nodo, dict) and "value" in nodo


def flatten(data: dict) -> tuple[dict[str, dict], dict[str, list]]:
    hojas: dict[str, dict] = {}
    listas: dict[str, list] = {}

    def visita(nodo, ruta: str):
        if es_hoja(nodo):
            if nodo.get("value") not in (None, ""):
                hojas[ruta] = nodo
            return
        if isinstance(nodo, list):

            if nodo:
                listas[ruta] = nodo
            return
        if isinstance(nodo, dict):
            for k, v in nodo.items():
                if k.startswith("_") or (not ruta and k in RESERVADAS):
                    continue
                visita(v, f"{ruta}.{k}" if ruta else k)

    for clave, valor in data.items():
        if clave.startswith("_") or clave in RESERVADAS:
            continue
        if isinstance(valor, list):
            if valor:
                listas[clave] = valor
            continue
        visita(valor, clave)

    return hojas, listas


def build(fuentes: list[tuple[str, dict]], reglas_sustento: dict | None = None) -> dict:
    from _ficha_ruc_personas import fuentes_de_personas
    fuentes = fuentes_de_personas(fuentes)
    fields: dict[str, dict] = {}
    pendientes: dict[str, list[tuple[str, dict]]] = {}
    lists: dict[str, dict] = {}
    warnings: list[str] = []
    cliente_dir = None

    for metodo, data in fuentes:
        cliente_dir = cliente_dir or data.get("cliente_dir")
        for aviso in data.get("warnings", []) or []:
            warnings.append(f"[{metodo}] {aviso}")

        hojas, listas = flatten(data)

        candidatos_fuente = data.get("_field_candidates", {}) or {}
        for ruta, variantes in candidatos_fuente.items():
            if not isinstance(variantes, list) or not all(es_hoja(v) for v in variantes):
                warnings.append(f"[{metodo}] _field_candidates invalido: {ruta}")
                continue
            hojas.pop(ruta, None)
            for hoja in variantes:
                pendientes.setdefault(ruta, []).append((metodo, hoja))

        for ruta, hoja in hojas.items():
            raiz = raiz_canonica(ruta)
            if raiz not in CANONICOS:
                warnings.append(
                    f"[{metodo}] namespace fuera de los canonicos: {ruta} (entra igual)")
            pendientes.setdefault(ruta, []).append((metodo, hoja))

        for nombre, filas in listas.items():

            if nombre.split(".")[-1] not in LISTAS:
                warnings.append(
                    f"[{metodo}] lista no declarada en LISTAS: {nombre} (entra igual)")
            entrada = lists.setdefault(nombre, {"status": "resolved", "candidates": []})
            lid = list_candidate_id(nombre, filas)
            if not any(c["id"] == lid for c in entrada["candidates"]):
                entrada["candidates"].append(
                    {"id": lid, "method": metodo, "filas": len(filas), "rows": filas})

    items_buena_pro = [it for _, data in fuentes for it in (data.get("_items_buena_pro") or [])]
    decision_item = None
    if items_buena_pro:
        import _buena_pro
        eleccion = _buena_pro.seleccionar(items_buena_pro, *_buena_pro.identidad(pendientes))
        if eleccion["estado"] == "unico":
            for ruta, hojas in _buena_pro.hojas_del_item(items_buena_pro, eleccion["numero"]).items():
                pendientes.setdefault(ruta, []).extend(("regex", h) for h in hojas)
        elif len(eleccion["numeros"]) > 1:
            decision_item = _buena_pro.campo_decision(items_buena_pro, eleccion["numeros"],
                                                      candidate_id)
            warnings.append(
                f"[regex] la buena pro tiene {len(numeros_de(items_buena_pro))} ítems y ninguno"
                " se reconoce como del cliente por RUC o nombre: elige cuál es"
                f" ({_buena_pro.RUTA_DECISION}); sin decisión, los montos de la obra salen [FALTA]")

    for ruta, entradas in pendientes.items():
        fields[ruta] = {"status": "resolved", "candidates": _grupos_tipados(ruta, entradas)}
    if decision_item:
        fields[_buena_pro.RUTA_DECISION] = decision_item

    for campo in fields.values():
        campo["status"] = "resolved" if len(campo["candidates"]) == 1 else "conflict"
    from _list_merge import combinar_listas
    for nombre, entrada in lists.items():
        versiones = combinar_listas(nombre, [(c["method"], c["rows"]) for c in entrada["candidates"]])
        entrada["candidates"] = [
            {"id": list_candidate_id(nombre, filas), "method": "consolidado",
             "filas": len(filas), "rows": filas} for filas in versiones]
        base = nombre.split(".")[-1]
        if base in ("experiencia_ejecutadas", "obras_en_ejecucion"):

            from _listas import (aviso_similar, completar_ubicacion, filas_de_revision,
                                 filtrar_experiencia)
            from _sustento import cargar_reglas
            reglas_sustento = reglas_sustento or cargar_reglas()
            monto_obra = (unico(fields.get("obra.monto_contrato", {}))
                          or unico(fields.get("obra.monto_referencial", {})))
            monto_referencial = unico(fields.get("obra.monto_referencial", {}))
            for candidato in entrada["candidates"]:
                filas, _ = completar_ubicacion(candidato["rows"])
                admitidas, pendientes, antiguas = filtrar_experiencia(filas, base, reglas_sustento)
                candidato["revision"] = {"admitidas": len(admitidas), "pendientes": pendientes,
                                         "antiguas": antiguas}
                if base == "experiencia_ejecutadas":
                    candidato["revision"]["aviso_similar"] = aviso_similar(
                        admitidas, monto_obra, reglas_sustento, monto_referencial)

                candidato["revision"]["filas"] = filas_de_revision(
                    filas, reglas_sustento, monto_obra, monto_referencial, lista=base)
        entrada["status"] = "resolved" if len(versiones) == 1 else "conflict"

    return {
        "schema_version": SCHEMA_VERSION,
        "cliente_dir": cliente_dir,
        "fields": dict(sorted(fields.items())),
        "lists": dict(sorted(lists.items())),
        "warnings": warnings,
    }


def numeros_de(items: list[dict]) -> list[int]:
    return sorted({it["item"] for it in items})


def unico(campo: dict) -> str | None:
    if len(campo.get("candidates", [])) == 1:
        return campo["candidates"][0]["value"]
    return None


def project(case: dict, resolucion: dict[str, str], manuales: dict | None = None,
            no_aplican: dict[str, str] | None = None,
            celdas_dudosas: dict[str, list[dict]] | None = None,
            aceptadas: dict[str, str] | None = None) -> dict:

    salida: dict = {}
    if case.get("cliente_dir"):
        salida["cliente_dir"] = case["cliente_dir"]

    for ruta, campo in case.get("fields", {}).items():
        cid = resolucion.get(ruta)
        if not cid:
            continue
        elegido = next((c for c in campo["candidates"] if c["id"] == cid), None)
        if elegido is None:
            raise KeyError(f"{ruta}: el candidato {cid} ya no existe en el expediente")
        primera = elegido["evidences"][0] if elegido.get("evidences") else {}
        hoja = {"value": elegido["value"],
                "source": primera.get("source"),
                "method": primera.get("extractor") or primera.get("method")}
        if primera.get("page") is not None:
            hoja["page"] = primera["page"]
        for clave in ("type", "normalized", "literals", "evidences"):
            if clave in elegido:
                hoja[clave] = elegido[clave]
        nodo = salida
        partes = ruta.split(".")
        for parte in partes[:-1]:
            nodo = nodo.setdefault(parte, {})
        nodo[partes[-1]] = hoja

    for ruta, hoja in (manuales or {}).items():
        nodo = salida
        partes = ruta.split(".")
        for parte in partes[:-1]:
            nodo = nodo.setdefault(parte, {})

        nodo[partes[-1]] = copy.deepcopy(hoja["value"]) if isinstance(hoja.get("value"), list) else dict(hoja)

    for ruta, motivo in (no_aplican or {}).items():
        nodo = salida
        partes = ruta.split(".")
        for parte in partes[:-1]:
            nodo = nodo.setdefault(parte, {})
        if isinstance(nodo.get(partes[-1]), dict) and "value" in nodo[partes[-1]]:
            continue
        nodo[partes[-1]] = {"value": "", "no_aplica": True, "source": motivo,
                            "method": "not_applicable"}

    for ruta, motivo in (aceptadas or {}).items():
        nodo = salida
        partes = ruta.split(".")
        for parte in partes[:-1]:
            nodo = nodo.setdefault(parte, {})
        if isinstance(nodo.get(partes[-1]), dict) and "value" in nodo[partes[-1]]:
            continue
        nodo[partes[-1]] = {"value": "", "falta_aceptada": True, "source": motivo,
                            "method": "accepted_missing"}

    for nombre, entrada in case.get("lists", {}).items():
        cid = resolucion.get(nombre)
        if not cid:
            continue
        elegido = next((c for c in entrada["candidates"] if c["id"] == cid), None)
        if elegido is None:
            raise KeyError(f"{nombre}: el candidato {cid} ya no existe en el expediente")
        nodo = salida
        partes = nombre.split(".")
        for parte in partes[:-1]:
            nodo = nodo.setdefault(parte, {})
        filas = elegido["rows"]
        dudosas = {(c["fila"], c["campo"]) for c in (celdas_dudosas or {}).get(nombre, [])}
        if dudosas:
            filas = copy.deepcopy(filas)
            for (fila, campo) in dudosas:
                hoja = filas[fila - 1].get(campo) if 0 < fila <= len(filas) else None
                if isinstance(hoja, dict):
                    hoja["value"] = ""
                    hoja["dudosa"] = True
        nodo[partes[-1]] = filas

    return salida
