import datetime as dt
import re
import unicodedata
from decimal import Decimal, ROUND_HALF_UP

import _campos

MESES = ("Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio", "Julio", "Agosto",
         "Septiembre", "Octubre", "Noviembre", "Diciembre")

MESES_NUMERO = {
    "enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5, "junio": 6,
    "julio": 7, "agosto": 8, "septiembre": 9, "setiembre": 9, "octubre": 10,
    "noviembre": 11, "diciembre": 12,
}


class FormatoTipadoError(ValueError):
    pass


def hoja(value: str, evidencia: str) -> dict:
    return {"value": value, "source": "calculado", "method": "derivado",
            "evidencia": evidencia}


_ENCABEZADO_EMERGENCIA = re.compile(
    r"\bCONTRATACI[OÓ]N\s+ANTE\s+LA\s+OCURRENCIA\s+O\s+INMINENCIA\s+DE\s+OCURRENCIA"
    r"\s+DE\s+UNA\s+SITUACI[OÓ]N\s+DE\s+EMERGENCIA\b[\s:;,.–—-]*"
    r"(?=(?:ADQUISICI[OÓ]N|SUMINISTRO|CONTRATACI[OÓ]N|SERVICIO|EJECUCI[OÓ]N|"
    r"SUPERVISI[OÓ]N|CONSULTOR[IÍ]A)\b)", re.IGNORECASE)


def sin_encabezado_emergencia(texto: str) -> str:
    return _ENCABEZADO_EMERGENCIA.sub('', texto)


def depurar_denominacion(proyectado: dict) -> dict:
    original = proyectado.get('obra.denominacion')
    if not isinstance(original, dict) or not original.get('value'):
        return {}
    literal = str(original['value'])
    limpio = sin_encabezado_emergencia(literal)
    if limpio == literal:
        return {}
    return {'obra.denominacion': {**original, 'value': limpio, 'literal_original': literal,
        'method': 'derivado', 'evidencia': 'Separación del encabezado genérico de modalidad '
        'de emergencia y la denominación concreta, conservando la fuente y página originales.'}}


def derivar_obligacion(proyectado: dict) -> dict:
    literal = proyectado.get('obra.descripcion_obligacion')
    if isinstance(literal, dict) and str(literal.get('value') or '').strip():
        return {'cobertura.descripcion_obligacion': dict(literal)}
    proceso = _valor(proyectado, 'obra.nomenclatura_proceso')
    denominacion = _valor(proyectado, 'obra.denominacion')
    if proceso and denominacion:
        return {'cobertura.descripcion_obligacion': hoja(
            f'{proceso} - {denominacion}',
            'Composición del perfil: obra.nomenclatura_proceso + obra.denominacion; '
            'sin glosa literal aportada. Revisar contra bases/contrato antes de emisión.')}
    if denominacion and _valor(proyectado, 'obra.tipo_contrato') == 'privada':
        return {'cobertura.descripcion_obligacion': hoja(str(denominacion),
            'Objeto de contrato privado sin nomenclatura de proceso; revisar antes de emisión.')}
    return {}


def fecha_corta(d: dt.date) -> str:
    return d.strftime("%d/%m/%Y")


def fecha_larga(d: dt.date) -> str:
    return f"{d.day} de {MESES[d.month - 1]} del {d.year}"


def _decimal_canonico(valor: Decimal) -> str:
    texto = format(valor, "f")
    if "." in texto:
        texto = texto.rstrip("0").rstrip(".")
    return "0" if texto in ("", "-0") else texto


def _moneda_y_numero(texto: str) -> tuple[str | None, str]:
    mayus = texto.upper().replace("\u00a0", " ")
    tiene_pen = bool(re.search(r"(?:S\s*/\s*\.?|\bPEN\b)", mayus))
    tiene_usd = bool(re.search(r"(?:US\s*\$|\bUSD\b|(?<![A-Z])\$(?![A-Z]))", mayus))
    if tiene_pen and tiene_usd:
        raise FormatoTipadoError("el monto declara PEN y USD a la vez")
    moneda = "PEN" if tiene_pen else "USD" if tiene_usd else None
    numero = re.sub(r"(?:S\s*/\s*\.?|\bPEN\b|US\s*\$|\bUSD\b|(?<![A-Z])\$(?![A-Z]))",
                    "", mayus)
    return moneda, re.sub(r"\s+", "", numero)


def normalizar_monto(texto: str) -> dict:
    literal = str(texto or "").strip()
    if not literal:
        raise FormatoTipadoError("monto vacio")
    moneda, numero = _moneda_y_numero(literal)
    negativo_parentesis = numero.startswith("(") and numero.endswith(")")
    if negativo_parentesis:
        numero = numero[1:-1]
    signo = ""
    if numero.startswith("-"):
        signo, numero = "-", numero[1:]
    if negativo_parentesis:
        if signo:
            raise FormatoTipadoError("signo negativo duplicado")
        signo = "-"
    if not numero or not re.fullmatch(r"[0-9,.'’]+", numero):
        raise FormatoTipadoError(f"monto no reconocible: {literal!r}")
    europeo = re.fullmatch(r"(\d{1,3}(?:\.\d{3})+),(\d{1,2})", numero)
    if europeo:

        numero = europeo.group(1).replace(".", ",") + "." + europeo.group(2)

    partes_punto = numero.split(".")
    if len(partes_punto) > 2:
        raise FormatoTipadoError(f"separadores decimales ambiguos: {literal!r}")
    entero = partes_punto[0]
    decimales = partes_punto[1] if len(partes_punto) == 2 else None
    if decimales is not None and (not decimales.isdigit() or not 1 <= len(decimales) <= 2):
        raise FormatoTipadoError(f"decimales ambiguos: {literal!r}")

    grupos = re.split(r"[,\'’]", entero)
    if len(grupos) > 1:
        if not (1 <= len(grupos[0]) <= 3 and grupos[0].isdigit()
                and all(len(g) == 3 and g.isdigit() for g in grupos[1:])):
            raise FormatoTipadoError(f"separadores de miles ambiguos: {literal!r}")
        entero = "".join(grupos)
    elif not entero.isdigit():
        raise FormatoTipadoError(f"monto no reconocible: {literal!r}")

    valor = Decimal(signo + entero + (f".{decimales}" if decimales is not None else ""))
    return {"type": "monto", "amount": _decimal_canonico(valor), "currency": moneda}


def parse_monto(texto: str) -> Decimal | None:
    try:
        return Decimal(normalizar_monto(texto)["amount"])
    except (FormatoTipadoError, ValueError):
        return None


def moneda_de(texto: str) -> tuple[str, str] | None:
    try:
        moneda = normalizar_monto(texto)["currency"]
    except FormatoTipadoError:
        return None
    return {"PEN": ("Soles", "S/"), "USD": ("Dólares", "US$")}.get(moneda)


def formato_monto(valor: Decimal, prefijo: str) -> str:
    redondeado = valor.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return f"{prefijo} {redondeado:,.2f}"


def _sin_acentos(texto: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", texto)
                   if unicodedata.category(c) != "Mn")


def normalizar_fecha(texto: str) -> dict:
    literal = re.sub(r"\s+", " ", str(texto or "")).strip()
    if not literal:
        raise FormatoTipadoError("fecha vacia")
    fecha = None
    m = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", literal)
    if m:
        fecha = dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    else:
        m = re.fullmatch(r"(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4})", literal)
        if m:
            fecha = dt.date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        else:
            limpio = _sin_acentos(literal.lower())
            m = re.fullmatch(r"(\d{1,2})\s+(?:de\s+)?([a-z]+)\s+(?:de(?:l)?\s+)?(\d{4})",
                             limpio)
            if m and m.group(2) in MESES_NUMERO:
                fecha = dt.date(int(m.group(3)), MESES_NUMERO[m.group(2)], int(m.group(1)))
    if fecha is None:
        raise FormatoTipadoError(f"fecha no reconocible o ambigua: {literal!r}")
    return {"type": "fecha", "date": fecha.isoformat()}


def parse_fecha(texto: str) -> dt.date | None:
    try:
        return dt.date.fromisoformat(normalizar_fecha(texto)["date"])
    except (FormatoTipadoError, ValueError):
        return None


_OTRA_UNIDAD = re.compile(r"habil|\bmes(?:es)?\b|\banos?\b|\bsemanas?\b")
_NUMERO_DIAS = re.compile(r"\d{1,3}(?:[.,]\d{3})+(?![.,]?\d)|\d+")


def normalizar_dias(texto: str) -> dict:
    literal = re.sub(r"\s+", " ", str(texto or "")).strip()
    if not literal:
        raise FormatoTipadoError("plazo vacio")
    limpio = _sin_acentos(literal.lower())
    if _OTRA_UNIDAD.search(limpio):
        raise FormatoTipadoError(f"plazo en otra unidad que dias calendario, no se convierte: {literal!r}")
    numeros = {int(re.sub(r"[.,]", "", n)) for n in _NUMERO_DIAS.findall(limpio)}
    if len(numeros) != 1:
        raise FormatoTipadoError(f"plazo sin un unico numero de dias: {literal!r}")
    dias = numeros.pop()
    if not 1 <= dias <= 99999:
        raise FormatoTipadoError(f"plazo fuera de rango: {literal!r}")
    return {"type": "dias", "days": dias}


def normalizar_tipado(tipo: str, valor) -> dict:
    if tipo == "monto":
        return normalizar_monto(str(valor))
    if tipo == "fecha":
        return normalizar_fecha(str(valor))
    if tipo == "dias":
        return normalizar_dias(str(valor))
    raise ValueError(f"Tipo de valor desconocido: {tipo!r}")


def formato_salida(ruta: str, hoja_o_valor) -> str:
    hoja = hoja_o_valor if isinstance(hoja_o_valor, dict) else None
    valor = hoja.get("value") if hoja is not None else hoja_o_valor
    tipo = _campos.tipo_de(ruta)
    if tipo is None or valor in (None, ""):
        return "" if valor is None else str(valor)
    normalizado = hoja.get("normalized") if hoja else None
    if not isinstance(normalizado, dict) or normalizado.get("type") != tipo:
        try:
            normalizado = normalizar_tipado(tipo, valor)
        except (FormatoTipadoError, ValueError):
            return str(valor)
    if tipo == "monto":
        moneda = normalizado.get("currency")
        if not moneda:
            try:
                moneda = normalizar_monto(str(valor)).get("currency")
            except FormatoTipadoError:
                pass
        prefijo = {"PEN": "S/", "USD": "US$"}.get(moneda, "")
        return formato_monto(Decimal(normalizado["amount"]), prefijo).strip()
    if tipo == "fecha":
        return fecha_corta(dt.date.fromisoformat(normalizado["date"]))
    if tipo == "dias":
        return str(normalizado["days"])
    return str(valor)


def parse_dias(texto: str) -> int | None:
    try:
        return normalizar_dias(str(texto or ""))["days"]
    except FormatoTipadoError:
        return None


def _valor(proyectado: dict, ruta: str):
    nodo = proyectado.get(ruta)
    if isinstance(nodo, dict) and nodo.get("value") and not nodo.get("no_aplica"):
        return nodo["value"]
    return None


def derivar_plazo_dias(fila: dict) -> dict | None:
    def _hoja(campo):
        nodo = fila.get(campo)
        if isinstance(nodo, dict):
            return None if nodo.get("no_aplica") else nodo.get("value")
        return nodo

    if _hoja("plazo_dias"):
        return None
    inicio_txt, fin_txt = _hoja("fecha_inicio"), _hoja("fecha_fin")
    if not inicio_txt or not fin_txt:
        return None
    inicio, fin = parse_fecha(str(inicio_txt)), parse_fecha(str(fin_txt))
    if inicio is None or fin is None or fin < inicio:
        return None
    return hoja(str((fin - inicio).days),
                f"fecha_fin {fecha_corta(fin)} - fecha_inicio {fecha_corta(inicio)}")


_DEPARTAMENTOS = ("AMAZONAS", "ANCASH", "APURIMAC", "AREQUIPA", "AYACUCHO", "CAJAMARCA", "CALLAO",
                  "CUSCO", "CUZCO", "HUANCAVELICA", "HUANUCO", "ICA", "JUNIN", "LA LIBERTAD",
                  "LAMBAYEQUE", "LIMA", "LORETO", "MADRE DE DIOS", "MOQUEGUA", "PASCO", "PIURA",
                  "PUNO", "SAN MARTIN", "TACNA", "TUMBES", "UCAYALI")


def _con_tildes(palabra: str) -> str:
    clases = {"A": "[AÁ]", "E": "[EÉ]", "I": "[IÍ]", "O": "[OÓ]", "U": "[UÚÜ]", "N": "[NÑ]"}
    return "".join(clases.get(c, re.escape(c)) for c in palabra)


_DEPARTAMENTO_RE = "|".join(_con_tildes(d) for d in _DEPARTAMENTOS)
_UBIGEO_ETIQUETADO = re.compile(
    r"distrito\s+(?:de\s+)?(?P<d>[^,;\n]+?)\s*[,;-]?\s*(?:(?:de|en)\s+la\s+)?provincia\s+"
    r"(?:del\s+|de\s+)?(?P<p>[^,;\n]+?)\s*[,;-]?\s*(?:y\s+|del\s+|de\s+la\s+|en\s+el\s+)?"
    r"(?:departamento|regi[oó]n)\s+(?:de\s+|del\s+)?(?P<r>" + _DEPARTAMENTO_RE + r")\b",
    re.IGNORECASE)

_UBIGEO_PROVINCIA_Y_DEPARTAMENTO = re.compile(
    r"distrito\s+(?:de\s+)?(?P<d>[^,;\n]+?)\s*[,;-]?\s*(?:(?:de|en)\s+la\s+)?provincia\s+y\s+"
    r"departamento\s+(?:de\s+|del\s+)?(?P<r>" + _DEPARTAMENTO_RE + r")\b", re.IGNORECASE)


_UBIGEO_SIN_ETIQUETAS = re.compile(
    r"distrito\s+de\s+(?P<d>[^,;\n-]+?)\s*(?:,|\s-\s)\s*(?P<p>[^,;\n-]+?)\s*(?:,|\s-\s)\s*"
    r"(?P<r>" + _DEPARTAMENTO_RE + r")\b", re.IGNORECASE)


_UBIGEO_SUNAT = re.compile(
    r"\b(?P<r>" + _DEPARTAMENTO_RE + r")\s+-\s+(?P<p>[^-\n]+?)\s+-\s+(?P<d>[^-\n]+?)\s*$",
    re.IGNORECASE)


def ubigeo_de_domicilio(domicilio: str) -> tuple[str, str, str] | None:
    texto = " ".join(str(domicilio or "").split())
    m = _UBIGEO_PROVINCIA_Y_DEPARTAMENTO.search(texto)
    if m:
        partes = (m.group("d"), m.group("r"), m.group("r"))
    else:
        m = (_UBIGEO_ETIQUETADO.search(texto) or _UBIGEO_SIN_ETIQUETAS.search(texto)
             or _UBIGEO_SUNAT.search(texto))
        if not m:
            return None
        partes = (m.group("d"), m.group("p"), m.group("r"))
    partes = tuple(p.strip(" .-").upper() for p in partes)
    return partes if all(partes) else None


def derivar_ubicacion(fila: dict) -> dict | None:
    actual = fila.get("ubicacion")
    if isinstance(actual, dict) and actual.get("value") and not actual.get("no_aplica"):
        return None
    if actual not in (None, "") and not isinstance(actual, dict):
        return None
    domicilio = fila.get("domicilio_contratante")
    texto = domicilio.get("value") if isinstance(domicilio, dict) else domicilio
    partes = ubigeo_de_domicilio(texto or "")
    if partes is None:
        return None
    nueva = hoja(" - ".join(partes), "domicilio del contratante (distrito - provincia -"
                 " departamento): " + " ".join(str(texto).split()))
    if isinstance(domicilio, dict):
        nueva["source"] = domicilio.get("source") or nueva["source"]
        if domicilio.get("page") is not None:
            nueva["page"] = domicilio["page"]
    return nueva


PERSONA_NATURAL_DEL_TOMADOR = ("tomador.dni", "tomador.tipo_documento", "tomador.nombre_natural",
                               "tomador.estado_civil", "tomador.fecha_nacimiento",
                               "tomador.regimen_bienes", "tomador.profesion")


def derivar_no_aplica_del_consorcio(proyectado: dict, imprime: set[str] | None) -> dict[str, dict]:
    return {ruta: no_aplica("un consorcio no es una persona natural")
            for ruta in PERSONA_NATURAL_DEL_TOMADOR
            if ruta not in proyectado and (imprime is None or ruta in imprime)}


def derivar_consorcio(proyectado: dict, mapa: dict[str, str], consorcio: bool,
                      sin_participantes: bool) -> dict[str, dict]:

    salida: dict[str, dict] = {}
    if consorcio:
        def propio(ruta: str) -> bool:
            return str(mapa.get(ruta, "")).startswith("consorcio.")

        nombre = _valor(proyectado, "nombre")
        if nombre is not None:
            salida["consorcio.nombre"] = hoja(nombre, "consorcio.nombre del expediente")
        elif propio("tomador.razon_social") and _valor(proyectado, "tomador.razon_social"):
            salida["consorcio.nombre"] = hoja(_valor(proyectado, "tomador.razon_social"),
                                              "razon social del consorcio (consorcio.tomador)")
        ruc = _valor(proyectado, "ruc")
        if ruc is not None:
            salida["consorcio.ruc"] = hoja(ruc, "consorcio.ruc del expediente")
        elif propio("tomador.ruc") and _valor(proyectado, "tomador.ruc"):
            salida["consorcio.ruc"] = hoja(_valor(proyectado, "tomador.ruc"),
                                           "RUC del consorcio (consorcio.tomador)")
        else:
            salida["consorcio.ruc"] = no_aplica("el consorcio no tiene RUC propio")
    elif sin_participantes:
        for ruta in ("consorcio.nombre", "consorcio.ruc"):
            if ruta not in proyectado:
                salida[ruta] = no_aplica("tomador sin consorcio")
    return salida


def derivar_facturacion(proyectado: dict, participantes: dict, conjunto: bool) -> dict[str, dict]:
    nombre, ruc = "tomador.razon_social_facturacion", "tomador.ruc_facturacion"
    ruc_aprobado = _valor(proyectado, ruc)
    if conjunto:
        if not ruc_aprobado or nombre in proyectado:
            return {}
        coincidencias = [
            p["tomador"] for p in participantes.values()
            if (p.get("tomador", {}).get("ruc") or {}).get("value") == ruc_aprobado
        ]
        if len(coincidencias) == 1 and (origen := coincidencias[0].get("razon_social")):
            if origen.get("value") and not origen.get("no_aplica"):
                return {nombre: {**origen, "evidencia": "Razón social del participante con el RUC de facturación aprobado"}}
        return {}

    propio = _valor(proyectado, "tomador.ruc")
    derivados = {}
    if ruc not in proyectado and propio:
        derivados[ruc] = proyectado["tomador.ruc"]
    if nombre not in proyectado and (ruc in derivados or (propio and ruc_aprobado == propio)):
        if _valor(proyectado, "tomador.razon_social"):
            derivados[nombre] = proyectado["tomador.razon_social"]
    return derivados


def derivar_nacimiento(proyectado: dict) -> dict[str, dict]:
    salida: dict[str, dict] = {}
    for ns in ("representante", "conyuge", "tomador"):
        origen = proyectado.get(f"{ns}.fecha_nacimiento")
        if not isinstance(origen, dict) or origen.get("no_aplica"):
            continue
        fecha = parse_fecha(str(origen.get("value") or ""))
        if fecha is None:
            continue
        ev = f"{ns}.fecha_nacimiento = {origen.get('value')}"
        salida[f"{ns}.nacimiento_dia"] = hoja(f"{fecha.day:02d}", ev)
        salida[f"{ns}.nacimiento_mes"] = hoja(f"{fecha.month:02d}", ev)
        salida[f"{ns}.nacimiento_anio"] = hoja(str(fecha.year), ev)
    return salida


def derivar_entrega(fecha: dt.date) -> dict[str, dict]:
    ev = f"fecha de la corrida ({fecha.isoformat()})"
    return {
        "entrega.fecha": hoja(fecha_corta(fecha), ev),
        "entrega.fecha_larga": hoja(fecha_larga(fecha), ev),
        "entrega.dia": hoja(str(fecha.day), ev),
        "entrega.mes": hoja(MESES[fecha.month - 1], ev),
        "entrega.anio": hoja(str(fecha.year), ev),
        "entrega.anio_corto": hoja(f"{fecha.year % 100:02d}", ev),
    }


def no_aplica(motivo: str) -> dict:
    return {"value": "", "no_aplica": True, "source": motivo, "method": "not_applicable"}


def derivar_obra_defaults(proyectado: dict, reglas: dict) -> dict[str, dict]:
    salida: dict[str, dict] = {}
    for campo, valor in (reglas or {}).items():
        if campo.startswith("_"):
            continue

        ruta = campo if "." in campo else f"obra.{campo}"
        if _valor(proyectado, ruta) is None and ruta not in proyectado:
            salida[ruta] = {"value": str(valor), "source": "regla del perfil",
                            "method": "derivado",
                            "evidencia": f"{ruta} = {valor} (ningun documento"
                                         " lo dice; es un valor por defecto del perfil)"}
    return salida


_UNIDADES = ("", "UNO", "DOS", "TRES", "CUATRO", "CINCO", "SEIS", "SIETE", "OCHO", "NUEVE",
             "DIEZ", "ONCE", "DOCE", "TRECE", "CATORCE", "QUINCE", "DIECISÉIS", "DIECISIETE",
             "DIECIOCHO", "DIECINUEVE", "VEINTE", "VEINTIUNO", "VEINTIDÓS", "VEINTITRÉS",
             "VEINTICUATRO", "VEINTICINCO", "VEINTISÉIS", "VEINTISIETE", "VEINTIOCHO",
             "VEINTINUEVE")
_DECENAS = ("", "", "", "TREINTA", "CUARENTA", "CINCUENTA", "SESENTA", "SETENTA", "OCHENTA",
            "NOVENTA")
_CENTENAS = ("", "CIENTO", "DOSCIENTOS", "TRESCIENTOS", "CUATROCIENTOS", "QUINIENTOS",
             "SEISCIENTOS", "SETECIENTOS", "OCHOCIENTOS", "NOVECIENTOS")
_MONEDA_EN_LETRAS = {"S/": "SOLES", "US$": "DÓLARES AMERICANOS"}


def _hasta_999(n: int) -> str:
    if n == 100:
        return "CIEN"
    centena, resto = divmod(n, 100)
    if resto < 30:
        partes = [_CENTENAS[centena], _UNIDADES[resto]]
    else:
        decena, unidad = divmod(resto, 10)
        partes = [_CENTENAS[centena], _DECENAS[decena] + (f" Y {_UNIDADES[unidad]}" if unidad else "")]
    return " ".join(p for p in partes if p)


def _apocopado(n: int) -> str:
    texto = _hasta_999(n)
    if texto.endswith("VEINTIUNO"):
        return texto[:-len("VEINTIUNO")] + "VEINTIÚN"
    if texto.endswith("UNO"):
        return texto[:-len("UNO")] + "UN"
    return texto


def entero_en_letras(n: int) -> str:
    if n == 0:
        return "CERO"
    millones, resto = divmod(n, 1_000_000)
    miles, unidades = divmod(resto, 1000)
    partes = []
    if millones:
        partes.append("UN MILLÓN" if millones == 1 else f"{_apocopado(millones)} MILLONES")
    if miles:
        partes.append("MIL" if miles == 1 else f"{_apocopado(miles)} MIL")
    if unidades:
        partes.append(_hasta_999(unidades))
    return " ".join(partes)


def monto_en_letras(importe: Decimal, prefijo: str = "") -> str:
    redondeado = importe.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if redondeado < 0 or redondeado >= 1_000_000_000:
        raise ValueError(f"monto fuera de rango para escribirlo en letras: {importe}")
    entero = int(redondeado)
    centimos = int((redondeado - entero) * 100)
    texto = f"{entero_en_letras(entero)} CON {centimos:02d}/100"
    moneda = _MONEDA_EN_LETRAS.get(prefijo)
    return f"{texto} {moneda}" if moneda else texto


CAMPOS_MONTO_VIGENCIA = ("cobertura.moneda", "cobertura.porcentaje", "cobertura.suma_asegurada",
                         "cobertura.suma_asegurada_letras", "cobertura.plazo_dias",
                         "cobertura.vigencia_desde", "cobertura.vigencia_hasta",
                         "cobertura.vigencia")


def derivar_cobertura(proyectado: dict, fecha: dt.date, reglas: dict) -> dict[str, dict]:
    salida: dict[str, dict] = {}
    if not reglas:
        return salida
    pct = Decimal(str(reglas["pct_suma_asegurada"]))
    dias = int(reglas["dias_hasta_vigencia"])

    tipo = _valor(proyectado, "cobertura.tipo_fianza")
    if tipo is None and reglas.get("tipo_fianza"):
        tipo = str(reglas["tipo_fianza"])
        salida["cobertura.tipo_fianza"] = hoja(
            tipo, f"regla del perfil: cobertura.tipo_fianza = {tipo}")

    monto_txt = _valor(proyectado, "obra.monto_contrato")
    moneda_contrato = moneda_de(monto_txt) if monto_txt else None
    suma_decidida = _valor(proyectado, "cobertura.suma_asegurada")
    if suma_decidida is not None:
        importe_decidido = parse_monto(suma_decidida)
        if importe_decidido is None or importe_decidido <= 0:
            raise ValueError("cobertura.suma_asegurada debe ser un monto positivo.")
        moneda_suma = moneda_de(suma_decidida)
        moneda = moneda_suma or moneda_contrato
        if moneda:
            fuente = "cobertura.suma_asegurada" if moneda_suma else "obra.monto_contrato"
            salida["cobertura.moneda"] = hoja(moneda[0], f"moneda de {fuente}")
        if "cobertura.suma_asegurada_letras" not in proyectado:
            salida["cobertura.suma_asegurada_letras"] = hoja(
                monto_en_letras(importe_decidido, moneda[1] if moneda else ""),
                f"en letras de cobertura.suma_asegurada = {suma_decidida}")
    if tipo is not None and tipo.strip().lower() != "fiel_cumplimiento":
        motivo = f"modalidad {tipo} sin regla de monto/vigencia"
        for ruta in CAMPOS_MONTO_VIGENCIA:
            if ruta not in proyectado and ruta not in salida:
                salida[ruta] = no_aplica(motivo)
        return salida

    monto = parse_monto(monto_txt) if monto_txt else None
    moneda = moneda_contrato
    if moneda and "cobertura.moneda" not in salida:
        salida["cobertura.moneda"] = hoja(moneda[0], f"moneda de obra.monto_contrato = {monto_txt}")
    if monto is not None and "cobertura.suma_asegurada" not in proyectado:
        prefijo = moneda[1] if moneda else ""

        mecanismo = (_valor(proyectado, "obra.mecanismo") or "").strip().lower()
        pct_mecanismo = (reglas.get("pct_por_mecanismo") or {}).get(mecanismo)
        if pct_mecanismo is not None:
            pct = Decimal(str(pct_mecanismo))
        importe = monto * pct / Decimal(100)
        suma = formato_monto(importe, prefijo).strip()
        salida["cobertura.porcentaje"] = hoja(
            f"{pct}%", "regla del perfil" + (f" ({mecanismo})" if pct_mecanismo is not None else ""))
        origen = f" ({mecanismo})" if pct_mecanismo is not None else ""
        salida["cobertura.suma_asegurada"] = hoja(
            suma, f"{pct}% de obra.monto_contrato = {monto_txt}{origen}")

        salida["cobertura.suma_asegurada_letras"] = hoja(
            monto_en_letras(importe, prefijo), f"en letras de cobertura.suma_asegurada = {suma}")

    salida.update(derivar_periodo_cobertura(proyectado, fecha, dias))
    return salida


def derivar_periodo_cobertura(proyectado, fecha, dias=0):
    salida = {}
    fechas = {}
    for campo in ("vigencia_desde", "vigencia_hasta"):
        literal = _valor(proyectado, "cobertura." + campo)
        if literal not in (None, ""):
            valor = parse_fecha(str(literal))
            if valor is None:
                raise ValueError(f"cobertura.{campo}: fecha inválida; indica día, mes y año.")
            fechas[campo] = valor
    plazo_txt = _valor(proyectado, "cobertura.plazo_dias")
    plazo = parse_dias(plazo_txt) if plazo_txt else None
    propio = plazo is not None
    desde, hasta = fechas.get("vigencia_desde"), fechas.get("vigencia_hasta")
    if desde is not None and hasta is not None:
        duracion = (hasta - desde).days
        if duracion < 0:
            raise ValueError("La vigencia hasta no puede ser anterior a la vigencia desde.")
        if propio and plazo != duracion:
            raise ValueError("El plazo de cobertura no coincide con las fechas acordadas; revisa las fechas o el plazo.")
        plazo = duracion
    elif hasta is not None:
        if plazo is None:
            raise ValueError("Para conservar una fecha final indica también el inicio o el plazo de cobertura.")
        desde = hasta - dt.timedelta(days=plazo)
    if desde is None and plazo is not None:
        desde = fecha + dt.timedelta(days=dias)
    if hasta is None and plazo is not None:
        hasta = desde + dt.timedelta(days=plazo)
    for campo, valor in (("vigencia_desde", desde), ("vigencia_hasta", hasta)):
        if valor is None:
            continue
        ruta = "cobertura." + campo
        if campo in fechas:
            salida[ruta] = {**proyectado[ruta], "value": fecha_corta(valor)}
        else:
            salida[ruta] = hoja(fecha_corta(valor), "propuesta de cobertura" if not fechas else "calculado desde la vigencia acordada y su plazo")
    if plazo is not None:
        if not propio:
            salida["cobertura.plazo_dias"] = hoja(str(plazo), "diferencia entre fechas acordadas")
        salida["cobertura.vigencia"] = hoja(f"{fecha_corta(desde)} – {fecha_corta(hasta)}", "vigencia_desde – vigencia_hasta")
    return salida
