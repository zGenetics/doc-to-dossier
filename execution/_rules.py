import re
import datetime as dt

import _buena_pro
import _scopes
import _campos
from _derivados import FormatoTipadoError, normalizar_tipado, parse_monto


RESOLVED = "resolved"
CONFLICT = "conflict"
REQUIRED_MISSING = "required_missing"
REVIEW_REQUIRED = "review_required"
INVALID = "invalid"
APPROVED = "approved"
NOT_APPLICABLE = "not_applicable"


ACCEPTED_MISSING = "accepted_missing"

DECIDIDOS = (APPROVED, NOT_APPLICABLE, ACCEPTED_MISSING)


DERIVED = "derived"


BLOQUEAN_GUIADA = (CONFLICT, REQUIRED_MISSING, REVIEW_REQUIRED, INVALID, "decision_obsoleta",
                   "decision_duplicada")


BLOQUEAN_IA = (CONFLICT, REQUIRED_MISSING, INVALID, "decision_obsoleta", "decision_duplicada")

ACCIONES = ("select_candidate", "enter_value", "mark_pending", "not_applicable",
            "accept_missing")


def a_numero(valor: str):
    return parse_monto(valor)


def tipo_de_tomador(case: dict) -> str | None:
    campo = case.get("fields", {}).get("tomador.ruc")
    if not campo or len(campo.get("candidates", [])) != 1:
        return None
    ruc = campo["candidates"][0]["value"]
    if not re.fullmatch(r"\d{11}", ruc):
        return None
    return "persona_juridica" if ruc.startswith("20") else "persona_natural"


def _fallo_de_formato(regla: dict, valor: str, ruta: str | None = None) -> bool:
    tipo = _campos.tipo_de(ruta) if ruta else None
    if tipo:
        try:
            normalizar_tipado(tipo, valor)
        except (FormatoTipadoError, ValueError):
            return True
    if "regex" in regla and not re.fullmatch(regla["regex"], valor):
        return True
    if regla.get("numero_positivo"):
        n = a_numero(valor)
        if n is None or n <= 0:
            return True
    return False


def _celdas_con_error(nombre: str, candidato: dict) -> list[tuple[int, str, str]]:
    celdas = []
    canonica = _scopes.ruta_canonica(nombre).split(".")[-1]
    for indice, fila in enumerate(candidato.get("rows", []), start=1):
        if not isinstance(fila, dict):
            continue
        for campo, hoja in fila.items():
            if isinstance(hoja, dict) and hoja.get("verificado") is False:
                celdas.append((indice, campo, "evidencia no localizada en su página"))
            ruta = f"{canonica}[].{campo}"
            tipo = _campos.tipo_de(ruta)
            if not tipo or not isinstance(hoja, dict) or hoja.get("value") in (None, ""):
                continue
            try:
                normalizar_tipado(tipo, hoja["value"])
                if campo == "fecha_fin" and canonica == "experiencia_ejecutadas":
                    from _derivados import parse_fecha
                    fecha = parse_fecha(str(hoja["value"]))
                    if fecha and fecha > dt.date.today():
                        celdas.append((indice, campo, "fecha de culminación futura"))
                    if fila.get("tipo_fecha_fin", {}).get("value") == "prevista":
                        celdas.append((indice, campo, "fecha prevista, no acredita recepción"))
            except (FormatoTipadoError, ValueError) as exc:
                celdas.append((indice, campo, str(exc)))
    return celdas


def _errores_tipados_lista(nombre: str, candidato: dict) -> list[str]:
    canonica = _scopes.ruta_canonica(nombre).split(".")[-1]
    return [f"{canonica}[{i}].{campo}: {motivo}"
            for i, campo, motivo in _celdas_con_error(nombre, candidato)]


def _fallo_de_promedio(promedios: dict, candidato: dict) -> bool:
    patron = promedios.get("source_regex")
    minimo = promedios.get("min_periodos", 2)
    if not patron:
        return False
    for ev in candidato.get("evidences", []):
        m = re.search(patron, ev.get("source") or "")
        if m and int(m.group(1)) >= minimo:
            return False
    return True


def grupos_bloqueantes(rules: dict, tipo_tomador: str,
                       grupos_plantilla=None) -> list[tuple[str, ...]]:

    catalogo = [r for r in rules.get("bloqueantes", {}).get(tipo_tomador, [])
                if not r.startswith("_")]
    if grupos_plantilla is None:
        return [(r,) for r in catalogo]

    grupos: list[tuple[str, ...]] = []
    for grupo in grupos_plantilla:
        recortado = tuple(r for r in grupo if r in catalogo)
        if recortado and recortado not in grupos:
            grupos.append(recortado)
    return grupos


def canonicas_por_participante(estados: dict) -> dict[str | None, set[str]]:
    salida: dict[str | None, set[str]] = {}
    for ruta in estados:
        pid = _scopes.participante_de(ruta)
        salida.setdefault(pid, set()).add(_scopes.ruta_canonica(ruta))
    return salida or {None: set()}


def _exigir(grupos, pid, canonicas, estados, incidencia) -> None:
    prefijo = f"{_scopes.PREFIJO_PARTICIPANTE}.{pid}." if pid else ""
    for grupo in grupos:
        if any(ruta in canonicas for ruta in grupo):
            continue
        principal = prefijo + grupo[0]
        alternativas = (f" Vale cualquiera de: {', '.join(grupo)}." if len(grupo) > 1
                        else "")
        de_quien = f" (participante {pid})" if pid else ""
        estados[principal] = {"status": REQUIRED_MISSING, "candidate_id": None}
        incidencia(principal, REQUIRED_MISSING,
                   f"La plantilla lo requiere{de_quien} y no hay ningun candidato con"
                   " evidencia." + alternativas, [])


def evaluar(case: dict, rules: dict, tipo_tomador: str,
            grupos_plantilla=None) -> tuple[dict, list[dict]]:

    formato = rules.get("formato", {})
    requeridos = grupos_bloqueantes(rules, tipo_tomador, grupos_plantilla)
    confirmacion = rules.get("confirmacion_humana", {}).get("campos", [])
    promedios = rules.get("promedios", {})
    campos_promedio = promedios.get("campos", [])

    estados: dict[str, dict] = {}
    incidencias: list[dict] = []

    def incidencia(ruta, tipo, mensaje, candidatos=None):
        incidencias.append({
            "id": f"issue_{re.sub(r'[^a-z0-9]+', '_', ruta.lower())}_{tipo}",
            "field": ruta,
            "type": tipo,
            "severity": "blocking",
            "message": mensaje,
            "candidate_ids": candidatos or [],
        })

    for ruta, campo in case.get("fields", {}).items():
        candidatos = campo.get("candidates", [])
        if len(candidatos) != 1:
            estados[ruta] = {"status": CONFLICT, "candidate_id": None}
            valores = " | ".join(repr(c["value"]) for c in candidatos)
            if ruta == _buena_pro.RUTA_DECISION:
                mensaje = ("¿Qué ítem de la buena pro es de su cliente? Hasta que se decida, el monto"
                           " referencial y el adjudicado de la obra salen [FALTA]. Opciones: " + valores)
            else:
                mensaje = f"{len(candidatos)} valores distintos con evidencia: {valores}"
            incidencia(ruta, CONFLICT, mensaje, [c["id"] for c in candidatos])
            continue

        unico = candidatos[0]
        valor = unico["value"]

        if unico.get("normalization_error"):
            estados[ruta] = {"status": INVALID, "candidate_id": None}
            incidencia(ruta, INVALID,
                       f"Formato tipado ambiguo o invalido: {unico['normalization_error']}."
                       f" Literal: {valor!r}", [unico["id"]])
            continue

        canonica = _scopes.ruta_canonica(ruta)
        if _fallo_de_formato(formato.get(canonica, {}), valor, canonica):
            estados[ruta] = {"status": INVALID, "candidate_id": None}
            incidencia(ruta, INVALID,
                       f"{formato[canonica].get('mensaje', 'formato invalido')}"
                       f" Valor: {valor!r}",
                       [unico["id"]])
            continue

        if canonica in campos_promedio and _fallo_de_promedio(promedios, unico):
            estados[ruta] = {"status": INVALID, "candidate_id": None}
            incidencia(ruta, INVALID,
                       f"{promedios.get('mensaje', 'promedio sin respaldo')} Evidencia: "
                       + repr(unico["evidences"][0].get("source") if unico.get("evidences") else None),
                       [unico["id"]])
            continue

        if canonica in confirmacion:
            estados[ruta] = {"status": REVIEW_REQUIRED, "candidate_id": unico["id"]}
            incidencia(ruta, REVIEW_REQUIRED,
                       f"Requiere confirmacion del especialista aunque tenga evidencia."
                       f" Valor: {valor!r}", [unico["id"]])
            continue

        estados[ruta] = {"status": RESOLVED, "candidate_id": unico["id"]}

    por_participante = canonicas_por_participante(estados)

    compartidos = [g for g in requeridos
                   if _scopes.raiz_de(g[0]) in _scopes.NS_COMPARTIDO]
    propios = [g for g in requeridos if g not in compartidos]

    ambito_comun: dict[str | None, set[str]] = {
        None: set().union(*por_participante.values()) if por_participante else set()}

    if len(por_participante) > 1 or None not in por_participante:
        por_participante.pop(None, None)

    for lote, ambitos in ((propios, por_participante), (compartidos, ambito_comun)):
        for pid, canonicas in sorted(ambitos.items(), key=lambda x: x[0] or ""):
            _exigir(lote, pid, canonicas, estados, incidencia)

    for nombre, entrada in case.get("lists", {}).items():
        candidatos = entrada.get("candidates", [])
        if len(candidatos) == 1:
            errores = _errores_tipados_lista(nombre, candidatos[0])
            if errores:

                celdas = sorted({(i, c) for i, c, _ in _celdas_con_error(nombre, candidatos[0])})
                estados[nombre] = {"status": REVIEW_REQUIRED, "candidate_id": candidatos[0]["id"],
                                   "celdas_dudosas": [{"fila": i, "campo": c} for i, c in celdas]}
                incidencia(nombre, REVIEW_REQUIRED,
                           "La lista contiene datos o evidencias por revisar; esas celdas salen"
                           " [FALTA]: " + "; ".join(errores),
                           [candidatos[0]["id"]])
            else:
                estados[nombre] = {"status": RESOLVED, "candidate_id": candidatos[0]["id"]}
        else:
            estados[nombre] = {"status": CONFLICT, "candidate_id": None}
            incidencia(nombre, CONFLICT,
                       f"{len(candidatos)} versiones distintas de la lista;"
                       " conservan las obras compatibles y difieren en valores del mismo registro.",
                       [c["id"] for c in candidatos])

    return estados, incidencias


def _casa(patron: str, ruta: str) -> bool:
    if patron.endswith(".*"):
        return ruta == patron[:-2] or ruta.startswith(patron[:-1])
    return ruta == patron


def valor_resuelto(case: dict, estados: dict, cadena: str,
                   manuales: dict | None = None) -> str | None:

    for ruta in cadena.split("|"):
        manual = (manuales or {}).get(ruta.strip()) or {}
        if manual.get("value"):
            return str(manual["value"])
        estado = estados.get(ruta.strip()) or {}
        cid = estado.get("candidate_id")
        if not cid:
            continue
        campo = case.get("fields", {}).get(ruta.strip()) or {}
        elegido = next((c for c in campo.get("candidates", []) if c["id"] == cid), None)
        if elegido is not None and elegido.get("value"):
            return str(elegido["value"])
    return None


def validar_vigencia(case, estados, manuales=None):
    from _derivados import derivar_periodo_cobertura
    rutas = ("cobertura.vigencia_desde", "cobertura.vigencia_hasta", "cobertura.plazo_dias")
    datos = {r: {"value": valor_resuelto(case, estados, r, manuales)} for r in rutas}
    if not any(datos[r]["value"] for r in rutas[:2]):
        return []
    try:
        derivar_periodo_cobertura(datos, dt.date(2000, 1, 1))
    except ValueError as exc:
        campo = "cobertura.vigencia_hasta" if datos["cobertura.vigencia_hasta"]["value"] else "cobertura.vigencia_desde"
        estados[campo] = {"status": INVALID, "candidate_id": None}
        return [{"id": "issue_cobertura_vigencia_invalid", "field": campo, "type": INVALID,
                 "severity": "blocking", "message": str(exc), "candidate_ids": []}]
    return []


def _prefijos_de_identidad(rutas) -> list[str]:
    encontrados = {""}
    for ruta in rutas:
        trozos = ruta.split(".")
        if len(trozos) > 2 and trozos[0] == _scopes.PREFIJO_PERSONA:
            encontrados.add(f"{trozos[0]}.{trozos[1]}.")
        if len(trozos) > 2 and trozos[0] == _scopes.PREFIJO_PARTICIPANTE:
            encontrados.add(f"{trozos[0]}.{trozos[1]}.")
            if len(trozos) > 4 and trozos[2] == _scopes.PREFIJO_PERSONA:
                encontrados.add(".".join(trozos[:4]) + ".")
    return sorted(encontrados)


def _ruta_de_identidad(ruta: str, prefijo: str) -> bool:
    raiz = _scopes.raiz_de(ruta)
    if raiz in _scopes.NS_COMPARTIDO:
        return False
    if f".{_scopes.PREFIJO_PERSONA}." in prefijo or prefijo.startswith(_scopes.PREFIJO_PERSONA + "."):
        return raiz in _scopes.NS_PERSONA
    return True


def no_aplican(case: dict, estados: dict, rules: dict,
               grupos_plantilla=None, manuales: dict | None = None,
               tipo_tomador: str | None = None) -> dict[str, str]:

    reglas = rules.get("no_aplica", {}) or {}
    fields = case.get("fields", {})
    manuales = manuales or {}
    resultado: dict[str, str] = {}

    pedidas = (None if grupos_plantilla is None
               else sorted({ruta for grupo in grupos_plantilla for ruta in grupo}))

    def presente(ruta: str) -> bool:
        return (ruta in fields or ruta in case.get("lists", {}) or ruta in manuales
                or (estados.get(ruta) or {}).get("status") in DECIDIDOS)

    def resuelto(ruta: str) -> bool:
        return bool((estados.get(ruta) or {}).get("candidate_id")) or ruta in manuales

    def pedida(ruta: str) -> bool:
        return pedidas is None or ruta in pedidas

    for par in reglas.get("alternativos", []):
        if len(par) != 2:
            continue
        for a, b in ((par[0], par[1]), (par[1], par[0])):
            if resuelto(a) and not presente(b) and pedida(b) and b not in resultado:
                resultado[b] = f"no aplica: alternativo de {a}, que si esta"

    prefijos = _prefijos_de_identidad(
        [*fields, *case.get("lists", {}), *manuales, *estados])
    for cond in reglas.get("condicionales", []):
        admitidos = {v.strip().upper() for v in cond.get("vale", [])}
        for prefijo in prefijos:
            cadena = "|".join(prefijo + r.strip() for r in cond.get("si", "").split("|"))
            valor = valor_resuelto(case, estados, cadena, manuales)
            if valor is None or valor.strip().upper() not in admitidos:
                continue
            for patron in cond.get("no_aplican", []):
                for ruta in (pedidas or []):
                    if prefijo and not _ruta_de_identidad(ruta, prefijo):
                        continue
                    completa = prefijo + ruta
                    if _casa(patron, ruta) and not presente(completa) and completa not in resultado:
                        resultado[completa] = f"no aplica: {cond['si']} = {valor}"

    if pedidas is not None and tipo_tomador:
        for ruta in reglas.get("por_tipo_tomador", {}).get(tipo_tomador, []):
            if pedida(ruta) and not presente(ruta) and ruta not in resultado:
                resultado[ruta] = f"no aplica: el tomador es {tipo_tomador}"

    for ruta, motivo in resultado.items():
        estados[ruta] = {"status": NOT_APPLICABLE, "candidate_id": None, "auto": motivo}
    return resultado


def copias_por_regla(case: dict, estados: dict, rules: dict, grupos_plantilla=None,
                     manuales: dict | None = None) -> dict[str, dict]:

    manuales = manuales or {}
    if grupos_plantilla is None:
        return {}
    pedidas = {ruta for grupo in grupos_plantilla for ruta in grupo}
    resultado: dict[str, dict] = {}
    for regla in (rules.get("copias", {}) or {}).get("reglas", []):
        campo, desde = regla.get("campo", ""), regla.get("desde", "")
        if (campo not in pedidas or campo in case.get("fields", {}) or campo in manuales
                or (estados.get(campo) or {}).get("status") in DECIDIDOS):
            continue
        valor = valor_resuelto(case, estados, regla.get("si", ""), manuales)
        admitidos = {v.strip().upper() for v in regla.get("vale", [])}
        if valor is None or valor.strip().upper() not in admitidos:
            continue
        resuelta = desde in manuales or (estados.get(desde) or {}).get("status") in (RESOLVED, APPROVED)
        origen = valor_resuelto(case, estados, desde, manuales) if resuelta else None
        if not origen:
            continue
        evidencia = f"{regla.get('motivo', 'regla del perfil')}: {desde} = {origen}"
        resultado[campo] = {"value": origen, "source": "regla del perfil",
                            "method": "derivado", "evidencia": evidencia}
        estados[campo] = {"status": DERIVED, "candidate_id": None, "auto": evidencia,
                          "value": origen}
    return resultado


def aplicar_decisiones(case: dict, estados: dict, incidencias: list[dict],
                       decisions: dict) -> tuple[dict, list[dict], dict]:

    manuales: dict[str, dict] = {}
    resueltas: set[str] = set()
    extra: list[dict] = []
    todas = (decisions or {}).get("decisions", {})
    por_ruta: dict[str, list[str]] = {}
    for issue_id, dec in todas.items():
        por_ruta.setdefault(dec.get("field"), []).append(issue_id)

    def obsoleta(issue_id, ruta, mensaje, tipo="decision_obsoleta"):
        extra.append({"id": f"{issue_id}__obsoleta", "field": ruta or "?",
                      "type": tipo, "severity": "blocking",
                      "message": mensaje, "candidate_ids": []})

    for issue_id, dec in todas.items():
        ruta = dec.get("field")
        accion = dec.get("action")
        por_campo = dec.get("via") == "field"
        if len(por_ruta.get(ruta, [])) > 1:
            obsoleta(issue_id, ruta,
                     f"{ruta} tiene {len(por_ruta[ruta])} decisiones"
                     f" ({', '.join(por_ruta[ruta])}): ninguna se aplica hasta que quede"
                     " una sola en decisions.json.", "decision_duplicada")
            continue

        if por_campo:
            campo = case.get("fields", {}).get(ruta) or case.get("lists", {}).get(ruta) or {}
            actuales = sorted(c["id"] for c in campo.get("candidates", []))
            if actuales != sorted(dec.get("candidates_seen") or []):
                obsoleta(issue_id, ruta,
                         f"El campo {ruta} cambio desde que se decidio: hoy tiene"
                         f" {len(actuales)} candidato(s) con evidencia y la decision se tomo"
                         f" con {len(dec.get('candidates_seen') or [])}. Revisala con"
                         " apply_decisions.py --field.")
                continue
            if ruta not in estados:
                estados[ruta] = {"status": REQUIRED_MISSING, "candidate_id": None}
        elif ruta not in estados:
            obsoleta(issue_id, ruta, f"La decision {issue_id} apunta a un campo que ya no"
                                     " esta en el expediente.")
            continue

        if accion == "select_candidate":
            campo = case.get("fields", {}).get(ruta) or case.get("lists", {}).get(ruta, {})
            cid = dec.get("candidate_id")
            if not any(c["id"] == cid for c in campo.get("candidates", [])):
                extra.append({"id": f"{issue_id}__obsoleta", "field": ruta,
                              "type": "decision_obsoleta", "severity": "blocking",
                              "message": f"El candidato {cid} ya no existe en el"
                                         " expediente; la extraccion cambio desde que se"
                                         " tomo la decision.", "candidate_ids": []})
                continue
            estados[ruta] = {"status": APPROVED, "candidate_id": cid}
            resueltas.add(ruta)
        elif accion == "enter_value":
            estados[ruta] = {"status": APPROVED, "candidate_id": None}
            manuales[ruta] = {"value": dec["value"],
                              "source": dec.get("source") or "decision humana",
                              "method": "approved", "decision": issue_id}
            resueltas.add(ruta)
        elif accion == "not_applicable":
            estados[ruta] = {"status": NOT_APPLICABLE, "candidate_id": None}
            resueltas.add(ruta)
        elif accion == "accept_missing":

            estados[ruta] = {"status": ACCEPTED_MISSING, "candidate_id": None}
            resueltas.add(ruta)

    for ruta, hoja in _buena_pro.item_elegido(case, estados).items():
        if ruta in manuales or ruta in por_ruta:
            continue
        estados[ruta] = {"status": APPROVED, "candidate_id": None}
        manuales[ruta] = hoja
        resueltas.add(ruta)

    quedan = [i for i in incidencias if i["field"] not in resueltas]
    return estados, quedan + extra, manuales


def resolucion(estados: dict, politica: str) -> dict[str, str]:
    permitidos = {RESOLVED, APPROVED}
    sin_item = (estados.get(_buena_pro.RUTA_DECISION) or {}).get("status") == CONFLICT
    if politica == "revision_ia":

        permitidos.add(REVIEW_REQUIRED)

    return {ruta: e["candidate_id"] for ruta, e in estados.items()
            if e["status"] in permitidos and e["candidate_id"]
            and not (sin_item and ruta in _buena_pro.DEPENDIENTES)}
