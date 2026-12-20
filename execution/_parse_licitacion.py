import re

from _derivados import ubigeo_de_domicilio, sin_encabezado_emergencia
from _extract_common import correo_hoja, departamento_al_inicio, normalize, set_if_present


_MONEDA = r"(?:S/\.?|US\$|USD|PEN|\$)"
_MONTO = rf"{_MONEDA}(?:\s|\u00a0)*[\d,']+\.\d{{2}}"


def _monto_etiquetado(norm: str, etiqueta: str) -> str | None:
    m = re.search(rf"{etiqueta}\s*:?(?:\s|\u00a0)*(?:[5$]\s*(?=S/))?({_MONTO})", norm, re.IGNORECASE)
    return m.group(1) if m else None


def separar_reporte_y_acta(pages: list[str], tipo: str) -> tuple[list[str], list[str]]:
    es_reporte = [any("REPORTE DE OTORGAMIENTO" in normalize(l).upper() for l in p.splitlines()[:8])
                  for p in pages]
    if not any(es_reporte):
        es_reporte = [tipo == "reporte_otorgamiento"] * len(pages)
    reporte = [p if r else "" for p, r in zip(pages, es_reporte)]
    acta = ["" if r else p for p, r in zip(pages, es_reporte)]
    return reporte, acta


def _ubicacion_de_obra(texto: str) -> str | None:
    partes = ubigeo_de_domicilio(texto)
    if partes is None:
        return None
    distrito, provincia, departamento = (p.title() for p in partes)
    return f"Distrito de {distrito}, Provincia de {provincia}, Departamento de {departamento}"


def parse_reporte_otorgamiento(pages: list[str], source: str) -> dict:
    out: dict = {}
    raw = "\n".join(pages)
    norm = normalize(" ".join(pages))
    items = items_del_reporte(raw, source)
    if len(items) >= 2:
        out["_items_buena_pro"] = items
    else:
        referencial = _monto_etiquetado(norm, r"VALOR\s+REFERENCIAL")
        adjudicado = _monto_etiquetado(norm, r"MONTO\s+ADJUDICADO")
        set_if_present(out, "obra_monto_referencial", referencial, source, "regex")
        set_if_present(out, "obra_monto_contrato", adjudicado, source, "regex")
        if not adjudicado and items and items[0]["adjudicado"] and items[0]["rucs"]:

            out["_items_buena_pro"] = items

    nomenclatura_m = re.search(r"Nomenclatura\s*:\s*([^\r\n]+)", raw, re.IGNORECASE)
    nomenclatura = None
    if nomenclatura_m:
        nomenclatura = normalize(re.split(
            r"\s+(?:Nro\.?\s+de\s+convocatoria|Objeto\s+de\s+contrataci[oó]n|"
            r"Descripci[oó]n\s+del\s+objeto)\s*:",
            nomenclatura_m.group(1), maxsplit=1, flags=re.IGNORECASE)[0])
    set_if_present(out, "obra_nomenclatura_proceso",
                    nomenclatura, source, "regex")
    tipo = re.search(r"(?im)^\s*Objeto de contrataci[oó]n[ \t]*:[ \t]*"
                     r"(Obras?|Bienes|Servicios?|Consultor[ií]a(?: de obras?)?)[ \t]*$", raw)
    set_if_present(out, "obra_objeto", tipo.group(1) if tipo else None, source, "regex")
    descripcion_cabecera = re.search(
        r"(?ims)^[ \t]*Descripci[oó]n del objeto[ \t]*:[ \t]*(.{20,1500}?)"
        r"(?=\n\s*Nro\.?\s*Item\s*:)", raw)
    if descripcion_cabecera:
        set_if_present(out, "obra_denominacion",
                       sin_cola_meta_cui(normalize(descripcion_cabecera.group(1))), source, "regex")

    objeto_m = re.search(r"Descripci[oó]n del objeto\s*:(.+?)(?=Nro\.?\s*Item\s*:|$)", norm,
                         re.IGNORECASE)
    set_if_present(out, "obra_ubicacion",
                    _ubicacion_de_obra(objeto_m.group(1)) if objeto_m else None,
                    source, "regex_bestguess")
    return out


_RE_RUC_NOMBRE = re.compile(r"(\d{11})-(.+?)(?=\s{2,}|$)")


def _descripcion_del_item(lineas: list[str]) -> str | None:
    for i, linea in enumerate(lineas):
        m = re.search(r"Descripci[oó]n del\s+(?=\S)", linea)
        if not m:
            continue
        col = m.end()
        partes = [re.split(r"\s{2,}", linea[col:].strip(), maxsplit=1)[0]]
        for siguiente in lineas[i + 1:]:
            if not siguiente.strip():
                continue
            if siguiente[:col].strip():
                break
            partes.append(re.split(r"\s{2,}", siguiente[col:].strip(), maxsplit=1)[0])
        return " ".join(p for p in partes if p) or None
    return None


def items_del_reporte(raw: str, source: str) -> list[dict]:
    items: list[dict] = []
    for bloque in re.split(r"(?=Nro\.?\s*Item\s*:)", raw):
        numero = re.match(r"Nro\.?\s*Item\s*:\s*(\d+)", bloque)
        if not numero:
            continue
        lineas = bloque.splitlines()
        plano = normalize(bloque)
        referencial = _monto_etiquetado(plano, r"VALOR\s+REFERENCIAL")

        cabecera = next((i for i, l in enumerate(lineas)
                         if re.search(r"Nombre o Raz[oó]n Social", l)), None)
        filas = lineas[cabecera + 1:] if cabecera is not None else []
        primera = next((l for l in filas if _RE_RUC_NOMBRE.search(l)), "")
        ganador = _RE_RUC_NOMBRE.search(primera)
        rucs = {m.group(1) for m in _RE_RUC_NOMBRE.finditer(primera)}
        if ganador and "CONSORCIO" in ganador.group(2).upper():
            continuacion = filas[filas.index(primera) + 1:]
            for linea in continuacion:
                miembro = _RE_RUC_NOMBRE.search(linea)
                if miembro is None:
                    continue
                if miembro.start() <= ganador.start():
                    break
                rucs.add(miembro.group(1))
        monto_m = re.search(rf"\s\d+\.\d\s+((?:{_MONEDA}\s*)?\d[\d,]*(?:\.\d+)?)\s*$", primera)
        items.append({
            "documento": "reporte", "item": int(numero.group(1)), "source": source,
            "descripcion": _descripcion_del_item(lineas),
            "referencial": referencial,
            "adjudicado": monto_m.group(1) if monto_m else None,
            "postor": ganador.group(2).strip() if ganador else None,
            "rucs": sorted(rucs),
        })
    return items


def _tabla_adjudicados(texto: str, source: str, pagina: int) -> list[dict]:
    cabecera = re.search(r"(?im)^\s*N[°º.]\s+POSTOR\s+[ÍI]TEM\s+MONTO\b[^\n]*", texto)
    if not cabecera:
        return []
    fila = re.compile(rf"^\s*\d+\s+(?:(\S.*?)\s{{2,}})?(\d+)\s+({_MONTO})"
                      r"\s+\d+\s+ADJUDICADO\s*$", re.IGNORECASE)
    salida = []
    for linea in texto[cabecera.end():].splitlines():
        if re.match(r"\s*(?:\d+\s+)?(?:BASE LEGAL|ACUERDO)\b", linea, re.IGNORECASE):
            break
        m = fila.match(linea)
        if m:
            identidad = m.group(1) or ""
            rucs = re.findall(r"\b\d{11}\b", identidad)
            postor = normalize(re.sub(r"\b\d{11}\b", " ", identidad)).strip(" -")
            salida.append({"documento": "acta", "item": int(m.group(2)), "source": source,
                           "page": pagina, "descripcion": None, "referencial": None,
                           "adjudicado": m.group(3), "postor": postor or None, "rucs": rucs})
    return salida


def items_del_acta(pages: list[str], source: str) -> list[dict]:
    items: list[dict] = []
    item_re = re.compile(r"^\s*(?:N(?:RO\.?|[°º])\s*(?:DE\s+)?)?[ÍI]TEM\s*(?:N[°º.]\s*)?(\d+)\b[.\s:–-]*([^\r\n]*)",
                         re.IGNORECASE | re.MULTILINE)
    for pagina, texto in enumerate(pages, start=1):
        tabla = _tabla_adjudicados(texto, source, pagina)
        if tabla:
            items.extend(tabla)
            continue
        encabezados = list(item_re.finditer(texto))
        if not encabezados:
            anterior = re.search(r"\bITEM\s+(\d+)\.\s*(.+?),\s*en ese sentido",
                                 texto, re.IGNORECASE)
            encabezados = [anterior] if anterior else []
        for i, encabezado in enumerate(encabezados):
            fin = encabezados[i + 1].start() if i + 1 < len(encabezados) else len(texto)
            bloque = texto[encabezado.end():fin]
            plano = normalize(bloque)
            referencial = _monto_etiquetado(plano, r"VALOR\s+REFERENCIAL")
            datos = re.split(r"(?im)^\s*\d*\s*(?:BASE LEGAL|ACUERDO)\b", bloque)[0]
            ganador = re.search(r"(?im)^\s*(?:POSTOR(?:\s+(?:GANADOR|ADJUDICADO))?|GANADOR|ADJUDICATARIO)"
                                r"\s*:\s*([^\r\n]+)", datos)
            cabecera = re.search(r"(?im)^.*\bMONTO\s+ADJUDICADO\b[^\r\n]*$", datos)
            zona = datos[cabecera.end():] if cabecera else ""
            fila = next((l for l in zona.splitlines() if re.search(_MONTO, l)), "")
            adjudicado = _monto_etiquetado(plano, r"MONTO\s+ADJUDICADO")
            if not adjudicado and (monto := re.search(_MONTO, fila)):
                adjudicado = monto.group(0)
            if not adjudicado:
                adjudicado = _adjudicado_por_cercania(plano, referencial)
            identidad = ganador.group(1) if ganador else fila
            if not ganador and not re.search(r"[A-ZÁÉÍÓÚÑ]", re.sub(_MONTO, "", fila), re.IGNORECASE):
                if "CONSORCIO" in zona.upper():
                    identidad = zona
            rucs = re.findall(r"\b\d{11}\b", identidad)
            postor = normalize(re.sub(r"\b\d{11}\b", " ", re.sub(_MONTO, " ", identidad)))
            descripcion = re.split(r",\s*en ese sentido", encabezado.group(2), flags=re.IGNORECASE)[0]
            items.append({"documento": "acta", "item": int(encabezado.group(1)), "source": source,
                          "page": pagina, "descripcion": descripcion.strip() or None,
                          "referencial": referencial, "adjudicado": adjudicado,
                          "postor": postor or None, "rucs": rucs})
    return items


def _departamento(resto: str) -> str | None:
    primera = re.match(r"[^\s,.-]+", resto)
    return departamento_al_inicio(resto) or (primera.group(0) if primera else None)


def _adjudicado_por_cercania(norm: str, referencial: str | None) -> str | None:
    ref = re.sub(r"\D", "", referencial or "")
    for ancla in re.finditer(r"OTORGA(?:R)?\s+LA\s+BUENA\s+PRO|ADJUDICAD[OA]", norm, re.IGNORECASE):
        for m in re.finditer(_MONTO, norm[ancla.end():ancla.end() + 560]):
            if m.start() > 500:
                break
            if re.sub(r"\D", "", m.group(0)) != ref:
                return m.group(0)
    return None


def parse_acta_buena_pro(pages: list[str], source: str) -> dict:
    out: dict = {}
    raw = " ".join(pages)
    norm = normalize(raw)

    entidad_m = re.search(r"\ben la oficina de abastecimiento de (?:la|el)\s+"
                          r"((?:municipalidad|gobierno regional)\s+[^,]{4,90}),", norm, re.IGNORECASE)
    if entidad_m is None:
        entidad_m = re.search(r"\b(MUNICIPALIDAD[ A-ZÁÉÍÓÚÑ]+|GOBIERNO REGIONAL[ A-ZÁÉÍÓÚÑ]+)", raw)
    entidad = entidad_m.group(1).strip().upper() if entidad_m else None
    if entidad and not re.search(r"\b(?:DE|DEL|LA|EL)$", entidad):
        set_if_present(out, "beneficiario_nombre_entidad", entidad, source, "regex_bestguess")

    dir_m = re.search(r"sito en\s+(.+?),\s*en el Distrito de\s+([^,]+),\s*Provincia de\s+([^,]+),\s*Departamento de\s+",
                       norm, re.IGNORECASE)
    departamento = _departamento(norm[dir_m.end():]) if dir_m else None
    if dir_m and departamento:
        set_if_present(out, "beneficiario_direccion",
                        f"{dir_m.group(1)} – Distrito de {dir_m.group(2)} – Provincia de {dir_m.group(3)} – Departamento de {departamento}",
                        source, "regex_bestguess")

    ubic_m = re.search(r"Distrito de ([^,]+),\s*Provincia de ([^,]+),\s*Departamento de\s+",
                       norm, re.IGNORECASE)
    departamento = _departamento(norm[ubic_m.end():]) if ubic_m else None
    if ubic_m and departamento:
        set_if_present(out, "obra_ubicacion",
                        f"Distrito de {ubic_m.group(1)}, Provincia de {ubic_m.group(2)}, Departamento de {departamento}",
                        source, "regex_bestguess")
    else:

        objeto_m = re.search(r"referido a\b(.{0,1500})", norm, re.IGNORECASE)
        set_if_present(out, "obra_ubicacion",
                        _ubicacion_de_obra(objeto_m.group(1)) if objeto_m else None,
                        source, "regex_bestguess")

    items = items_del_acta(pages, source)
    if len({it["item"] for it in items}) >= 2:

        out["_items_buena_pro"] = items
    else:
        referencial = _monto_etiquetado(norm, r"VALOR\s+REFERENCIAL")
        adjudicado = _monto_etiquetado(norm, r"MONTO\s+ADJUDICADO")
        metodo_adjudicado = "regex"
        if not adjudicado:
            adjudicado = _adjudicado_por_cercania(norm, referencial)
            metodo_adjudicado = "regex_bestguess"
        set_if_present(out, "obra_monto_referencial", referencial, source, "regex")
        set_if_present(out, "obra_monto_contrato", adjudicado, source, metodo_adjudicado)

    plazo_m = re.search(r"(\d{1,4})\s*D[IÍ]AS\s*CALENDARIO", norm, re.IGNORECASE)
    set_if_present(out, "obra_plazo_dias", plazo_m.group(1) if plazo_m else None, source, "regex_bestguess")

    return out


_ETIQUETA = (r"(?:Nombre|RUC|Domicilio\s+legal|Direcci[oó]n\s+legal|Direcci[oó]n"
             r"|Tel[eé]fono|Fax|Correo\s+electr[oó]nico|Correo|P[aá]gina\s+web|\d+\.\d+\.?)")


def _bloque_entidad(norm: str) -> str | None:
    for m in re.finditer(r"RUC\s*N?[°ºo?*]{0,2}\s*:?\s*\d{11}", norm, re.IGNORECASE):
        ventana = norm[max(0, m.start() - 400):m.end() + 400]
        if re.search(r"Domicilio\s+legal|Correo\s+electr[oó]nico", ventana, re.IGNORECASE):
            return ventana
    return None


def _campos_etiquetados(ventana: str) -> dict[str, str]:
    out: dict[str, str] = {}
    patron = rf"({_ETIQUETA})\s*N?[°ºo?*]{{0,2}}\s*:?\s*(.*?)(?=\s+{_ETIQUETA}\b|\s*$)"
    for m in re.finditer(patron, ventana, re.IGNORECASE):
        clave = re.sub(r"\s+", " ", m.group(1)).strip().lower()
        valor = m.group(2).strip()
        if valor:
            out[clave] = valor
    return out


def parse_bases_integradas(pages: list[str], source: str) -> dict:
    out: dict = {}
    norm = normalize(" ".join(pages))

    ventana = _bloque_entidad(norm)
    campos = _campos_etiquetados(ventana) if ventana else {}

    ruc_m = re.search(r"RUC\s*N?[°ºo?*]{0,2}\s*:?\s*(\d{11})", ventana or norm, re.IGNORECASE)
    set_if_present(out, "beneficiario_ruc_entidad", ruc_m.group(1) if ruc_m else None, source, "ocr")

    set_if_present(out, "beneficiario_nombre_entidad", campos.get("nombre"), source, "ocr")
    direccion = campos.get("domicilio legal") or campos.get("direccion legal")
    if direccion:
        direccion = re.split(r"\s+PROCEDIMIENTO\s+DE\s+SELECCI[OÓ]N\s+NO\s+COMPETITIVO\b",
                             direccion, maxsplit=1, flags=re.IGNORECASE)[0]
    set_if_present(out, "beneficiario_direccion", direccion, source, "ocr")

    tel = campos.get("telefono") or campos.get("teléfono") or ""
    tel_m = _TELEFONO.search(tel)
    set_if_present(out, "beneficiario_telefono", " ".join(tel_m.group(0).split()) if tel_m else None,
                   source, "ocr")

    tokens = (campos.get("correo electronico") or campos.get("correo electrónico")
              or campos.get("correo") or "").split(" ")

    correo = correo_hoja(tokens[0], source, "ocr") or correo_hoja(" ".join(tokens[:2]),
                                                                    source, "ocr")
    if correo:
        out["beneficiario_correo"] = correo

    set_if_present(out, "obra_plazo_dias", _plazo(norm), source, "ocr")

    monto_m = re.search(r"cuant[ií]a de la contrataci[oó]n asciende a la suma de\s*"
                        r"(S/\.?\s?[\d,']+\.\d{2})", norm, re.IGNORECASE)
    set_if_present(out, "obra_monto_referencial", monto_m.group(1) if monto_m else None, source, "ocr")

    set_if_present(out, "obra_denominacion", _denominacion(norm), source, "ocr")

    return out


def _denominacion(norm: str) -> str | None:
    m = re.search(r"responsable de supervisar la ejecuci[oó]n del Proyecto\s+(.+?)\.\s*CUI",
                  norm, re.IGNORECASE)
    if m:
        return sin_cola_meta_cui(m.group(1))

    for m in re.finditer(r"OBJETO DE LA CONVOCATORIA\s+(.+?)(?=\s+\d+\.\d+\.)", norm, re.IGNORECASE):
        bloque = m.group(1).strip()

        if sum(c.isalpha() for c in bloque) < 20 or re.search(r"\.{4,}|…{2,}", bloque):
            continue
        if ":" in bloque:
            bloque = bloque.rsplit(":", 1)[1].strip()
        bloque = re.sub(r"^El presente procedimiento de selecci[oó]n tiene por objeto la contrataci[oó]n\s*\.\s*",
                        "", bloque, flags=re.IGNORECASE)
        return sin_cola_meta_cui(sin_encabezado_emergencia(bloque))
    return None


_TELEFONO = re.compile(r"\(\s*0?\d{1,2}\s*\)\s*\d{3}[\s-]?\d{3,4}(?!\d)"
                       r"|(?<!\d)0\d{1,2}[\s-]\d{6,7}(?!\d)"
                       r"|(?<!\d)9\d{2}[\s-]?\d{3}[\s-]?\d{3}(?!\d)"
                       r"|(?<!\d)\d{6,9}(?!\d)")

_PLAZO = re.compile(r"plazo de\s+[A-Za-zÁÉÍÓÚÑ ]+\((\d{1,4})\)\s*d[ií]as calendario", re.IGNORECASE)
_ENCABEZADO_PLAZO = re.compile(r"PLAZO DE (?:EJECUCI|PRESTACI|ENTREGA)", re.IGNORECASE)


def _plazo(norm: str) -> str | None:
    frases = list(_PLAZO.finditer(norm))
    for m in frases:
        if _ENCABEZADO_PLAZO.search(norm[max(0, m.start() - 300):m.end()]):
            return m.group(1)
    return frases[0].group(1) if frases else None


_COLA_META_CUI_RE = re.compile(
    r"\s*[-\u2013;,.]?\s*(?:CON\s+)?(?:META|CUI)\b.*$", re.IGNORECASE)


def sin_cola_meta_cui(texto: str) -> str | None:
    texto = _COLA_META_CUI_RE.sub("", texto.strip())
    return texto.strip(" \"\u201c\u201d;,-") or None
