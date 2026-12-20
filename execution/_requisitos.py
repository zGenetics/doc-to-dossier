import datetime as dt
import json
import re
from decimal import Decimal, InvalidOperation
from pathlib import Path

HERE = Path(__file__).parent
PERFIL_DEFECTO = HERE / "rules" / "requisitos_expediente_v1.json"
FORMATO = "requisitos-expediente-1"
FORMATO_INVENTARIO = "inventario-documentos-1"

PRESENTE, FALTA, VENCIDO, VERIFICAR = "presente", "falta", "vencido", "verificar"
TOMADOR = "tomador"
COMUN = "comun"
REGLAS = ("vigente", "corte", "ejercicios", "sustento", "presencia", "dni")
AMBITOS = ("participante", "empresa", "representante", "socios", "comun")


def cargar_perfil(path: str | Path | None = None) -> dict:
    p = Path(path) if path else PERFIL_DEFECTO
    perfil = json.loads(p.read_text(encoding="utf-8"))
    vistos = set()
    for r in perfil.get("requisitos", []):
        for clave in ("id", "etiqueta", "categoria", "ambito", "regla", "tipos"):
            if clave not in r:
                raise ValueError(f"Perfil {p.name}: el requisito {r.get('id')!r} no tiene {clave!r}")
        if r["regla"] not in REGLAS:
            raise ValueError(f"Perfil {p.name}: regla desconocida {r['regla']!r} en {r['id']!r}")
        if r["ambito"] not in AMBITOS:
            raise ValueError(f"Perfil {p.name}: ámbito desconocido {r['ambito']!r} en {r['id']!r}")
        if r["id"] in vistos:
            raise ValueError(f"Perfil {p.name}: requisito repetido {r['id']!r}")
        vistos.add(r["id"])
    if "dj_patrimonial" not in perfil:
        raise ValueError(f"Perfil {p.name}: falta el bloque dj_patrimonial")
    return perfil


def _valor(hoja):
    return hoja.get("value") if isinstance(hoja, dict) else hoja


def valor_campo(case: dict, ruta: str):
    entrada = (case.get("fields") or {}).get(ruta)
    if not isinstance(entrada, dict) or entrada.get("status") == "conflict":
        return None
    candidatos = entrada.get("candidates") or []
    return _valor(candidatos[0].get("value")) if candidatos else None


def filas_lista(case: dict, nombre: str):
    entrada = (case.get("lists") or {}).get(nombre)
    if not isinstance(entrada, dict):
        return None
    if entrada.get("status") == "conflict":
        return "conflicto"
    candidatos = entrada.get("candidates") or []
    return list(candidatos[0].get("rows") or []) if candidatos else None


def _digitos(texto) -> str:
    return re.sub(r"\D", "", str(texto or ""))


def _pct(texto) -> Decimal | None:
    limpio = str(texto or "").replace("%", "").replace(",", ".").strip()
    try:
        return Decimal(limpio) if limpio else None
    except InvalidOperation:
        return None


def socios_de(case: dict, prefijo: str):
    filas = filas_lista(case, f"{prefijo}accionistas")
    if not isinstance(filas, list):
        return filas
    socios = []
    for fila in filas:
        doc = _digitos(_valor(fila.get("documento")))
        tipo = str(_valor(fila.get("tipo_documento")) or "").upper()
        socios.append({"nombre": str(_valor(fila.get("nombre")) or "").strip(),
                       "documento": doc or None,
                       "pct": _pct(_valor(fila.get("pct_participacion"))),
                       "empresa": len(doc) == 11 or tipo == "RUC"})
    return socios


def _clave_archivo(nombre: str) -> str:
    return Path(str(nombre).replace("\\", "/")).name.casefold()


def tramos_por_archivo(inventario: dict) -> list[tuple[str, dict]]:
    if inventario.get("formato") != FORMATO_INVENTARIO:
        raise ValueError(f"El inventario no es de formato {FORMATO_INVENTARIO}")
    return [(d["file"], t) for d in inventario.get("documentos", []) for t in d.get("tramos", [])]


def de_quien(archivo: str, documentos_de: dict[str, str] | None) -> str:
    if documentos_de is None:
        return TOMADOR
    return documentos_de.get(_clave_archivo(archivo), COMUN)


def sueltos(tramos: list[tuple[str, dict]], participantes: list[dict], documentos_de) -> list[tuple[str, dict]]:
    rucs = {p.get("ruc") for p in participantes if p.get("ruc")}
    return [(a, t) for a, t in tramos if de_quien(a, documentos_de) == COMUN
            and not any(r.get("numero") in rucs for r in t.get("rucs") or [])]


def _de_otro(t: dict, ruc: str | None) -> bool:
    rucs = [r.get("numero") for r in t.get("rucs") or []]
    return bool(ruc and rucs and ruc not in rucs)


def tramos_de(tramos: list[tuple[str, dict]], participante: dict, documentos_de) -> list[tuple[str, dict]]:
    salida = []
    for archivo, t in tramos:
        dueno = de_quien(archivo, documentos_de)
        if dueno == participante["id"]:
            salida.append((archivo, t))
        elif dueno == COMUN and participante.get("ruc") and any(
                r.get("numero") == participante["ruc"] for r in t.get("rucs") or []):
            salida.append((archivo, t))
    return salida


def _fecha_txt(iso: str) -> str:
    return dt.date.fromisoformat(iso).strftime("%d/%m/%Y")


def _doc(archivo: str, t: dict) -> dict:
    fecha = t.get("fecha") or {}
    return {"archivo": archivo, "desde": t.get("desde"), "hasta": t.get("hasta"),
            "tipo": t.get("tipo"), "fecha": fecha.get("valor")}


def _linea(req: dict, estado: str, detalle: str = "", documentos=None, pedido: str | None = None,
           sufijo: str = "", etiqueta: str | None = None) -> dict:
    linea = {"id": req["id"] + sufijo, "etiqueta": etiqueta or req["etiqueta"],
             "categoria": req["categoria"], "estado": estado, "detalle": detalle,
             "documentos": documentos or []}
    if req.get("nota"):
        linea["nota"] = req["nota"]
    if estado in (FALTA, VENCIDO):
        linea["pedido"] = pedido or req.get("pedido", req["etiqueta"]).format(**req)
    return linea


def _por_tipo(tramos, tipos) -> list[tuple[str, dict]]:
    return [(a, t) for a, t in tramos if t.get("tipo") in tipos]


def _sin_dueno(req: dict, sin_dueno, sufijo: str = "", etiqueta: str | None = None) -> dict | None:
    hallados = _por_tipo(sin_dueno or [], req["tipos"])
    if not hallados:
        return None
    return _linea(req, VERIFICAR, f"No hay uno de esta empresa, pero hay {len(hallados)} en lo común sin"
                  " RUC: revisa de quién es.", [_doc(a, t) for a, t in hallados], sufijo=sufijo,
                  etiqueta=etiqueta)


def regla_fechada(req: dict, tramos, hoy: dt.date, sin_dueno=None) -> dict:
    hallados = _por_tipo(tramos, req["tipos"])
    if not hallados:
        return _sin_dueno(req, sin_dueno) or _linea(req, FALTA, "No está entre los documentos.")
    docs = [_doc(a, t) for a, t in hallados]
    fechados = [(a, t) for a, t in hallados if (t.get("fecha") or {}).get("valor")]

    futuras = [(a, t) for a, t in fechados if t["fecha"]["valor"] > hoy.isoformat()]
    fechados = [x for x in fechados if x not in futuras]
    if not fechados:
        detalle = ("Está, pero la fecha leída es posterior a hoy: revísala." if futuras
                   else "Está, pero no se leyó su fecha: revísala.")
        return _linea(req, VERIFICAR, detalle, docs)
    archivo, t = max(fechados, key=lambda x: x[1]["fecha"]["valor"])
    fecha = dt.date.fromisoformat(t["fecha"]["valor"])
    dias = (hoy - fecha).days
    que = "emitida" if req["regla"] == "vigente" else "con corte"
    if dias > req["max_dias"]:
        return _linea(req, VENCIDO, f"La más reciente está {que} el {fecha:%d/%m/%Y}: hace {dias} días,"
                      f" el máximo es {req['max_dias']}.", docs,
                      pedido=req.get("pedido", req["etiqueta"]).format(**req)
                      + f" (la que tenemos es del {fecha:%d/%m/%Y})")
    if t.get("confianza") == "baja":
        return _linea(req, VERIFICAR, f"{que.capitalize()} el {fecha:%d/%m/%Y}, pero se reconoció solo"
                      " por el nombre del archivo: confírmalo.", docs)
    return _linea(req, PRESENTE, f"{que.capitalize()} el {fecha:%d/%m/%Y} ({dias} días).", docs)


def regla_ejercicios(req: dict, tramos, hoy: dt.date, sin_dueno=None) -> list[dict]:
    hallados = _por_tipo(tramos, req["tipos"])
    sin_ejercicio = [(a, t) for a, t in hallados if not (t.get("fecha") or {}).get("valor")]
    lineas = []
    for anio in range(hoy.year - 1, hoy.year - 1 - req["ejercicios"], -1):
        etiqueta = f"{req['etiqueta']} {anio}"
        pedido = req.get("pedido", req["etiqueta"]).format(ejercicio=anio, **req)
        suyos = [(a, t) for a, t in hallados if str((t.get("fecha") or {}).get("valor")) == str(anio)]
        if suyos:
            lineas.append(_linea(req, PRESENTE, f"Ejercicio {anio}.", [_doc(a, t) for a, t in suyos],
                                 sufijo=f"_{anio}", etiqueta=etiqueta))
        elif sin_ejercicio:
            lineas.append(_linea(req, VERIFICAR, f"Hay {len(sin_ejercicio)} declaración(es) de renta"
                                 " sin ejercicio legible: revisa si una es de este año.",
                                 [_doc(a, t) for a, t in sin_ejercicio], sufijo=f"_{anio}",
                                 etiqueta=etiqueta))
        else:
            ajenos = [(a, t) for a, t in _por_tipo(sin_dueno or [], req["tipos"])
                      if str((t.get("fecha") or {}).get("valor") or anio) == str(anio)]
            lineas.append(_sin_dueno(req, ajenos, f"_{anio}", etiqueta) or _linea(
                req, FALTA, f"No hay la del ejercicio {anio}.", pedido=pedido, sufijo=f"_{anio}",
                etiqueta=etiqueta))
    return lineas


def regla_sustento(req: dict, tramos, sin_dueno=None) -> dict:
    contratos = _por_tipo(tramos, req["tipos"])
    culminan = _por_tipo(tramos, req["culminacion"])
    if not contratos or not culminan:
        ajenos = _por_tipo(sin_dueno or [], req["tipos"] + req["culminacion"])
        if ajenos:
            return _linea(req, VERIFICAR, f"{len(contratos)} contrato(s) y {len(culminan)} documento(s) de"
                          f" culminación de esta empresa; hay {len(ajenos)} más en lo común sin RUC:"
                          " revisa de quién son.", [_doc(a, t) for a, t in contratos + culminan + ajenos])
    docs = [_doc(a, t) for a, t in contratos + culminan]
    detalle = f"{len(contratos)} contrato(s) u orden(es), {len(culminan)} documento(s) de culminación."
    faltan = []
    if not contratos:
        faltan.append(req["pedido_tipos"])
    if not culminan:
        faltan.append(req["pedido_culminacion"])
    if faltan:
        return _linea(req, FALTA, detalle, docs, pedido="; ".join(faltan))
    return _linea(req, PRESENTE, detalle, docs)


def regla_presencia(req: dict, tramos) -> dict:
    hallados = _por_tipo(tramos, req["tipos"])
    if not hallados:
        return _linea(req, FALTA, "No está entre los documentos.")
    return _linea(req, PRESENTE, f"{len(hallados)} documento(s).", [_doc(a, t) for a, t in hallados])


def regla_dni(req: dict, persona: dict, todos, sufijo: str, etiqueta: str, hoy: dt.date | None = None,
              **fmt) -> dict:

    nombre = persona.get("nombre") or "la persona"
    pedido = req.get("pedido", req["etiqueta"]).format(persona=nombre, **fmt,
                                                        **{k: v for k, v in req.items() if k not in fmt})
    dni = _digitos(persona.get("documento"))
    hallados = _por_tipo(todos, req["tipos"])
    if dni:
        suyos = [(a, t) for a, t in hallados if any(d.get("numero") == dni for d in t.get("dnis") or [])]
        if suyos:
            docs = [_doc(a, t) for a, t in suyos]
            caducidades = [(t.get("fecha") or {}).get("valor") for _, t in suyos
                           if (t.get("fecha") or {}).get("tipo") == "caducidad"]
            if hoy and "no_caduca" in caducidades:
                return _linea(req, PRESENTE, f"DNI {dni}, no caduca.", docs, sufijo=sufijo, etiqueta=etiqueta)
            fechas = sorted(c for c in caducidades if c and c != "no_caduca")
            if hoy and fechas:
                ultima = dt.date.fromisoformat(fechas[-1])
                if ultima < hoy:
                    return _linea(req, VENCIDO, f"DNI {dni} vencido el {ultima:%d/%m/%Y}: pide uno vigente.",
                                  docs, pedido=f"DNI vigente de {nombre} (el que se tiene venció el"
                                  f" {ultima:%d/%m/%Y})", sufijo=sufijo, etiqueta=etiqueta)
                return _linea(req, PRESENTE, f"DNI {dni}, vence el {ultima:%d/%m/%Y}.", docs,
                              sufijo=sufijo, etiqueta=etiqueta)
            return _linea(req, PRESENTE, f"DNI {dni}.", docs, sufijo=sufijo, etiqueta=etiqueta)
    sin_numero = [(a, t) for a, t in hallados if not t.get("dnis")]
    if sin_numero:
        return _linea(req, VERIFICAR, f"Hay {len(sin_numero)} DNI sin número legible: revisa si uno es"
                      " el suyo.", [_doc(a, t) for a, t in sin_numero], sufijo=sufijo, etiqueta=etiqueta)
    if not dni:
        return _linea(req, VERIFICAR, "No se sabe su número de DNI: revisa si está entre los documentos.",
                      sufijo=sufijo, etiqueta=etiqueta)
    return _linea(req, FALTA, "No está entre los documentos.", pedido=pedido, sufijo=sufijo,
                  etiqueta=etiqueta)


def umbral_dj(perfil: dict, aseguradoras: list[str]) -> tuple[Decimal, bool, str | None]:
    base = perfil["dj_patrimonial"]
    mejor = (Decimal(str(base["umbral_pct"])), bool(base.get("incluye_umbral")), None)
    for aseg in aseguradoras:
        regla = (base.get("por_aseguradora") or {}).get(aseg.upper())
        if regla:
            cand = (Decimal(str(regla["umbral_pct"])), bool(regla.get("incluye_umbral")), aseg.upper())
            if (cand[0], not cand[1]) < (mejor[0], not mejor[1]):
                mejor = cand
    return mejor


def dj_patrimonial(socios, umbral: Decimal, incluye: bool, aseguradora: str | None) -> dict:
    regla = f"{umbral:g} % o más" if incluye else f"más del {umbral:g} %"
    regla += f" ({aseguradora})" if aseguradora else ""
    if socios == "conflicto":
        return {"regla": regla, "estado": VERIFICAR, "socios": [],
                "detalle": "La lista de socios tiene versiones distintas: resuélvela en la ficha."}
    if not socios:
        return {"regla": regla, "estado": VERIFICAR, "socios": [],
                "detalle": "No se encontraron socios con su porcentaje (Ficha RUC, «Otras personas"
                           " vinculadas»): revisa a quién le corresponde."}
    sin_pct = [s for s in socios if s["pct"] is None]
    pasan = [s for s in socios if s["pct"] is not None and (s["pct"] > umbral or (incluye and s["pct"] == umbral))]
    detalle = ""
    if not pasan and len(sin_pct) < len(socios):
        mayor = max(s["pct"] for s in socios if s["pct"] is not None)
        pasan = [s for s in socios if s["pct"] == mayor]
        detalle = f"Ningún socio llega a {regla}: va al de mayor porcentaje ({mayor:g} %)."
    elegidos = pasan + sin_pct
    if sin_pct:
        detalle = (detalle + " " if detalle else "") + (
            f"{len(sin_pct)} socio(s) sin porcentaje legible: revisa si les corresponde.")
    return {"regla": regla, "estado": VERIFICAR if sin_pct else PRESENTE,
            "socios": [{"nombre": s["nombre"], "documento": s["documento"],
                        "pct": f"{s['pct']:g}" if s["pct"] is not None else None,
                        "empresa": s["empresa"]} for s in elegidos],
            "detalle": detalle}


def personas_de(case: dict, participante: dict, tipo_tomador: str) -> dict:
    pre = participante.get("prefijo", "")
    if tipo_tomador == "persona_natural":
        titular = {"nombre": valor_campo(case, f"{pre}tomador.nombre_natural"),
                   "documento": valor_campo(case, f"{pre}tomador.dni")}
        return {"representante": titular, "socios": None}
    representante = {"nombre": valor_campo(case, f"{pre}representante.nombre"),
                     "documento": valor_campo(case, f"{pre}representante.dni")}
    if not representante["documento"]:

        patron = re.compile(rf"^{re.escape(pre)}personas\.([^.]+)\.representante\.dni$")
        pids = sorted({m.group(1) for k in (case.get("fields") or {}) if (m := patron.match(k))})
        if len(pids) == 1:
            base = f"{pre}personas.{pids[0]}.representante."
            representante = {"nombre": valor_campo(case, base + "nombre"), "documento": valor_campo(case, base + "dni")}
    return {"representante": representante, "socios": socios_de(case, pre)}


def evaluar_participante(perfil: dict, participante: dict, tramos, documentos_de, case: dict,
                         tipo_tomador: str, hoy: dt.date, aseguradoras: list[str],
                         sin_dueno=None) -> dict:
    propios = tramos_de(tramos, participante, documentos_de)

    de_la_empresa = [(a, t) for a, t in propios if not _de_otro(t, participante.get("ruc"))]
    personas = personas_de(case, participante, tipo_tomador)
    es_pn = tipo_tomador == "persona_natural"
    lineas = []
    for req in perfil["requisitos"]:
        amb, regla = req["ambito"], req["regla"]
        if amb == "comun" or (amb in ("empresa", "socios") and es_pn):
            continue
        if amb == "representante":
            rep = personas["representante"]
            etiqueta = "DNI del titular" if es_pn else req["etiqueta"]
            lineas.append(regla_dni(req, rep, tramos, "", etiqueta, hoy))
        elif amb == "socios":
            socios = personas["socios"]
            if not isinstance(socios, list):
                lineas.append(_linea(req, VERIFICAR, "No se encontraron socios con su porcentaje: revisa"
                                     " si alguno pasa del " f"{req['umbral_pct']} %."))
                continue
            umbral = Decimal(str(req["umbral_pct"]))
            rep_dni = _digitos(personas["representante"].get("documento"))
            for i, s in enumerate(socios):
                if s["empresa"] or s["pct"] is None or not (
                        s["pct"] > umbral or (req.get("incluye_umbral") and s["pct"] == umbral)):
                    continue
                if rep_dni and s["documento"] == rep_dni:
                    continue
                lineas.append(regla_dni(req, s, tramos, f"_{i + 1}", f"DNI de {s['nombre'] or 'socio'}",
                                        hoy, pct=f"{s['pct']:g}"))
        elif regla in ("vigente", "corte"):
            lineas.append(regla_fechada(req, de_la_empresa, hoy, sin_dueno))
        elif regla == "ejercicios":
            lineas.extend(regla_ejercicios(req, de_la_empresa, hoy, sin_dueno))
        elif regla == "sustento":
            lineas.append(regla_sustento(req, propios, sin_dueno))
        elif regla == "presencia":
            lineas.append(regla_presencia(req, propios))
    salida = {"id": participante["id"], "nombre": participante.get("nombre"),
              "ruc": participante.get("ruc"), "requisitos": lineas}
    if not es_pn:
        salida["dj_patrimonial"] = dj_patrimonial(personas["socios"], *umbral_dj(perfil, aseguradoras))
    return salida


def evaluar(inventario: dict, case: dict, perfil: dict, hoy: dt.date, tipo_tomador: str,
            participantes: list[dict] | None = None, documentos_de: dict[str, str] | None = None,
            aseguradoras: list[str] | None = None) -> dict:

    if tipo_tomador not in ("persona_natural", "persona_juridica", "consorcio"):
        raise ValueError(f"tipo de tomador desconocido: {tipo_tomador!r}")
    tramos = tramos_por_archivo(inventario)
    aseguradoras = aseguradoras or []

    mapa = None
    if participantes:
        tipo_part = "persona_juridica" if tipo_tomador == "consorcio" else tipo_tomador
        mapa = {_clave_archivo(k): v for k, v in (documentos_de or {}).items()}
    else:
        participantes = [{"id": TOMADOR, "prefijo": "",
                          "nombre": valor_campo(case, "tomador.razon_social")
                          or valor_campo(case, "tomador.nombre_natural"),
                          "ruc": _digitos(valor_campo(case, "tomador.ruc")) or None}]
        tipo_part = tipo_tomador
    sin_dueno = sueltos(tramos, participantes, mapa) if mapa is not None else []
    resultado = {
        "formato": FORMATO, "perfil": perfil.get("version"), "fecha": hoy.isoformat(),
        "tipo_tomador": tipo_tomador, "aseguradoras": [a.upper() for a in aseguradoras],

        "participantes": [evaluar_participante(perfil, p, tramos, mapa, case,
                                               "persona_natural" if tipo_tomador == "consorcio"
                                               and _digitos(p.get("ruc")).startswith("10") else tipo_part, hoy,
                                               aseguradoras, sin_dueno) for p in participantes],
    }
    if tipo_tomador == "consorcio":

        resultado["comun"] = {"requisitos": [regla_presencia(r, tramos) for r in perfil["requisitos"]
                                             if r["ambito"] == "comun"]}
    todas = [l for p in resultado["participantes"] for l in p["requisitos"]]
    todas += (resultado.get("comun") or {}).get("requisitos", [])
    resultado["resumen"] = {
        "por_pedir": sum(l["estado"] in (FALTA, VENCIDO) for l in todas),
        "verificar": sum(l["estado"] == VERIFICAR for l in todas),
        "presentes": sum(l["estado"] == PRESENTE for l in todas),
    }
    resultado["texto_pedido"] = texto_pedido(resultado)
    return resultado


def texto_pedido(resultado: dict) -> str:
    bloques = []
    varios = len(resultado["participantes"]) > 1
    for p in resultado["participantes"]:
        pedidos = [l["pedido"] for l in p["requisitos"] if l.get("pedido")]
        if not pedidos:
            continue
        cabecera = p.get("nombre") or "Empresa"
        if p.get("ruc"):
            cabecera += f" (RUC {p['ruc']})"
        bloques.append((cabecera + ":\n" if varios or p.get("nombre") else "")
                       + "\n".join(f"- {x}." for x in pedidos))
    comunes = [l["pedido"] for l in (resultado.get("comun") or {}).get("requisitos", []) if l.get("pedido")]
    if comunes:
        bloques.append("Del consorcio:\n" + "\n".join(f"- {x}." for x in comunes))
    return "\n\n".join(bloques)
