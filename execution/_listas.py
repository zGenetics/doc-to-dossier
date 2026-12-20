import datetime as dt
import re
from decimal import Decimal

import _sustento
from _derivados import (derivar_plazo_dias, derivar_ubicacion, no_aplica, normalizar_monto,
                        parse_fecha, FormatoTipadoError)
from _sustento import EN_EJECUCION, EXPERIENCIA, MOTIVO_ANTIGUA, en_consorcio, valor as _valor

RELEVANCIA_ORDEN = {"similar": 0, "otra": 1}
MONEDA_ORDEN = {"PEN": 0, "USD": 1}
EVIDENCIA_AVANCE = ("regla C6: en experiencia solo entran obras ejecutadas al 100 % y"
                    " entregadas; la fila trae contrato y culminacion acreditados")
SIN_CONSORCIO = "obra sin consorcio"


def id_fila(fila: dict) -> str:
    return str(_valor(fila, "_id") or _valor(fila, "licitacion_objeto") or "?")


def _reglas(reglas: dict | None) -> dict:
    return reglas if reglas is not None else _sustento.cargar_reglas()


def completar_plazo(filas: list[dict]) -> tuple[list[dict], list[str]]:
    return _completar(filas, "plazo_dias", derivar_plazo_dias)


def completar_ubicacion(filas: list[dict]) -> tuple[list[dict], list[str]]:
    return _completar(filas, "ubicacion", derivar_ubicacion)


def _completar(filas: list[dict], campo: str, derivar) -> tuple[list[dict], list[str]]:
    salida: list[dict] = []
    derivadas: list[str] = []
    for fila in filas:
        hoja = derivar(fila)
        if hoja is None:
            salida.append(fila)
            continue
        nueva = dict(fila)
        nueva[campo] = hoja
        salida.append(nueva)
        derivadas.append(id_fila(fila))
    return salida, derivadas


ACCIONES = ("incluir", "dejar_fuera", "pedir", "provisional")
MOTIVO_DEJADA = "dejada fuera por el especialista: {motivo}"
POR_REGLA = "regla del perfil"
RAZON_SIN_SUSTENTO = "declarada por el cliente; su sustento se pide después"


MOVER = {"a_experiencia": (EN_EJECUCION, EXPERIENCIA, "culminada"),
         "a_en_ejecucion": (EXPERIENCIA, EN_EJECUCION, "en_ejecucion")}
ACCIONES_POR_LISTA = {EXPERIENCIA: ACCIONES + ("a_en_ejecucion",),
                      EN_EJECUCION: ACCIONES + ("a_experiencia",)}
OTRA_LISTA = {EXPERIENCIA: EN_EJECUCION, EN_EJECUCION: EXPERIENCIA}
ESTADO_EN = {EXPERIENCIA: "culminada", EN_EJECUCION: "en_ejecucion"}


def con_estado(fila: dict, estado: str) -> dict:
    nueva = dict(fila)
    nueva["estado_ejecucion"] = {"value": estado, "source": "decisión del especialista",
                                 "method": "decision"}
    return nueva


def mover_entre_listas(listas: dict[str, list[dict]],
                       decisiones: dict[str, dict[str, dict]]) -> tuple[dict[str, list[dict]], list[dict], list[dict]]:

    salida = {lista: list(filas) for lista, filas in listas.items()}
    movidas, no_movidas = [], []
    for accion, (origen, destino, estado) in MOVER.items():
        for fila in list(salida.get(origen, [])):
            decision = (decisiones.get(origen) or {}).get(id_fila(fila))
            if (decision or {}).get("accion") != accion:
                continue
            if id_fila(fila) in {id_fila(f) for f in salida.get(destino, [])}:
                no_movidas.append({**decision, "id": id_fila(fila),
                                   "por_que": "la otra lista ya tiene una obra con ese número"})
                continue
            salida[origen] = [f for f in salida[origen] if f is not fila]
            nueva = con_estado(fila, estado)
            nueva["_movida"] = {"de": origen, "por": decision.get("por"), "razon": decision.get("motivo")}
            salida.setdefault(destino, []).append(nueva)
            movidas.append({"de": origen, "a": destino, "entidad": _valor(fila, "entidad"),
                            "licitacion_objeto": _valor(fila, "licitacion_objeto"),
                            "por": decision.get("por"), "razon": decision.get("motivo")})
    return salida, movidas, no_movidas


def sospecha(fila: dict, lista: str, fecha: dt.date) -> str | None:
    fin_txt = _valor(fila, "fecha_fin")
    fin = parse_fecha(str(fin_txt)) if fin_txt not in (None, "") else None
    tipo = str(_valor(fila, "tipo_fecha_fin") or "").lower()
    avance = str(_valor(fila, "avance_pct") or "").replace("%", "").strip()
    if lista == EN_EJECUCION:
        if fin is None:
            return "sin fecha de fin: ¿sigue en ejecución o ya terminó?"
        if tipo == "real" or avance in ("100", "100.0", "100,0"):
            return "parece terminada: su fecha de fin es real o su avance es 100 %"
        if fin < fecha:
            return "parece terminada: su fecha de fin ya pasó"
        return None
    estado = str(_valor(fila, "estado_ejecucion") or "").lower()
    if estado == "en_ejecucion":
        return "marcada como en ejecución: ¿va en obras en ejecución?"
    if tipo == "prevista" and fin is not None and fin >= fecha:
        return "su fecha de fin es prevista y futura: ¿sigue en ejecución?"
    return None


def _excluida(fila: dict, lista: str, motivo: str, faltan: list[str] | None = None) -> dict:
    faltan = list(faltan or [])
    return {"lista": lista, "entidad": _valor(fila, "entidad"),
            "licitacion_objeto": _valor(fila, "licitacion_objeto"), "motivo": motivo,
            "estado": _valor(fila, "estado_ejecucion") or "no_determinado",
            "faltan": faltan, "arreglable": bool(faltan), "registro": fila}


def decisiones_vigentes(filas: list[dict], decisiones: dict[str, dict] | None) -> tuple[dict, list[dict]]:
    por_id = {id_fila(f): f for f in filas}
    vigentes, huerfanas = {}, []
    for fila_id, decision in (decisiones or {}).items():
        fila = por_id.get(fila_id)
        esperada = _sustento.normalizar(decision.get("entidad"))
        if fila is None:
            huerfanas.append({**decision, "id": fila_id, "por_que": "la obra ya no está en el expediente"})
        elif esperada and esperada != _sustento.normalizar(_valor(fila, "entidad")):
            huerfanas.append({**decision, "id": fila_id,
                              "por_que": "ese número de obra ahora es de otra entidad (la lectura cambió)"})
        else:
            vigentes[fila_id] = decision
    return vigentes, huerfanas


def _con_avance(fila: dict, evidencia: str = EVIDENCIA_AVANCE) -> dict:
    fila = dict(fila)
    fila["avance_pct"] = {"value": "100", "source": "regla del perfil",
                          "method": "derivado", "evidencia": evidencia}
    return fila


def filtrar_experiencia(filas: list[dict], lista: str = EXPERIENCIA, reglas: dict | None = None,
                        fecha: dt.date | None = None,
                        decisiones: dict[str, dict] | None = None,
                        seleccion_manual: list[str] | None = None) -> tuple[list[dict], list[dict], list[dict]]:

    reglas = _reglas(reglas)
    dentro: list[dict] = []
    fuera: list[dict] = []
    for fila in filas:
        motivo, faltan = _sustento.diagnostico(fila, lista, reglas)
        decision = (decisiones or {}).get(id_fila(fila))
        accion = (decision or {}).get("accion")
        if motivo:

            rol_pendiente = "rol_consorcio" in faltan
            automatica = (not accion and bool(faltan) and not rol_pendiente
                          and reglas["sin_sustento"] == "provisional")
            if (accion == "provisional" and faltan and not rol_pendiente) or automatica:
                por, razon = ((POR_REGLA, RAZON_SIN_SUSTENTO) if automatica
                              else (decision.get("por"), decision.get("motivo")))
                origen = POR_REGLA if automatica else f"decisión de {por}"
                nueva = (_con_avance(fila, f"provisional por {origen}: {razon}")
                         if lista == EXPERIENCIA else dict(fila))
                nueva["_provisional"] = {"faltan": faltan, "motivo": motivo, "por": por,
                                         "razon": razon, "automatica": automatica}
                dentro.append(nueva)
                continue
            excluida = _excluida(fila, lista, motivo, faltan)
            if accion:
                excluida["decision"] = accion
                if accion == "pedir" and faltan:
                    excluida["pedir"] = True
                elif accion in ("provisional", "pedir", "incluir"):
                    excluida["decision_no_aplicada"] = (
                        f"«{accion}» no corresponde: {motivo} no se arregla con un documento"
                        if not faltan else f"«{accion}» no corresponde a una obra sin sustento")
            fuera.append(excluida)
            continue
        if accion == "dejar_fuera":
            excluida = _excluida(fila, lista, MOTIVO_DEJADA.format(motivo=decision.get("motivo")))
            excluida["decision"] = accion
            fuera.append(excluida)
            continue
        if lista == EXPERIENCIA:
            fila = _con_avance(fila)
        dentro.append(fila)
    if lista != EXPERIENCIA:
        return dentro, fuera, []
    if seleccion_manual is not None:

        elegidas = [f for ident in seleccion_manual for f in dentro if id_fila(f) == ident]
        fuera += [_excluida(f, EXPERIENCIA, "No elegida en la selección manual")
                  for f in dentro if id_fila(f) not in seleccion_manual]

        _, _, antiguas = _aplicar_ventana(elegidas, [], reglas, fecha or dt.date.today())
        return elegidas, fuera, antiguas
    dentro, fuera, antiguas = _aplicar_ventana(dentro, fuera, reglas, fecha or dt.date.today())
    elegidas, no_elegidas = seleccionar_mejores(dentro, reglas)
    fuera += [_excluida(f, EXPERIENCIA, f"fuera de las {int(reglas.get('max_experiencias', 3))} mejores experiencias aplicables")
              for f in no_elegidas]
    return elegidas, fuera, antiguas


def seleccionar_mejores(filas: list[dict], reglas: dict | None = None) -> tuple[list[dict], list[dict]]:
    reglas = _reglas(reglas)
    ordenadas = ordenar_experiencia(filas, reglas)
    limite = int(reglas.get("max_experiencias", 3))
    if limite < 1:
        raise ValueError("max_experiencias debe ser un entero positivo")
    return ordenadas[:limite], ordenadas[limite:]


def _aplicar_ventana(dentro, fuera, reglas, fecha):
    anios = int(reglas["ventana_anios"])
    limite = _sustento.limite_ventana(fecha, anios)
    viejas = [f for f in dentro
              if (ref := _sustento.fecha_de_referencia(f, parse_fecha)) is not None and ref < limite]
    recientes = [f for f in dentro if not any(f is v for v in viejas)]
    if len(recientes) >= int(reglas["minimo_recientes"]):
        motivo = MOTIVO_ANTIGUA.format(anios=anios)
        return recientes, fuera + [_excluida(f, EXPERIENCIA, motivo) for f in viejas], []
    antiguas = [{"lista": EXPERIENCIA, "entidad": _valor(f, "entidad"),
                 "licitacion_objeto": _valor(f, "licitacion_objeto"),
                 "fecha": _sustento.fecha_de_referencia(f, parse_fecha).isoformat()}
                for f in viejas]
    return dentro, fuera, antiguas


def _monto(valor) -> tuple[str, Decimal] | None:
    if valor in (None, ""):
        return None
    try:
        norm = normalizar_monto(str(valor))
    except (FormatoTipadoError, ValueError):
        return None
    return norm["currency"], Decimal(norm["amount"])


def _monto_clave(valor) -> tuple[int, Decimal]:
    monto = _monto(valor)
    if monto is None:
        return (len(MONEDA_ORDEN) + 1, Decimal(0))
    return (MONEDA_ORDEN.get(monto[0], len(MONEDA_ORDEN)), -monto[1])


def _fecha_clave(valor) -> dt.date:
    fecha = parse_fecha(str(valor)) if valor not in (None, "") else None
    return fecha or dt.date.min


def ordenar_experiencia(filas: list[dict], reglas: dict | None = None) -> list[dict]:
    reglas = _reglas(reglas)

    def clave(fila: dict):
        relevancia = RELEVANCIA_ORDEN.get(str(_valor(fila, "relevancia") or "").lower(),
                                          len(RELEVANCIA_ORDEN))
        sin_liquidacion = 0 if _sustento.tiene_liquidacion(fila, reglas) else 1
        monto_propio = monto_experiencia(fila)
        moneda, monto_neg = ((MONEDA_ORDEN.get(monto_propio[0], len(MONEDA_ORDEN)), -monto_propio[1])
                             if monto_propio else (len(MONEDA_ORDEN) + 1, Decimal(0)))
        fecha = _fecha_clave(_valor(fila, "fecha_fin"))
        pendiente = bool(fila.get("_provisional")) or bool(_sustento.motivo_exclusion(fila, EXPERIENCIA, reglas))
        return (pendiente, relevancia, sin_liquidacion,
                moneda, monto_neg, -fecha.toordinal())
    return sorted(filas, key=clave)


def monto_experiencia(fila: dict) -> tuple[str, Decimal] | None:
    monto = _monto(_valor(fila, "monto_contrato"))
    if monto is None or not en_consorcio(fila):
        return monto
    pct = str(_valor(fila, "pct_participacion") or "").strip().removesuffix("%").strip()
    if not re.fullmatch(r"\d+(?:[.,]\d+)?", pct):
        return None
    participacion = Decimal(pct.replace(",", "."))
    if not 0 < participacion <= 100:
        return None
    return monto[0], monto[1] * participacion / 100


def ordenar_fianzas(filas: list[dict]) -> list[dict]:
    return sorted(filas, key=lambda f: _monto_clave(_valor(f, "monto_fianza_vigente_fc")))


def _es_similar(fila: dict) -> bool:
    return str(_valor(fila, "relevancia") or "").lower() == "similar"


def monto_de_obra(monto_obra, monto_referencial=None) -> tuple[str | None, Decimal] | None:
    obra = _monto(monto_obra)
    if obra is not None and obra[0] is None:
        referencial = _monto(monto_referencial)
        if referencial is not None and referencial[0] is not None:
            obra = (referencial[0], obra[1])
    return obra if obra is not None and obra[1] > 0 else None


def pct_obra(fila: dict, obra: tuple[str | None, Decimal] | None) -> Decimal | None:
    m = monto_experiencia(fila)
    if obra is None or m is None or m[0] != obra[0]:
        return None
    return m[1] * 100 / obra[1]


def candidata_fuerte(fila: dict, obra, reglas: dict, fecha: dt.date) -> bool:
    pct = pct_obra(fila, obra)
    if not _es_similar(fila) or pct is None or pct < Decimal(str(reglas["similar_pct_minimo"])):
        return False
    ref = _sustento.fecha_de_referencia(fila, parse_fecha)
    return ref is None or ref >= _sustento.limite_ventana(fecha, int(reglas["ventana_anios"]))


def _diagnostico_dict(fila: dict, lista: str, reglas: dict) -> dict:
    motivo, faltan = _sustento.diagnostico(fila, lista, reglas)
    return {"estado": "pendiente" if motivo else "admitida", "motivo": motivo, "faltan": faltan,
            "arreglable": bool(faltan), "pedir_textos": _sustento.textos_pedido(faltan, reglas)}


def filas_de_revision(filas: list[dict], reglas: dict | None = None, monto_obra=None,
                      monto_referencial=None, fecha: dt.date | None = None,
                      lista: str = EXPERIENCIA) -> list[dict]:

    reglas = _reglas(reglas)
    fecha = fecha or dt.date.today()
    obra = monto_de_obra(monto_obra, monto_referencial)
    otra = OTRA_LISTA[lista]
    salida = []
    for fila in filas:
        motivo, faltan = _sustento.diagnostico(fila, lista, reglas)
        pct = pct_obra(fila, obra)
        salida.append({
            "lista": lista, "sospecha": sospecha(fila, lista, fecha),
            "como_otra": {"lista": otra, **_diagnostico_dict(con_estado(fila, ESTADO_EN[otra]), otra, reglas)},
            "id": id_fila(fila), "entidad": _valor(fila, "entidad"),
            "licitacion_objeto": _valor(fila, "licitacion_objeto"),
            "numero_contrato": _valor(fila, "numero_contrato"),
            "monto": _valor(fila, "monto_contrato"),
            "relevancia": _valor(fila, "relevancia"),
            "pct_obra": None if pct is None else float(round(pct, 1)),
            "estado": "pendiente" if motivo else "admitida", "motivo": motivo,
            "faltan": faltan, "arreglable": bool(faltan),
            "fuerte": lista == EXPERIENCIA and candidata_fuerte(fila, obra, reglas, fecha),
            "pedir_textos": _sustento.textos_pedido(faltan, reglas),
        })
    return salida


def aviso_similar(admitidas: list[dict], monto_obra, reglas: dict | None = None,
                  monto_referencial=None) -> dict | None:

    reglas = _reglas(reglas)
    if not admitidas:
        return None
    minimo = Decimal(str(reglas["similar_pct_minimo"]))
    similares = [f for f in admitidas if _es_similar(f)]
    if not similares:
        return {"minimo_pct": float(minimo),
                "motivo": "ninguna experiencia está marcada como similar a la obra"}
    obra = monto_de_obra(monto_obra, monto_referencial)
    if obra is None:
        return {"minimo_pct": float(minimo), "motivo": "sin monto de la obra actual para comparar"}
    pcts = [p for f in similares if (p := pct_obra(f, obra)) is not None]
    if not pcts:
        return {"minimo_pct": float(minimo),
                "motivo": "ninguna similar tiene un monto en la misma moneda que la obra"}
    mayor = max(pcts)
    if mayor >= minimo:
        return None
    return {"minimo_pct": float(minimo), "mayor_pct": float(round(mayor, 1)),
            "monto_obra": str(monto_obra)}


_PALABRA = re.compile(r"[^\W_]+")


def _palabras(texto) -> list[str]:
    return _PALABRA.findall(_sustento.normalizar(texto).lower())


def aplicar_titulo_corto(filas: list[dict], lista: str,
                         reglas: dict | None = None) -> tuple[list[dict], list[dict]]:

    reglas = _reglas(reglas)
    conectores = {c.lower() for c in reglas["conectores"]}
    salida: list[dict] = []
    no_usados: list[dict] = []
    for fila in filas:
        corto = str(_valor(fila, "titulo_corto") or "").strip()
        original = str(_valor(fila, "licitacion_objeto") or "").strip()
        if not corto or not original:
            salida.append(fila)
            continue
        ajenas = sorted(set(_palabras(corto)) - set(_palabras(original)) - conectores)
        motivo = (f"añade palabras que no están en el título: {', '.join(ajenas)}" if ajenas
                  else "no es más corto que el título" if len(corto) >= len(original) else None)
        if motivo:
            no_usados.append({"lista": lista, "licitacion_objeto": original,
                              "titulo_corto": corto, "motivo": motivo})
            salida.append(fila)
            continue
        literal = fila.get("licitacion_objeto")
        hoja = {"value": corto, "method": "resumido",
                "source": (literal.get("source") if isinstance(literal, dict) else None) or "titulo_corto",
                "evidencia": f"resumen del título literal: {original}"}
        if isinstance(literal, dict) and literal.get("page") is not None:
            hoja["page"] = literal["page"]
        nueva = dict(fila)
        nueva["licitacion_objeto"] = hoja
        salida.append(nueva)
    return salida, no_usados


def _pct_texto(valor) -> str | None:
    texto = str(valor or "").replace("%", "").strip()
    return texto or None


def completar_consorcio(filas: list[dict]) -> list[dict]:
    salida = []
    for fila in filas:
        nueva = dict(fila)
        if en_consorcio(fila):
            pct = _pct_texto(_valor(fila, "pct_participacion"))
            if pct:
                nueva["consorcio_participacion"] = {
                    "value": f"{_valor(fila, 'consorcio')} – {pct} %", "source": "calculado",
                    "method": "derivado", "evidencia": "consorcio y pct_participacion de la fila"}
            else:
                nueva.pop("consorcio_participacion", None)
        else:
            nueva["consorcio_participacion"] = no_aplica(SIN_CONSORCIO)

            for campo in ("otros_consorciados", "consorcio", "pct_participacion"):
                if not _valor(fila, campo):
                    nueva[campo] = no_aplica(SIN_CONSORCIO)
        salida.append(nueva)
    return salida


SIN_CONSORCIO_TOMADOR = "tomador sin consorcio"


def participantes_consorcio(maestro: dict):
    participantes = maestro.get("participants")
    if not isinstance(participantes, dict) or not participantes:
        return no_aplica(SIN_CONSORCIO_TOMADOR)
    filas = []
    for grupo in participantes.values():
        tomador = (grupo or {}).get("tomador") or {}
        fila = {}
        for campo, fuentes in (("nombre", ("razon_social", "nombre_natural")), ("documento", ("ruc",)),
                               ("pct_participacion", ("pct_participacion",)),
                               ("operador_tributario", ("operador_tributario",))):
            hoja = next((tomador[f] for f in fuentes
                         if isinstance(tomador.get(f), dict) and tomador[f].get("value") not in (None, "")), None)
            if hoja:
                fila[campo] = dict(hoja)
        patrimonio = (grupo or {}).get("patrimonio") or {}
        if isinstance(patrimonio, dict):
            for campo in ("ventas_anuales", "capital_social", "total_patrimonio"):
                hoja = patrimonio.get(campo)
                if isinstance(hoja, dict) and hoja.get("value") not in (None, ""):
                    fila[campo] = dict(hoja)
        filas.append(fila)
    return filas


OPCIONAL_SIN_DATO = "columna opcional sin dato"


def completar_opcionales(filas: list[dict], lista: str) -> list[dict]:
    import _campos
    opcionales = _campos.opcionales_de(lista)
    salida = []
    for fila in filas:
        nueva = dict(fila)
        for campo in opcionales:
            if _valor(fila, campo) in (None, ""):
                nueva[campo] = no_aplica(OPCIONAL_SIN_DATO)
        salida.append(nueva)
    return salida


def representantes_adicionales(filas, dni_principal):
    principal = str(dni_principal or "").strip()
    if not principal or not isinstance(filas, list):
        return None
    return [dict(f) for f in filas
            if str(_valor(f, "documento") or "").strip() not in ("", principal)]


_CARGO_ADMINISTRACION = re.compile(r"ADMINISTRA|FINANZ|FINANCIER", re.IGNORECASE)


def gerentes_administracion(adicionales):
    if not isinstance(adicionales, list):
        return None
    salida = []
    for fila in adicionales:
        cargo = str(_valor(fila, "cargo") or "")
        if _CARGO_ADMINISTRACION.search(cargo) and "GENERAL" not in cargo.upper():
            salida.append(dict(fila))
    return salida


def gerentes_generales(filas):
    if not isinstance(filas, list):
        return None
    encontrados = [dict(f) for f in filas
                   if re.search(r"\bGERENTE\s+GENERAL\b", str(_valor(f, "cargo") or ""), re.I)]
    unicos, vistos = [], set()
    for fila in encontrados:
        documento = _valor(fila, "documento")
        nombre = _valor(fila, "nombre")
        clave = ("documento", str(documento)) if documento else ("nombre", nombre)
        if not documento and not nombre:
            unicos.append(fila)
        elif clave not in vistos:
            vistos.add(clave)
            unicos.append(fila)
    return unicos if len(unicos) <= 1 else None


def accionistas_mas_de(filas, umbral=Decimal("25"), incluye_umbral=False):
    if not isinstance(filas, list):
        return None
    salida = []
    for fila in filas:
        texto = str(_valor(fila, "pct_participacion") or "").replace("%", "").replace(",", ".").strip()
        try:
            pct = Decimal(texto) if texto else None
        except ArithmeticError:
            pct = None
        if pct is None or pct > umbral or (incluye_umbral and pct == umbral):
            salida.append(dict(fila))
    return salida


def beneficiarios_finales_de(filas, umbral=Decimal("10")):
    if not isinstance(filas, list) or not filas:
        return None
    salida = []
    for fila in filas:
        doc = re.sub(r"\D", "", str(_valor(fila, "documento") or ""))
        tipo = str(_valor(fila, "tipo_documento") or "").upper()
        if len(doc) == 11 or tipo == "RUC":
            return None
        texto = str(_valor(fila, "pct_participacion") or "").replace("%", "").replace(",", ".").strip()
        try:
            pct = Decimal(texto)
        except ArithmeticError:
            return None
        if pct >= umbral:
            fila_bf = {k: v for k, v in fila.items()
                       if k in ("nombre", "documento", "nacionalidad", "pct_participacion")}

            hoja = fila_bf["pct_participacion"]
            directa = f"{texto} % (directa)"
            fila_bf["pct_participacion"] = ({**hoja, "value": directa} if isinstance(hoja, dict)
                                            else directa)
            salida.append(fila_bf)
    return salida or None


def ordenar_cronologicamente(filas: list[dict], campo: str) -> list[dict]:
    def clave(fila):
        fecha = parse_fecha(str(_valor(fila, campo) or ""))
        return fecha is None, fecha or dt.date.max
    return sorted(filas, key=clave)
