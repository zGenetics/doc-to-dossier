import datetime as dt
import re

from _extract_common import V, normalize

ESTADO_CIVIL_RE = re.compile(r"\b(SOLTER[OA]|CASAD[OA]|DIVORCIAD[OA]|VIUD[OA])\b")


NUMERO_DNI_RE = re.compile(r"(?<!\d)\d{8}(?!\d)")


def numeros_cui(texto: str) -> list[str]:
    norm = "\n".join(normalize(linea).upper() for linea in texto.splitlines())
    patrones = (r"\bCUI\b\s*[:.\-]?\s*(\d{8})(?!\d)",
                r"(?<!\d)(\d{8})\s*-\s*\d[^\n]{0,100}\n[^\n]{0,20}\bCUI\b")
    return list(dict.fromkeys(m.group(1) for patron in patrones for m in re.finditer(patron, norm)))


_ETIQUETAS = r"(?:ESTADO\s+CIVIL|SEXO|NACIONALIDAD|FECHA\s+DE\s+(?:NACIMIENTO|EMISI[OÓ]N))"

_VENTANA = r"(?:(?!%s)\S+\s+){0,3}?" % _ETIQUETAS


ESTADO_CIVIL_LETRA_RE = re.compile(r"ESTADO\s+CIVIL\s+(?:%s\s+)*%s([SCVD8])(?![A-Z0-9])"
                                   % (_ETIQUETAS, _VENTANA))


ESTADO_CIVIL_LETRA_ANTES_RE = re.compile(r"(?<![A-Z0-9])([SCVD8])\s+ESTADO\s+CIVIL\b")
LETRA_CONFUSA = {"8": "S"}
SEXO_LETRA_RE = re.compile(r"SEXO\s+(?:%s\s+)*%s([MF])(?![A-LN-Z0-9])" % (_ETIQUETAS, _VENTANA))
SEXO_PALABRA_RE = re.compile(r"\b(MASCULINO|FEMENINO)\b")

LETRA_A_ESTADO = {"S": "SOLTER", "C": "CASAD", "V": "VIUD", "D": "DIVORCIAD"}


CAMPOS_DNI = ("estado_civil", "fecha_nacimiento", "sexo")
GENERO = {"M": "O", "F": "A"}


MRZ_L1_RE = re.compile(r"PER(\d{8})<(\d)")
MRZ_L2_RE = re.compile(r"(?<!\d)(\d{6})(\d)([MF])(\d{6})(\d)(?=[^\d\s]{3})")


def control_icao(campo: str) -> int:
    total = 0
    for i, ch in enumerate(campo):
        if ch.isdigit():
            valor = int(ch)
        elif ch == "<":
            valor = 0
        else:
            valor = ord(ch.upper()) - ord("A") + 10
        total += valor * (7, 3, 1)[i % 3]
    return total % 10


def _fecha_mrz(aammdd: str, siglo_pivote: int | None) -> str | None:
    aa, mm, dd = int(aammdd[:2]), int(aammdd[2:4]), int(aammdd[4:])
    anio = 2000 + aa
    if siglo_pivote is not None and aa > siglo_pivote:
        anio = 1900 + aa
    try:
        return dt.date(anio, mm, dd).strftime("%d/%m/%Y")
    except ValueError:
        return None


def _linea2(m: re.Match, hoy: dt.date) -> dict:
    nac, c_nac, sexo, cad, c_cad = m.groups()
    out: dict = {}
    fecha_nac = _fecha_mrz(nac, hoy.year % 100) if control_icao(nac) == int(c_nac) else None
    if fecha_nac:
        out["fecha_nacimiento"] = fecha_nac
        out["sexo"] = sexo
    if control_icao(cad) == int(c_cad):

        fecha_cad = "NO CADUCA" if cad == "000101" else _fecha_mrz(cad, None)
        if fecha_cad:
            out["fecha_caducidad"] = fecha_cad
    return out


def parse_mrz(texto: str, hoy: dt.date | None = None) -> dict:
    hoy = hoy or dt.date.today()
    compacto = texto.upper().replace(" ", "")
    out: dict = {}
    for m in MRZ_L1_RE.finditer(compacto):
        if control_icao(m.group(1) + "<") == int(m.group(2)):
            out["numero"] = m.group(1)
            break
    for m in MRZ_L2_RE.finditer(compacto):
        piezas = _linea2(m, hoy)
        if piezas:
            out.update(piezas)
            break
    return out


VENTANA_L2 = 80


VENTANA_L2_ANTES = 35


def _primera_con_piezas(lineas2, hoy: dt.date) -> dict:
    return next((piezas for piezas in (_linea2(m, hoy) for m in lineas2) if piezas), {})


def tarjetas_mrz(texto: str, hoy: dt.date | None = None) -> list[dict]:
    hoy = hoy or dt.date.today()
    compacto = texto.upper().replace(" ", "")
    tarjetas: dict[str, dict] = {}
    for m1 in MRZ_L1_RE.finditer(compacto):
        numero, control = m1.groups()
        if control_icao(numero + "<") != int(control):
            continue
        tarjeta = tarjetas.setdefault(numero, {"numero": numero})
        piezas = _primera_con_piezas(
            MRZ_L2_RE.finditer(compacto, m1.end(), m1.end() + VENTANA_L2), hoy)
        if not piezas:
            antes = [m for m in MRZ_L2_RE.finditer(
                         compacto, max(0, m1.start() - VENTANA_L2_ANTES - 15), m1.start())
                     if m.end() >= m1.start() - VENTANA_L2_ANTES]
            piezas = _primera_con_piezas(reversed(antes), hoy)
        for clave, valor in piezas.items():
            tarjeta.setdefault(clave, valor)
    return list(tarjetas.values())


def es_dni_por_mrz(texto: str) -> bool:
    return bool(tarjetas_mrz(texto))


def numeros_del_titular(doc: dict) -> set[str]:
    if doc.get("numero_mrz"):
        return {doc["numero_mrz"]}
    return set(doc.get("numeros_cui") or doc.get("numeros", []))


def sexo(texto: str, mrz: dict) -> tuple[str | None, str | None]:
    vistos: dict[str, str] = {}
    palabras = {p[0] for p in SEXO_PALABRA_RE.findall(texto)}
    if len(palabras) == 1:
        vistos["palabra"] = palabras.pop()
    letras = set(SEXO_LETRA_RE.findall(texto))
    if len(letras) == 1:
        vistos["letra"] = letras.pop()
    if mrz.get("sexo"):
        vistos["mrz"] = mrz["sexo"]
    valores = set(vistos.values())
    if not valores:
        return None, None
    if len(valores) > 1:
        detalle = ", ".join(f"{k}={v}" for k, v in vistos.items())
        return None, f"el sexo no coincide entre fuentes ({detalle})"
    return valores.pop(), None


def parse_dni(pages: list[str], source: str, method: str = "ocr") -> dict:
    text = normalize(" ".join(pages)).upper()
    if not text:
        return {}
    tarjetas = tarjetas_mrz(text)
    numeros = list(dict.fromkeys([t["numero"] for t in tarjetas] + NUMERO_DNI_RE.findall(text)))
    out: dict = {"numeros": numeros}
    cui = numeros_cui("\n".join(pages))
    if cui:
        out["numeros_cui"] = cui
    if len(tarjetas) > 1:

        out["aviso"] = (f"{source}: el archivo trae más de un DNI (MRZ de {len(tarjetas)}"
                        " tarjetas); no se extrae fecha de nacimiento ni estado civil: los lee"
                        " la capa 2 con evidencia")
        return out
    mrz = tarjetas[0] if tarjetas else {}
    avisos: list[str] = []
    if mrz:
        out["numero_mrz"] = mrz["numero"]
    if mrz.get("fecha_nacimiento"):
        out["fecha_nacimiento"] = V(mrz["fecha_nacimiento"], source, method)
    if mrz.get("fecha_caducidad"):
        out["caducidad"] = mrz["fecha_caducidad"]

    sexo_mrz = mrz.get("sexo") or (None if tarjetas else parse_mrz(text).get("sexo"))
    sx, aviso_sexo = sexo(text, {"sexo": sexo_mrz} if sexo_mrz else {})
    if aviso_sexo:
        avisos.append(aviso_sexo)

    sexo_titular = sexo_mrz or sx

    if sexo_titular and not aviso_sexo:
        out["sexo"] = V(sexo_titular, source, method)

    palabras = list(dict.fromkeys(ESTADO_CIVIL_RE.findall(text)))
    crudas = list(dict.fromkeys(ESTADO_CIVIL_LETRA_RE.findall(text)
                                or ESTADO_CIVIL_LETRA_ANTES_RE.findall(text)))
    letras = list(dict.fromkeys(LETRA_CONFUSA.get(l, l) for l in crudas))
    if len(palabras) > 1:
        avisos.append(f"el OCR trae mas de un estado civil ({', '.join(palabras)}); no se"
                      " extrae ninguno")
    elif palabras:
        if letras and any(not palabras[0].startswith(LETRA_A_ESTADO[l]) for l in letras):
            avisos.append(f"el estado civil en palabra ({palabras[0]}) y en letra"
                          f" ({', '.join(letras)}) no coinciden; no se extrae ninguno")
        elif sexo_titular and not palabras[0].endswith(GENERO[sexo_titular]):
            avisos.append(f"el estado civil ({palabras[0]}) no concuerda con el sexo de la"
                          f" tarjeta ({sexo_titular}); puede ser de otra persona del mismo"
                          " archivo: no se extrae")
        else:
            out["estado_civil"] = V(palabras[0], source, method)
    elif len(letras) == 1 and sx:
        out["estado_civil"] = V(LETRA_A_ESTADO[letras[0]] + GENERO[sx], source, "ocr_bestguess")
        if letras != crudas:
            avisos.append(f"la letra de estado civil llego como '{crudas[0]}' y se toma como"
                          f" '{letras[0]}' ({out['estado_civil']['value']}); revisar contra el DNI")
    elif len(letras) > 1:
        avisos.append(f"el OCR trae mas de una letra de estado civil ({', '.join(letras)});"
                      " no se extrae ninguna")

    if avisos:
        out["aviso"] = f"{source}: " + "; ".join(avisos)
    return out
