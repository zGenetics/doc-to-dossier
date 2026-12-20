import re

from _extract_common import DEPARTAMENTOS, correo_hoja, normalize, set_if_present, sin_tildes


PIE_REPORTE_RE = re.compile(
    r"^\s*(P[aá]gina \d+ de \d+|Central de Consu.*|www\.sunat\.gob\.pe.*|"
    r"Desde tel[eé]fonos.*|Desde celulares.*)\s*$", re.IGNORECASE)


def _es_reporte(pages: list[str]) -> bool:
    return bool(re.search(r"Reporte de Ficha RUC", " ".join(pages[:1]), re.IGNORECASE))


def _cabecera_reporte(pages: list[str]) -> tuple[str | None, str | None]:
    lineas = [ln.strip() for ln in pages[0].splitlines()]
    try:
        inicio = next(i for i, ln in enumerate(lineas) if "Reporte de Ficha RUC" in ln)
    except StopIteration:
        return None, None
    nombre: list[str] = []
    for ln in lineas[inicio + 1:]:
        if re.fullmatch(r"\d{11}", ln):
            bloque = normalize(" ".join(nombre))
            m = re.fullmatch(r"(.+\S)\s+-\s+(\S.+)", bloque)
            if m and m.group(2).split()[0] == m.group(1).split()[0]:
                return ln, m.group(1)
            return ln, bloque or None
        if ln:
            nombre.append(ln)
    return None, None


CONSULTA_RE = re.compile(r"Resultado de la B[uú]squeda[\s\S]*N[uú]mero de RUC\s*:", re.IGNORECASE)
ETIQUETA_CONSULTA_RE = re.compile(r"^\s*([A-Za-zÁÉÍÓÚÑáéíóúñ(][^:]{2,70}):\s*(.*)$")
RUIDO_CONSULTA_RE = re.compile(r"^\s*(https?://\S+.*|\d{1,2}/\d{1,2}/\d{2},\s*\d{1,2}:\d{2}.*|"
                               r"SUNAT - Consulta RUC|©.*|Fecha consulta:.*)\s*$", re.IGNORECASE)


def _es_consulta(pages: list[str]) -> bool:
    return bool(CONSULTA_RE.search(" ".join(pages[:1])))


CABECERA_FICHA_RE = re.compile(
    r"^\s*(Reporte de Ficha RUC\s*(Lima\b.*|\d{1,2}/\d{1,2}/\d{4}.*)?|FICHA RUC\s*:\s*\d{11}\b.*)$", re.IGNORECASE)


def es_ficha_ruc(pages: list[str]) -> bool:
    if not pages:
        return False
    if _es_consulta(pages):
        return True
    lineas = [ln for ln in pages[0].splitlines() if ln.strip()][:8]
    return any(CABECERA_FICHA_RE.match(ln) for ln in lineas)


def _etiquetas_consulta(pages: list[str]) -> dict[str, str]:
    campos: dict[str, list[str]] = {}
    actual = None
    for ln in "\n".join(pages).splitlines():
        if not ln.strip() or RUIDO_CONSULTA_RE.match(ln):
            continue
        m = ETIQUETA_CONSULTA_RE.match(ln)
        if m and not m.group(2).startswith("//"):
            actual = normalize(m.group(1))
            campos[actual] = [m.group(2)] if m.group(2).strip() else []
        elif actual is not None:
            campos[actual].append(ln)
    return {k: normalize(" ".join(v)) for k, v in campos.items()}


def _parse_consulta(pages: list[str], source: str) -> dict:
    campos = _etiquetas_consulta(pages)

    def campo(patron: str) -> str | None:
        valor = next((v for k, v in campos.items() if re.fullmatch(patron, k, re.IGNORECASE)), None)
        return None if valor in (None, "", "-") else valor

    out: dict = {}
    m = re.fullmatch(r"(\d{11})\s*-\s*(.+)", campo(r"N[uú]mero de RUC") or "")
    if m:
        set_if_present(out, "ruc", m.group(1), source, "text")
        set_if_present(out, "razon_social", m.group(2), source, "text")
    tipo = campo(r"Tipo Contribuyente")
    set_if_present(out, "tipo_contribuyente", tipo, source, "text")
    if m and tipo and "PERSONA NATURAL" in tipo.upper():
        set_if_present(out, "nombre_natural", m.group(2), source, "text")
        dni = re.match(r"DNI\s+(\d{8})\b", campo(r"Tipo de Documento") or "")
        if dni:
            set_if_present(out, "dni", dni.group(1), source, "text")
            set_if_present(out, "tipo_documento", "DNI", source, "text")
    set_if_present(out, "nombre_comercial", campo(r"Nombre Comercial"), source, "text")
    set_if_present(out, "fecha_inscripcion_sunat", campo(r"Fecha de Inscripci[oó]n"), source, "text")

    domicilio = campo(r"Domicilio Fiscal")
    if domicilio:

        partes = domicilio.rsplit(" - ", 2)
        dep = next((d for d in DEPARTAMENTOS if len(partes) == 3 and
                    re.search(rf"\s{d}$", sin_tildes(partes[0]).upper())), None)
        if dep:
            direccion = partes[0][: -len(dep)].strip()
            set_if_present(out, "departamento", partes[0][-len(dep):], source, "text")
            set_if_present(out, "provincia", partes[1], source, "text")
            set_if_present(out, "distrito", partes[2], source, "text")
            domicilio = " – ".join([direccion, partes[2], partes[1], partes[0][-len(dep):]])
        set_if_present(out, "domicilio_legal", domicilio, source, "text")

    principal = re.search(r"Principal\s*-\s*(.+?)(?=\s+Secundaria\b|$)", campo(r"Actividad\(es\) Econ[oó]mica\(s\)") or "")
    set_if_present(out, "actividad_economica", principal.group(1) if principal else None, source, "text")
    return out


def parse_ficha_ruc(pages: list[str], source: str, method: str = "text") -> dict:
    if _es_consulta(pages):
        return _parse_consulta(pages, source)
    reporte = _es_reporte(pages)
    if reporte:
        pages = ["\n".join(ln for ln in pg.splitlines() if not PIE_REPORTE_RE.match(ln))
                 for pg in pages]
    text = normalize(" ".join(pages))
    out: dict = {}

    def grab(label_pat: str, stop_pat: str) -> str | None:
        m = re.search(rf"{label_pat}\s*:?\s*(.+?)(?=\s*{stop_pat})", text, re.IGNORECASE)
        return m.group(1).strip() if m else None

    if reporte:
        ruc, razon_social = _cabecera_reporte(pages)
        set_if_present(out, "ruc", ruc, source, "text")
        set_if_present(out, "razon_social", razon_social, source, "text")
        tipo_contribuyente = grab(r"C[oó]digo y descripci[oó]n de Tipo de Contribuyente",
                                  r"Fecha de Inscripci[oó]n")
        if tipo_contribuyente:

            tipo_contribuyente = re.sub(r"^\d{1,2}\s*-?\s*", "", tipo_contribuyente)
        set_if_present(out, "tipo_contribuyente", tipo_contribuyente, source, "text")
        set_if_present(out, "fecha_inscripcion_sunat",
                        grab(r"Fecha de Inscripci[oó]n", r"Fecha de Inicio de Actividades"),
                        source, "text")
        _detalle(out, grab, text, source, method)
        return out

    ruc_m = re.search(r"FICHA RUC\s*:\s*(\d{11})", text)
    set_if_present(out, "ruc", ruc_m.group(1) if ruc_m else None, source, "text")

    razon_social = grab(r"Apellidos y Nombres.{0,3}Raz[oó]n Social", r"Tipo de Contribuyente")
    set_if_present(out, "razon_social", razon_social, source, "text")
    tipo_contribuyente = grab(r"Tipo de Contribuyente", r"Fecha de Inscripci[oó]n")
    set_if_present(out, "tipo_contribuyente", tipo_contribuyente, source, "text")

    set_if_present(out, "fecha_inscripcion_sunat",
                    grab(r"Fecha de Inscripci[oó]n", r"Fecha de Inicio de Actividades"),
                    source, "text")

    if razon_social and tipo_contribuyente and "PERSONA NATURAL" in tipo_contribuyente.upper():

        set_if_present(out, "nombre_natural", razon_social, source, "text")
    _detalle(out, grab, text, source, method)
    return out


_PREFIJOS = (("Km", "KM."), ("Mz", "MZ."), ("Lote", "LOTE"), ("Dpto", "DPTO."), ("Interior", "INT."))
_ETIQUETA_NUMERACION = re.compile(
    r"(?<!\S)(?:(?P<sunat>Nro|Km|Mz|Lote|Dpto|Interior)(?=[\s:]|$)"
    r"|(?P<dos_puntos>(?i:nro|km|mz|lote|dpto|interior))(?=\s*:))\s*:?\s*")


_MAX_NUMERACION = 15


def _via_y_numeracion(text: str) -> tuple[str | None, dict[str, str]] | None:
    m = re.search(r"Tipo y Nombre V[ií]a\s*:?\s*(.*?)\s*(?=Otras Referencias|Condici[oó]n del inmueble)",
                  text, re.IGNORECASE)
    if not m or len(m.group(1)) > 200:
        return None
    bloque = m.group(1)
    etiquetas = list(_ETIQUETA_NUMERACION.finditer(bloque))
    via = (bloque[:etiquetas[0].start()] if etiquetas else bloque).strip(" :")
    partes: dict[str, str] = {}
    for i, e in enumerate(etiquetas):
        fin = etiquetas[i + 1].start() if i + 1 < len(etiquetas) else len(bloque)
        valor = bloque[e.end():fin].strip(" :")
        if valor and valor != "-" and len(valor) <= _MAX_NUMERACION:
            partes.setdefault((e.group("sunat") or e.group("dos_puntos")).capitalize(), valor)
    return (via if via and via != "-" else None), partes


def _partida_registral(text: str) -> str | None:
    bloque = re.search(r"Fecha Inscripci[oó]n RR\.?\s*PP(.*?)Origen de la Entidad", text,
                       re.IGNORECASE | re.DOTALL)
    if not bloque:
        return None
    sin_fechas = re.sub(r"\d{1,2}/\d{1,2}/\d{2,4}", " ", bloque.group(1))
    numeros = re.findall(r"(?<![\d/.-])\d{5,12}(?![\d/.-])", sin_fechas)
    return numeros[0] if len(numeros) == 1 else None


def _detalle(out: dict, grab, text: str, source: str, method: str) -> None:
    set_if_present(out, "nombre_comercial",
                    grab(r"Nombre Comercial", r"Tipo de Representaci[oó]n"),
                    source, "text")

    representacion = re.search(
        r"Tipo de Representaci[oó]n\s*:?\s*(CONJUNTA|INDIVIDUAL|SOLIDARIA|MANCOMUNADA)\b",
        text, re.IGNORECASE)
    set_if_present(out, "tipo_representacion",
                    representacion.group(1).upper() if representacion else None, source, "text")
    set_if_present(out, "partida_registral", _partida_registral(text), source, "text")
    telefono = grab(r"Tel[eé]fono M[oó]vil 1", r"Tel[eé]fono M[oó]vil 2")
    if telefono:

        telefono = re.sub(r"^\d{1,3}\s*-\s*", "", telefono)

    movil2 = grab(r"Tel[eé]fono M[oó]vil 2", r"Correo Electr[oó]nico 1")
    if movil2:
        movil2 = re.sub(r"^\d{1,3}\s*-\s*", "", movil2).strip(" :")
    if telefono and movil2 and movil2 != "-" and re.fullmatch(r"\d{6,12}", movil2) \
            and movil2 != telefono:
        set_if_present(out, "telefono", f"{telefono} / {movil2}", source, "text")
    else:
        set_if_present(out, "telefono", telefono, source, "text")
    set_if_present(out, "celular", telefono, source, method)
    fijo = grab(r"Tel[eé]fono Fijo 1", r"Tel[eé]fono Fijo 2")
    if fijo:
        fijo = re.sub(r"^\d{1,3}\s*-\s*", "", fijo)
    set_if_present(out, "telefono_fijo", fijo, source, method)

    correo = correo_hoja(grab(r"Correo Electr[oó]nico 1", r"Correo Electr[oó]nico 2"),
                         source, method)
    if correo:
        out["correo"] = correo
    set_if_present(out, "profesion",
                    grab(r"C[oó]digo de Profesi[oó]n\s*/\s*Oficio", r"Actividad de Comercio Exterior"),
                    source, "text")

    departamento = grab(r"Departamento", r"Provincia")
    provincia = grab(r"Provincia", r"Distrito")
    distrito = grab(r"Distrito", r"Tipo y Nombre Zona")
    zona = grab(r"Tipo y Nombre Zona", r"Tipo y Nombre V[ií]a")
    otras_ref = grab(r"Otras Referencias", r"Condici[oó]n del inmueble")
    numeracion = _via_y_numeracion(text)
    if numeracion is not None:
        via, partes = numeracion
        if partes.get("Nro"):
            via = f"{via} NRO. {partes['Nro']}" if via else f"NRO. {partes['Nro']}"
        piezas_via = [via] + [f"{prefijo} {partes[etiqueta]}" for etiqueta, prefijo in _PREFIJOS
                              if etiqueta in partes]
    else:

        mz = grab(r"\bMz\b", r"Lote")
        lote = grab(r"\bLote\b", r"Dpto")
        piezas_via = [grab(r"Tipo y Nombre V[ií]a", r"(?:\bNro\b|\bKm\b|\bMz\b)"),
                      f"MZ. {mz}" if mz and mz != "-" else None,
                      f"LOTE {lote}" if lote and lote != "-" else None]
    zona_lote = ", ".join(p for p in [zona, *piezas_via] if p and p != "-")
    if otras_ref and otras_ref != "-":
        zona_lote = f"{zona_lote} ({otras_ref})" if zona_lote else otras_ref
    piezas = [p for p in [zona_lote, distrito, provincia, departamento] if p and p != "-"]
    if piezas:
        set_if_present(out, "domicilio_legal", " – ".join(piezas), source, "text")
    set_if_present(out, "departamento", departamento, source, "text")
    set_if_present(out, "provincia", provincia, source, "text")
    set_if_present(out, "distrito", distrito, source, "text")

    nacionalidad = grab(r"\bNacionalidad\b", r"Pa[ií]s de procedencia")
    set_if_present(out, "nacionalidad", nacionalidad, source, "text")

    domiciliado = grab(r"Cond\.\s*Domiciliado", r"Fecha de Nacimiento")
    if nacionalidad and domiciliado and domiciliado.strip(" :").upper() == "DOMICILIADO":

        set_if_present(out, "pais_residencia", "PERÚ", source, "inferido")

    dni_m = re.search(r"Documento de Identidad\s*:\s*DNI\s*(\d{8})", text)
    set_if_present(out, "dni", dni_m.group(1) if dni_m else None, source, "text")
    if dni_m:
        set_if_present(out, "tipo_documento", "DNI", source, "text")

    set_if_present(out, "fecha_nacimiento",
                    grab(r"Fecha de Nacimiento o Inicio Sucesi[oó]n", r"Sexo"),
                    source, "text")
