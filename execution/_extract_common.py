import re

def normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def sin_tildes(text: str) -> str:
    tabla = str.maketrans("ÁÉÍÓÚÜÑáéíóúüñ", "AEIOUUNaeiouun")
    return text.translate(tabla)

DEPARTAMENTOS = ("AMAZONAS", "ANCASH", "APURIMAC", "AREQUIPA", "AYACUCHO", "CAJAMARCA", "CALLAO",
                 "CUSCO", "HUANCAVELICA", "HUANUCO", "ICA", "JUNIN", "LA LIBERTAD", "LAMBAYEQUE",
                 "LIMA", "LORETO", "MADRE DE DIOS", "MOQUEGUA", "PASCO", "PIURA", "PUNO",
                 "SAN MARTIN", "TACNA", "TUMBES", "UCAYALI")


def departamento_al_inicio(texto: str) -> str | None:
    plano = sin_tildes(texto).upper()
    for dep in sorted(DEPARTAMENTOS, key=len, reverse=True):
        if re.match(rf"{dep}(?![A-Z])", plano):
            return texto[:len(dep)]
    return None


_SEPARADORES = " :.-\u2013\u2014"


_SIGLA_FINAL = re.compile(r"(?:(?<![^\W\d_])[^\W\d_]\.){2,}$|(?<![^\W\d_])(?:LTDA|CIA|INC|CORP)\.$",
                          re.IGNORECASE)


def V(value: str | None, source: str, method: str):
    if value is None:
        return None
    limpio = value.strip(_SEPARADORES)
    if not limpio:
        return None
    if _SIGLA_FINAL.search(value.rstrip(_SEPARADORES.replace(".", ""))):
        limpio += "."
    return {"value": limpio, "source": source, "method": method}


def set_if_present(target: dict, key: str, value, source: str, method: str):
    v = V(value, source, method)
    if v is not None:
        target[key] = v


_LOCAL = r"[A-Za-z0-9._%+-]+"
_DOMINIO = r"[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}"
CORREO_RE = re.compile(rf"^{_LOCAL}@{_DOMINIO}$")


_ARROBA_OCR = "QOE0©® "


def correo_hoja(texto: str | None, source: str, method: str) -> dict | None:
    if not texto:
        return None
    texto = texto.strip()
    if CORREO_RE.match(texto):
        return V(texto, source, method)
    candidatos = []
    for i, ch in enumerate(texto):
        if ch not in _ARROBA_OCR or i == 0:
            continue
        local, dominio = texto[:i], texto[i + 1:]
        if re.fullmatch(_LOCAL, local) and re.fullmatch(_DOMINIO, dominio):
            candidatos.append(f"{local}@{dominio}")
    if len(candidatos) != 1:
        return None
    return V(candidatos[0], f"{source} (@ corregido del OCR)", "inferido")
