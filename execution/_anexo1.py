import re
import unicodedata

CORREO = re.compile(r"^[\w.+-]+@[\w-]+(\.[\w-]+)+$")

PROCESO_LEGIBLE = re.compile(r"\d{1,3}\s*-\s*\d{4}")


CELULAR = re.compile(r"(?<!\d)9\d{2}[ -]?\d{3}[ -]?\d{3}(?!\d)")
FIJO = re.compile(r"(?<!\d)0?\d{6,7}(?!\d)")


ETIQUETA_TELEFONO = r"\bT?EL(?:[EÉ]FONO\S*|\s*\(\s*S?\s*\))"


MYPE = re.compile(r"MYPE\S*\s+[!I1l]?S[SIÍ1l!]?\s*\(?\s*([xX×]?)\s*\)?\s*N[O0]\s*\(?\s*([xX×]?)\s*\)?", re.I)

DESTINATARIO = re.compile(r"^(EVALUA\w*|COMIT[EÉ]\s+DE\s+SELECCI\w*|[OÓ]RGANO\s+ENCARGADO.*|SE[ÑN]ORES?:?)$", re.I)


def sin_tildes_mayus(texto: str) -> str:
    texto = unicodedata.normalize("NFKD", texto.upper())
    return "".join(c for c in texto if not unicodedata.combining(c))


def limpiar_ocr(texto: str) -> str:
    return unicodedata.normalize("NFC", texto.replace("¡", "i"))


def ruc_ok(ruc: str) -> bool:
    if not re.fullmatch(r"(10|15|17|20)\d{9}", ruc):
        return False
    suma = sum(int(d) * w for d, w in zip(ruc[:10], (5, 4, 3, 2, 7, 6, 5, 4, 3, 2)))
    return (11 - suma % 11) % 10 == int(ruc[10])


def detectar_inicio(texto: str) -> bool:
    t = sin_tildes_mayus(limpiar_ocr(texto))
    return bool(re.search(r"DATOS\s+DEL\s*POSTOR", t)
                and re.search(r"RAZON\s+SOCIAL|DOMICILIO\s+LEGAL|CORREO\s+ELECTRONICO", t))


def detectar_cierre(texto: str) -> bool:
    return bool(re.search(r"AUTORIZO\s+QUE\s+SE\s+NOTIFI", sin_tildes_mayus(limpiar_ocr(texto))))


def es_plantilla_en_blanco(texto: str) -> bool:
    return "[CONSIGNAR" in sin_tildes_mayus(texto) or "[……" in texto or "[....." in texto


def _campo(bloque: str, etiqueta: str, hasta: str = r"\n") -> str:
    m = re.search(etiqueta + r"\s*[:;.]?\s*(.+?)\s*(?:" + hasta + ")", bloque, re.I | re.S)
    return " ".join(m.group(1).split()) if m else ""


def empresa(bloque: str) -> dict:
    avisos = []
    lineas = bloque.split("\n")
    etiquetas = [i for i, l in enumerate(lineas)
                 if re.search(r"Raz[oó0]n\s+Social|Nombre,?\s+Denominaci[oó0]n", l, re.I)]

    desde = etiquetas[-1] + 1 if etiquetas else 0
    i_ruc = next((i for i, l in enumerate(lineas) if i >= desde and re.search(r"\bRUC\b", l, re.I)), None)
    razon = ""

    for i in etiquetas:
        valor = re.sub(r".*Raz[oó0]n\s+Social\s*:?|Nombre,?\s+Denominaci[oó0]n\s+[o0]\b", "",
                       lineas[i], flags=re.I).strip(" :")
        if valor:
            razon = re.sub(r"\s+\d$", "", valor)
            break

    domicilio = ""
    if etiquetas and i_ruc is not None and i_ruc > etiquetas[-1]:
        domicilio = " ".join(re.sub(r"Domicilio\s+Legal\s*:?", "", " ".join(lineas[etiquetas[-1] + 1:i_ruc]),
                                    flags=re.I).split())
    m = re.search(r"\bRUC\W*((?:\d[\s'.]?){11})", bloque)
    ruc = re.sub(r"\D", "", m.group(1)) if m else ""
    if not ruc_ok(ruc):
        avisos.append("RUC no legible o no válido")
        ruc = ""
    telefono = _campo(bloque, ETIQUETA_TELEFONO)
    numeros = CELULAR.findall(telefono) or FIJO.findall(telefono)
    telefonos = " / ".join(re.sub(r"\D", "", n) for n in numeros)
    if not telefonos:
        avisos.append("sin teléfono legible")
    correo = _campo(bloque, r"Correo\s+electr[oó0]nico(?!\s+com)", r"\s|\n").strip(".,;")
    if not CORREO.match(correo):
        avisos.append("correo ilegible")
        correo = ""
    m = MYPE.search(bloque)
    mype =("SI" if m.group(1) else "NO" if m.group(2) else "") if m else ""
    if not mype:
        avisos.append("MYPE sin marcar o ilegible")
    return {"razon_social": razon, "ruc": ruc, "telefonos": telefonos, "correo": correo,
            "domicilio": domicilio, "mype": mype, "avisos": avisos}


def _proceso(t: str) -> str:
    m = re.search(r"SE[ÑN]ORES?:?\s*\n(.*?)(?:\n\s*Presente|\n\s*E[lI1]\s*que)", t, re.I | re.S)
    if not m:
        return ""
    for linea in m.group(1).split("\n"):
        linea = " ".join(linea.split())
        if linea and not DESTINATARIO.match(linea):
            return linea
    return ""


def parsear_anexo(texto: str) -> dict:
    t = limpiar_ocr(texto)
    consorcio = bool(re.search(r"POSTOR\s+EN\s+CONSORCIO|consorciado", t, re.I))
    proceso = _proceso(t)
    representante = _campo(t, r"E[lI1]\s*que\s+(?:se\s+)?suscribe\s*,?",
                           r",|\s+identificad|\s+postor|\s+representante")
    m = re.search(r"representante\s+com[uú]n\s+del?\s+(CONSORCIO\s+[^,\n]+)", t, re.I)
    nombre_consorcio = " ".join(m.group(1).split()).rstrip(". ") if consorcio and m else ""
    correo_comun = ""
    if consorcio:
        correo_comun = _campo(t, r"Correo\s+electr[oó0]nico\s+com[uú]n\s+del\s+consorcio", r"\s|\n")
        correo_comun = correo_comun if CORREO.match(correo_comun) else ""
    bloques = re.split(r"Datos\s+del\s+consorciado\s*\w*", t, flags=re.I)[1:] if consorcio else [t]
    empresas = [empresa(b) for b in bloques]
    avisos = [] if PROCESO_LEGIBLE.search(proceso) else ["proceso ilegible, confirmar en la página"]
    if consorcio:
        tipo = "CONSORCIO"
    elif empresas and empresas[0]["ruc"].startswith("10"):
        tipo = "PERSONA NATURAL"
    elif empresas and empresas[0]["ruc"]:
        tipo = "PERSONA JURIDICA"
    else:
        tipo = "NO DETERMINADO"
    return {"tipo": tipo, "proceso": proceso, "representante": representante,
            "rol_representante": "Común" if consorcio else "Legal",
            "consorcio": nombre_consorcio, "correo_comun": correo_comun,
            "empresas": empresas, "avisos": avisos}


def cruzar(principal: dict, control: dict) -> None:
    for k in ("representante", "proceso"):
        if control[k] and not principal[k]:
            principal["avisos"].append(f"{k}: solo la lectura de control lo trae ({control[k]})")
    for a, b in zip(principal["empresas"], control["empresas"]):
        for k, nombre in (("ruc", "RUC"), ("telefonos", "teléfono"), ("correo", "correo")):
            if b[k] and a[k] and b[k] != a[k]:
                a["avisos"].append(f"{nombre}: las dos lecturas discrepan ({a[k]} / {b[k]})")
            elif b[k] and not a[k]:
                a["avisos"].append(f"{nombre}: solo la lectura de control lo trae ({b[k]})")


_PUNTO = r"\.?\s?"
FORMA_SOCIETARIA = re.compile(
    r"[\s,.-]*\b(?:"
    + "|".join(_PUNTO.join(letras) for letras in ("SAC", "SAA", "SCRL", "SRL", "EIRL", "SA"))
    + r"|SOCIEDAD\s+ANONIMA(?:\s+(?:CERRADA|ABIERTA))?"
    r"|SOCIEDAD\s+(?:COMERCIAL\s+)?DE\s+RESPONSABILIDAD\s+LIMITADA"
    r"|EMPRESA\s+INDIVIDUAL\s+DE\s+RESPONSABILIDAD\s+LIMITADA"
    r")\.?\s*$")


def nombre_postor(anexo: dict, largo: int = 40) -> str | None:
    if anexo.get("tipo") == "CONSORCIO":
        nombre = (anexo.get("consorcio") or "").strip()
        if nombre and "CONSORCIO" not in sin_tildes_mayus(nombre):
            nombre = f"CONSORCIO {nombre}"
    else:
        empresas = anexo.get("empresas") or []
        nombre = (empresas[0].get("razon_social") or "").strip() if empresas else ""
    nombre = re.sub(r"[^\w\s.&-]", "", sin_tildes_mayus(nombre))
    nombre = re.sub(r"\s+", " ", FORMA_SOCIETARIA.sub("", nombre)).strip(" .,-")
    if len(nombre) > largo:
        nombre = nombre[:largo].rsplit(" ", 1)[0].strip(" .,-")
    return nombre or None
