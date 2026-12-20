import re

from _extract_common import normalize, set_if_present, sin_tildes


MONTO_RE = re.compile(r"(S/|SI|US\$|\$)\.?\s*(\d{1,3}(?:[ ,]\d{3})+\.\d{2}|\d+\.\d{2}|\d{1,3}(?:[ ,]\d{3})+|\d+)")


def solo_monto(texto: str | None) -> str | None:
    m = MONTO_RE.search(texto or "")
    if not m:
        return None
    simbolo = {"SI": "S/"}.get(m.group(1), m.group(1))
    cifra = re.sub(r"(?<=\d)[ ,](?=\d{3})", ",", m.group(2))
    return f"{simbolo} {cifra}"


CONSTANCIA_LABELS = [

    ("numero_contrato", r"N[uú]mero del contrato"),
    ("descripcion_objeto", r"Descripci[oó]n del objeto\b"),
    ("fecha_suscripcion", r"Fecha de suscripci[oó]n\b"),
    ("monto_contrato_consultoria", r"Monto total ejecutado\b"),
    ("plazo_original", r"Plazo original"),
    ("plazo_total", r"Total,?\s*plazo"),
    ("denominacion_obra", r"Denominaci[oó]n de la obra"),
    ("ubicacion_obra", r"Ubicaci[oó]n de la obra"),
    ("monto_total_obra", r"Monto total de la obra"),
    ("nombre_entidad", r"Nombre de la Entidad"),
    ("ruc_entidad", r"RUC\s+de\s+la\s+Entidad"),
    ("recepcion_obra", r"Fecha final\s+de la\s+consultor[ií]a\s+de obra"),

    ("_stop_adicionales", r"N[uú]mero de adicionales"),
    ("_stop_penalidades", r"\bAPLICACI[OÓ]N\b"),
]


NOISE_INLINE = re.compile(r"\s*\b(del contrato|de la obra|del proyecto|contractual)\b", re.IGNORECASE)


def clean_value(value: str, max_len: int = 220) -> str:
    value = value.strip()
    value = re.sub(r"\s+", " ", value)
    if len(value) > max_len:
        value = value[:max_len].rstrip() + " [...]"
    return value


def extract_sequential(text: str, labels: list[tuple[str, str]]) -> dict:
    positions = []
    for key, pat in labels:
        m = re.search(pat, text, re.IGNORECASE)
        if m:
            positions.append((m.start(), m.end(), key))
    positions.sort()
    out = {}
    for i, (start, end, key) in enumerate(positions):
        value_end = positions[i + 1][0] if i + 1 < len(positions) else len(text)
        value = text[end:value_end].strip(" :.-")
        if value:
            out[key] = value
    return out


def parse_experiencia(pages: list[str], source: str) -> list[dict]:
    records = []
    i = 0
    while i < len(pages):
        page = pages[i]

        starts_block = any(marker in page.upper() for marker in (
            "CONSTANCIA DE PRESTACION", "DATOS DEL CONTRATO", "DATOS DE LA", "DATOS DE LA ENTIDAD",
        ))
        if starts_block:
            block_pages = [page]
            j = i + 1
            while j < len(pages) and "CONSTANCIA DE PRESTACION" not in pages[j].upper() and (
                "DATOS DE LA" in pages[j].upper() or "DATOS DE LA ENTIDAD" in pages[j].upper()
            ):
                block_pages.append(pages[j])
                j += 1
            block_text = normalize(" ".join(block_pages))
            fields = {k: clean_value(NOISE_INLINE.sub("", v) if k in ("fecha_suscripcion", "recepcion_obra", "plazo_original", "plazo_total") else v)
                      for k, v in extract_sequential(block_text, CONSTANCIA_LABELS).items()}
            if fields.get("nombre_entidad") or fields.get("denominacion_obra"):
                plazo_m = re.search(r"(\d{1,4})", fields.get("plazo_original", ""))
                record = {}
                set_if_present(record, "entidad", fields.get("nombre_entidad"), source, "text")

                num_m = re.search(r"N[°º]\s?[\w./-]+", fields.get("numero_contrato", ""))
                numero_corto = num_m.group(0) if num_m else None
                descripcion = fields.get("descripcion_objeto")
                objeto = " — ".join(p for p in [numero_corto, descripcion] if p) or fields.get("denominacion_obra")
                set_if_present(record, "licitacion_objeto", objeto, source, "text")
                set_if_present(record, "fecha_inicio", fields.get("fecha_suscripcion"), source, "text")
                set_if_present(record, "ubicacion", fields.get("ubicacion_obra"), source, "text")
                set_if_present(record, "monto_contrato",
                                solo_monto(fields.get("monto_contrato_consultoria"))
                                or solo_monto(fields.get("monto_total_obra")),
                                source, "text")
                set_if_present(record, "monto_total_obra_referencia", solo_monto(fields.get("monto_total_obra")),
                               source, "text")
                set_if_present(record, "plazo_dias", plazo_m.group(1) if plazo_m else None, source, "text")
                if "recepcion_obra" in fields:

                    set_if_present(record, "fecha_fin", fields.get("recepcion_obra"), source, "text")
                    set_if_present(record, "avance_pct", "100", source, "inferido")
                if "CONSTANCIA DE PRESTACION" in sin_tildes(block_text).upper():

                    record["soporte_culminacion"] = {
                        "value": "CONSTANCIA DE PRESTACIÓN", "source": source, "method": "text",
                        "page": i + 1, "evidencia": "CONSTANCIA DE PRESTACION"}
                if record:
                    records.append(record)
            i = j
        else:
            i += 1
    return records


RELACION_ENTIDAD_END = 27
RELACION_OBJETO_END = 69


def parse_relacion_experiencia(pages: list[str], source: str) -> list[dict]:
    records = []
    for page in pages:
        lines = [ln.rstrip("\r") for ln in page.split("\n")]
        entidad_end, objeto_end = RELACION_ENTIDAD_END, RELACION_OBJETO_END
        start = 0
        for i, ln in enumerate(lines):
            if "PRESTO EL SERVICIO" in ln:
                start = i + 1
                break

        blocks: list[list[str]] = []
        current: list[str] = []
        seen_entidad_start = False
        for ln in lines[start:]:
            if not ln.strip():
                if current:
                    blocks.append(current)
                    current, seen_entidad_start = [], False
                continue

            if ("E-mail:" in ln or ln.strip().upper().startswith("ING.") or "CIP N" in ln
                    or ln.strip().startswith("_") or "TOTAL" in ln.upper()):
                continue

            e_head = ln[:20].strip()
            is_entidad_start = e_head.startswith("MUNICIPALIDAD") or e_head.startswith("GOBIERNO REGIONAL")
            if is_entidad_start and seen_entidad_start and current:
                blocks.append(current)
                current, seen_entidad_start = [], False
            if is_entidad_start:
                seen_entidad_start = True
            current.append(ln)
        if current:
            blocks.append(current)

        for block in blocks:
            entidad_parts, objeto_parts, tail_parts = [], [], []
            for ln in block:
                e = ln[:entidad_end].strip()
                o = ln[entidad_end:objeto_end].strip()
                t = ln[objeto_end:].strip()
                if e:
                    entidad_parts.append(e)
                if o:
                    objeto_parts.append(o)
                if t:
                    tail_parts.append(t)
            entidad = normalize(" ".join(entidad_parts))
            entidad = re.sub(r"(?<!\d)\d{1,2}(?!\d)\s*", "", entidad)

            ENTIDAD_STOPWORDS = {"DE", "LA", "LAS", "LOS", "DEL", "Y", "EL", "MI"}
            tokens = [tok for tok in entidad.split()
                      if len(tok) >= 3 or tok.upper() in ENTIDAD_STOPWORDS or tok.upper() == "MUNICIPALIDAD"]
            entidad = normalize(" ".join(tokens))

            entidad = re.sub(r"^(DE|LA|LAS|LOS|Y|EL|MI)\s+", "", entidad)
            entidad = re.sub(r"\s+(DE|LA|LAS|LOS|Y|EL|MI)$", "", entidad)
            objeto = clean_value(normalize(" ".join(objeto_parts)), max_len=160)
            tail = normalize(" ".join(tail_parts))
            fecha_m = re.search(r"\d{1,2}/\d{1,2}/\d{4}", tail)
            monto_m = re.search(r"S/\s?([\d,]+\.\d{2})", tail)
            num_m = re.search(r"N[°º]\s?[\w./-]{2,20}|\bS/N\b", tail)
            if not entidad or not fecha_m:
                continue
            record = {}
            set_if_present(record, "entidad", entidad, source, "text")
            licitacion = " — ".join(p for p in [num_m.group(0) if num_m else None, objeto] if p)
            set_if_present(record, "licitacion_objeto", licitacion, source, "text")
            set_if_present(record, "fecha_inicio", fecha_m.group(0), source, "text")
            set_if_present(record, "monto_contrato", f"S/ {monto_m.group(1)}" if monto_m else None, source, "text")
            set_if_present(record, "avance_pct", "100", source, "inferido")
            records.append(record)
    return records


def derive_ubicacion_from_entidad(entidad: str) -> str | None:
    m = re.search(
        r"MUNICIPALIDAD\s+(?:PROVINCIAL|DISTRITAL)\s+DE\s+(.+)|GOBIERNO\s+REGIONAL\s+DE\s+(.+)",
        entidad, re.IGNORECASE,
    )
    if not m:
        return None
    return (m.group(1) or m.group(2)).strip()


def merge_experiencia(relacion: list[dict], constancias: list[dict]) -> list[dict]:
    from _list_merge import combinar_listas
    versiones = combinar_listas("experiencia_ejecutadas", [("relacion", relacion), ("constancias", constancias)])
    merged = []
    for rec in [fila for version in versiones for fila in version]:
        if rec in merged:
            continue
        entidad_val = rec.get("entidad", {}).get("value", "")
        ubicacion = derive_ubicacion_from_entidad(entidad_val)
        if ubicacion:
            set_if_present(rec, "ubicacion", ubicacion, "entidad (inferido)", "inferido")
        merged.append(rec)
    return merged
