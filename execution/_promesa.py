import re

from _anexo1 import limpiar_ocr
from _secciones import clave, parecido


CODIGO = re.compile(r"(?<!\d)(\d{1,3})\s*-\s*((?:19|20)\d{2})((?:\s*-\s*[A-Z0-9/]+)*)", re.I)
PCT = re.compile(r"\[\s*(\d{1,3})\s*%\s*\]")


TOTAL = re.compile(r"\bTOTAL\s+OBLIGACIONES\b")
TITULO = re.compile(r"(?:^|\b(\w+) )PROMESA DE CONSORCIO\b")

NO_TITULO = {"LA", "UNA", "CON", "SU", "EN", "DICHA", "ESTA", "DE", "DEL"}


CUERPO = re.compile(r"SENORES|INTEGRANTES DEL CONSORCIO|HEMOS CONVENIDO|OFERTA CONJUNTA")
NO_DISTINTIVAS = {"SAC", "SRL", "EIRL", "SAA", "SCRL", "DEL", "LOS", "LAS", "PARA", "SOCIEDAD", "ANONIMA",
                  "CERRADA", "EMPRESA", "INDIVIDUAL", "RESPONSABILIDAD", "LIMITADA"}

ROLES = (("ejecución de la obra", re.compile(r"EJECUCION DE ?(?:LA )?OBRA")),
         ("operador tributario", re.compile(r"OPERADOR TRIBUTARIO")),
         ("trámite de fianzas", re.compile(r"CARTAS? FIANZAS?|POLIZAS? DE CAUCION")),
         ("aporta experiencia", re.compile(r"EXPERIENCIA")),
         ("facturación", re.compile(r"FACTURACION")))
EJECUCION = ROLES[0][0]
MAX_OBLIGACIONES = 600


def es_titulo(lineas: list[str], primeras: int = 10) -> bool:
    for linea in lineas[:primeras]:
        m = TITULO.search(clave(linea))
        if m and m.group(1) not in NO_TITULO:
            return True
    return False


def es_promesa(texto: str) -> bool:
    return es_titulo(texto.split("\n")) and bool(CUERPO.search(clave(texto)))


def codigos(texto: str) -> list[tuple[int, int, str]]:
    return [(int(n), int(a), re.sub(r"[^A-Z0-9]", "", cola.upper()))
            for n, a, cola in CODIGO.findall(limpiar_ocr(texto))]


def mismo_proceso(texto: str, proceso: str) -> bool | None:
    buscados = codigos(proceso)
    if not buscados:
        return None
    for n, a, cola in codigos(texto):
        for bn, ba, bcola in buscados:
            if (n, a) == (bn, ba) and (not cola or not bcola or parecido(cola, bcola) >= 0.8):
                return True
    return False


def legalizada(textos: list[str]) -> bool:
    return any("NOTARI" in clave(t) and re.search(r"CERTIFIC|LEGALIZ", clave(t)) for t in textos)


def _palabras(nombre: str) -> list[str]:
    return [w for w in clave(nombre).split() if len(w) >= 3 and w not in NO_DISTINTIVAS]


def menciona(linea: str, nombre: str) -> bool:
    buscadas, presentes = _palabras(nombre), clave(linea).split()
    if not buscadas:
        return False
    halladas = sum(any(parecido(w, x) >= 0.85 for x in presentes) for w in buscadas)
    return halladas / len(buscadas) >= 0.75


def roles(texto: str) -> list[str]:
    k = clave(texto)
    return [nombre for nombre, patron in ROLES if patron.search(k)]


def parsear(paginas: list[str], empresas: list[dict]) -> dict:
    lineas = [l for p in paginas for l in limpiar_ocr(p).split("\n")]
    fin = next((i for i, l in enumerate(lineas) if TOTAL.search(clave(l))), None)
    zona = lineas[:fin] if fin is not None else lineas
    anclas: list[list] = []
    for i, linea in enumerate(zona):
        m = PCT.search(linea)
        nombradas = [j for j, e in enumerate(empresas) if menciona(linea, e["razon_social"])]
        if len(nombradas) == 1 and (m or "OBLIGACIONES DE" in clave(linea)):
            previa = next((a for a in anclas if a[1] == nombradas[0]), None)
            if previa is None:
                anclas.append([i, nombradas[0], int(m.group(1)) if m else None])
            elif previa[2] is None and m:
                previa[2] = int(m.group(1))
        elif m and not nombradas and anclas and anclas[-1][2] is None:
            anclas[-1][2] = int(m.group(1))

    integrantes = [{"razon_social": e["razon_social"], "ruc": e.get("ruc", ""), "pct": None,
                    "obligaciones": "", "roles": [], "ejecuta": None, "avisos": []} for e in empresas]
    for n, (i, j, pct) in enumerate(anclas):
        hasta = anclas[n + 1][0] if n + 1 < len(anclas) else len(zona)
        bloque = " ".join(" ".join(zona[i:hasta]).split())
        integrantes[j].update(pct=pct, obligaciones=bloque[:MAX_OBLIGACIONES], roles=roles(bloque))
    avisos = [] if fin is not None else ["no se encontró «TOTAL OBLIGACIONES»: la promesa puede estar incompleta"]
    for j, it in enumerate(integrantes):
        if not any(a[1] == j for a in anclas):
            it["avisos"].append("no aparece en las obligaciones de la promesa")
        elif it["pct"] is None:
            it["avisos"].append("% de participación ilegible en la promesa")

    pcts = [it["pct"] for it in integrantes]
    total = sum(pcts) if None not in pcts else None
    if total is not None and total != 100:
        avisos.append(f"los % de la promesa suman {total}, no 100")
    ejecutan = [it for it in integrantes if EJECUCION in it["roles"]]
    if len(ejecutan) == 1:
        for it in integrantes:
            it["ejecuta"] = it is ejecutan[0]
    elif ejecutan:
        avisos.append("varias empresas se declaran responsables de la ejecución: "
                      "confirmar la ejecutora con el contrato de consorcio")
    else:
        avisos.append("ninguna obligación dice quién ejecuta: confirmar la ejecutora con el contrato de consorcio")

    m = re.search(r"DESIGNAMOS\s+A\s+(.+?)\s*(?:,|IDENTIFICAD|CON\s+DNI)", " ".join(lineas), re.I)
    return {"integrantes": integrantes, "total_pct": total, "avisos": avisos,
            "representante_comun": " ".join(m.group(1).split()) if m else ""}


SECCION_CANDIDATA = re.compile(r"PROMESA|CONSORCI|ADMISI|OBLIGATORI")


def candidatas(cache: dict | None, secciones: list[dict] | None) -> tuple[list[int], list[int]]:
    vistas, directas = set(), set()
    for tipo in ("tercio", "completa"):
        for n, lineas in ((cache or {}).get(tipo) or {}).items():
            vistas.add(int(n))
            if es_titulo([x["t"] for x in lineas]):
                directas.add(int(n))
    por_seccion = set()
    for s in secciones or []:
        if SECCION_CANDIDATA.search(clave(s.get("titulo", ""))):
            por_seccion.update(range(s["desde"], s["hasta"] + 1))
    return sorted(directas), sorted(por_seccion - vistas)


def leer_promesa(inicio: int, leer_pagina, total: int, maximo: int = 8) -> list[int]:
    paginas = []
    for n in range(inicio, min(inicio + maximo, total + 1)):
        texto = leer_pagina(n)
        if paginas and es_promesa(texto):
            break
        paginas.append(n)
        if TOTAL.search(clave(texto)):
            break
    siguiente = paginas[-1] + 1
    if siguiente <= total and len(paginas) < maximo:
        texto = leer_pagina(siguiente)
        if not es_promesa(texto) and legalizada([texto]) and not TOTAL.search(clave(texto)):
            paginas.append(siguiente)
    return paginas
