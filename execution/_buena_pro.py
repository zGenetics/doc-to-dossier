import re
import unicodedata

import _scopes

RUTA_DECISION = "obra.item_buena_pro"


DEPENDIENTES = ("obra.monto_referencial", "obra.monto_contrato")


_RUTAS_RUC = ("tomador.ruc", "consorcio.ruc")
_RUTAS_NOMBRE = ("tomador.razon_social", "tomador.nombre_natural", "consorcio.nombre")

_FORMAS = (
    (r"\bSOCIEDAD ANONIMA CERRADA\b", "SAC"), (r"\bSOCIEDAD ANONIMA ABIERTA\b", "SAA"),
    (r"\bSOCIEDAD ANONIMA\b", "SA"), (r"\bSOCIEDAD COMERCIAL DE RESPONSABILIDAD LIMITADA\b", "SRL"),
    (r"\bEMPRESA INDIVIDUAL DE RESPONSABILIDAD LIMITADA\b", "EIRL"),
    (r"\bS A C\b", "SAC"), (r"\bS A A\b", "SAA"), (r"\bS R L\b", "SRL"), (r"\bE I R L\b", "EIRL"),
    (r"\bS A\b", "SA"),
)


def clave_nombre(nombre) -> list[str]:
    texto = unicodedata.normalize("NFKD", str(nombre or "")).encode("ascii", "ignore").decode()
    texto = " ".join(re.sub(r"[^A-Z0-9]+", " ", texto.upper()).split())
    for patron, sigla in _FORMAS:
        texto = re.sub(patron, sigla, texto)
    return texto.split()


def identidad(pendientes: dict) -> tuple[set[str], list[list[str]]]:
    rucs: set[str] = set()
    nombres: list[list[str]] = []
    for ruta, entradas in pendientes.items():
        canonica = _scopes.ruta_canonica(ruta)
        for _, hoja in entradas:
            if canonica in _RUTAS_RUC:
                rucs.add(re.sub(r"\D", "", str(hoja.get("value"))))
            elif canonica in _RUTAS_NOMBRE:
                palabras = clave_nombre(hoja.get("value"))
                if len(palabras) >= 2:
                    nombres.append(palabras)
    return rucs - {""}, nombres


def es_del_cliente(item: dict, rucs: set[str], nombres: list[list[str]]) -> bool:
    identificados = set(item.get("rucs") or [])
    if rucs and identificados:
        return bool(rucs & identificados)
    ganador = set(clave_nombre(item.get("postor")))
    return any(set(n) <= ganador for n in nombres)


def numeros(items: list[dict]) -> list[int]:
    return sorted({it["item"] for it in items})


def seleccionar(items: list[dict], rucs: set[str], nombres: list[list[str]]) -> dict:
    propios = [n for n in numeros(items)
               if any(es_del_cliente(it, rucs, nombres) for it in items if it["item"] == n)]
    if len(propios) == 1:
        return {"estado": "unico", "numero": propios[0]}
    return {"estado": "decision", "numeros": propios if len(propios) > 1 else numeros(items)}


def _evidencia(item: dict) -> str:
    ruc = (item.get("rucs") or [""])[0]
    return f"ítem {item['item']} — {ruc + '-' if ruc else ''}{item.get('postor') or 'ganador no leído'}"


def hojas_del_item(items: list[dict], numero: int) -> dict[str, list[dict]]:
    salida: dict[str, list[dict]] = {}
    for it in items:
        if it["item"] != numero:
            continue
        for ruta, clave in (("obra.monto_referencial", "referencial"),
                            ("obra.monto_contrato", "adjudicado")):
            if it.get(clave):
                valor = _con_moneda(it[clave], it.get("referencial")) if clave == "adjudicado" else it[clave]
                evidencia = _evidencia(it)
                if valor != it[clave]:
                    evidencia += f"; moneda del valor referencial del ítem: {it['referencial']}"
                hoja = {"value": valor, "source": it.get("source"), "method": "regex",
                        "evidencia": evidencia}
                if it.get("page") is not None:
                    hoja["page"] = it["page"]
                salida.setdefault(ruta, []).append(hoja)
    return salida


def _etiqueta(propios: list[dict]) -> str:
    n = propios[0]["item"]
    descripcion = max((it.get("descripcion") or "" for it in propios), key=len)
    reporte = next((it for it in propios if it["documento"] == "reporte"), propios[0])
    postor = reporte.get("postor") or propios[0].get("postor") or "ganador no leído"
    adjudicados = [it["adjudicado"] for it in propios if it.get("adjudicado")]
    con_moneda = next((a for a in adjudicados if re.search(r"[A-Za-z$]", a)), None)
    adjudicado = con_moneda or (adjudicados[0] if adjudicados else "sin monto leído")
    return f"Ítem {n} — {descripcion or 'sin descripción'} — {postor} — adjudicado {adjudicado}"


def _con_moneda(valor: str, referencia: str | None) -> str:
    if re.search(r"[A-Za-z$]", valor):
        return valor
    if referencia:
        moneda = re.match(r"^\s*([A-Za-z$][A-Za-z$/.]*)\s*\d", referencia)
        if moneda:
            return f"{moneda.group(1)} {valor.lstrip()}"
    return valor


def campo_decision(items: list[dict], candidatos: list[int], candidate_id) -> dict:
    lista = []
    for n in candidatos:
        propios = [it for it in items if it["item"] == n]
        evidencias = [{"method": "regex", "source": it.get("source"), "page": it.get("page"),
                       "evidence": _evidencia(it), "extractor": "regex", "literal": _etiqueta(propios)}
                      for it in propios]
        valores = {ruta: max(hs, key=lambda h: bool(re.search(r"[A-Za-z$]", h["value"])))["value"]
                   for ruta, hs in hojas_del_item(items, n).items()}
        if "obra.monto_contrato" in valores:
            valores["obra.monto_contrato"] = _con_moneda(
                valores["obra.monto_contrato"], valores.get("obra.monto_referencial"))
        lista.append({"id": candidate_id(RUTA_DECISION, str(n)), "value": _etiqueta(propios),
                      "evidences": evidencias,
                      "item": {"numero": n, **valores,
                               "fuente": propios[0].get("source")}})
    return {"status": "conflict", "candidates": lista}


def item_elegido(case: dict, estados: dict) -> dict[str, dict]:
    estado = estados.get(RUTA_DECISION) or {}
    if estado.get("status") != "approved" or not estado.get("candidate_id"):
        return {}
    campo = case.get("fields", {}).get(RUTA_DECISION) or {}
    candidato = next((c for c in campo.get("candidates", []) if c["id"] == estado["candidate_id"]),
                     None)
    if not candidato or "item" not in candidato:
        return {}
    item = candidato["item"]
    return {ruta: {"value": item[ruta], "source": f"ítem {item['numero']} de la buena pro (decisión)",
                   "method": "approved", "decision": f"{RUTA_DECISION}={item['numero']}"}
            for ruta in DEPENDIENTES if item.get(ruta)}
