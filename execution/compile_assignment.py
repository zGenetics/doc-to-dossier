"""Calcula los datos de cada formato respetando su ámbito y las decisiones registradas."""
import argparse
import datetime as dt
import json
import logging
import os
import sys
from decimal import Decimal
from pathlib import Path

import _decisiones_experiencia
import _scopes
import _seleccion_formatos
import _socios
from _case import RESERVADAS, es_hoja
from _derivados import (derivar_cobertura, derivar_consorcio, derivar_entrega, derivar_nacimiento,
                        derivar_no_aplica_del_consorcio, derivar_obra_defaults)
from _listas import (aplicar_titulo_corto, aviso_similar, completar_consorcio, completar_opcionales,
                     participantes_consorcio,
                     completar_plazo, completar_ubicacion, decisiones_vigentes,
                     filtrar_experiencia, MOVER, mover_entre_listas, OTRA_LISTA,
                     ordenar_experiencia, ordenar_fianzas, representantes_adicionales,
                     gerentes_administracion, gerentes_generales,
                     accionistas_mas_de, beneficiarios_finales_de)
from _sustento import (EN_EJECUCION, EXPERIENCIA, cargar_reglas as cargar_reglas_sustento,
                       valor as fila_valor)
from _templates import grupos_de_plantilla, ruta_de_marcadores

logging.basicConfig(
    stream=sys.stderr,
    level=os.environ.get("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger(Path(__file__).stem)

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")


class AmbitoImposible(Exception):
    pass


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--approved", required=True,
                   help="approved.json maestro (salida de validate_case.py)")
    p.add_argument("--manifest", required=True, help="case_manifest.json del expediente")
    p.add_argument("--assignment", action="append", default=[], metavar="ID",
                   help="Solo esta asignacion. Repetible. Sin el flag, todas.")
    p.add_argument("--out-dir", required=True,
                   help="Carpeta donde escribir approved/<assignment_id>.json")
    p.add_argument("--marcadores-dir", default="execution/marcadores",
                   help="Raiz de las recetas de marcadores (default: execution/marcadores)")
    p.add_argument("--rules", required=True,
                   help="Reglas versionadas (execution/rules/*.json). Con ellas, una"
                        " plantilla conjunta solo se detiene por un campo GRAVE que"
                        " tendria que salir de un miembro; el resto sale [FALTA] como en"
                        " cualquier otro ambito. Tambien traen la seccion `cobertura`"
                        " (porcentaje y dias) con la que se calculan los Datos de Cobertura."
                        " Configura esa sección para activar los cálculos opcionales.")
    p.add_argument("--sustento-rules", default=None,
                   help="Reglas de sustento de experiencia (default:"
                        " execution/rules/sustento_experiencia_v1.json): que acredita una obra,"
                        " ventana de anios, aviso del 75 %% y conectores del titulo corto.")
    p.add_argument("--experiencias", default=None,
                   help="Decisiones del especialista por obra de experiencia"
                        " (decidir_experiencia.py): dejar fuera, pedir o incluir como"
                        " provisional. Sin el flag, cada obra sale segun su sustento.")
    p.add_argument("--fecha", default=dt.date.today().isoformat(),
                   help="Fecha de la entrega (YYYY-MM-DD, default hoy). Sale en todo pie"
                        " FECHA: y es la base de la vigencia de la cobertura. Fijarla"
                        " hace la corrida reproducible.")
    p.add_argument("--report", default=None,
                   help="Ruta opcional para persistir el reporte completo de compilacion."
                        " Con --resumen, el default es <out-dir>/_compilacion.json.")
    p.add_argument("--resumen", action="store_true",
                   help="Imprime una vista corta y persiste el reporte completo en --report"
                        " o <out-dir>/_compilacion.json.")
    return p.parse_args()


def campos_graves(rules: dict) -> set[str]:
    catalogos = rules.get("bloqueantes", {})
    return {ruta
            for tipo, lista in catalogos.items()
            if not tipo.startswith("_")
            for ruta in lista
            if not ruta.startswith("_")}


def cargar(ruta: str, etiqueta: str) -> dict:
    path = Path(ruta)
    if not path.is_file():
        raise FileNotFoundError(f"No existe el JSON de {etiqueta}: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def hojas_y_listas(nodo, prefijo: str = "") -> dict[str, object]:
    salida: dict[str, object] = {}
    if isinstance(nodo, dict):
        if es_hoja(nodo):
            return {prefijo: nodo}
        for clave, valor in nodo.items():
            if clave.startswith("_") or (not prefijo and clave in RESERVADAS):
                continue
            salida.update(hojas_y_listas(valor, f"{prefijo}.{clave}" if prefijo else clave))
    elif isinstance(nodo, list):
        if nodo:
            salida[prefijo] = nodo
    return salida


def anidar(plano: dict[str, object]) -> dict:
    salida: dict = {}
    for ruta, valor in sorted(plano.items()):
        nodo = salida
        partes = ruta.split(".")
        for parte in partes[:-1]:
            nodo = nodo.setdefault(parte, {})
        nodo[partes[-1]] = valor
    return salida


def quitar_telefonos_incompletos(proyectado: dict) -> None:
    from _parse_ficha_ruc_personas import telefono_parcial_de_ficha

    for ruta, nodo in list(proyectado.items()):
        if (ruta.endswith(".telefono") and isinstance(nodo, dict)
                and telefono_parcial_de_ficha(nodo)):
            del proyectado[ruta]
        elif isinstance(nodo, list):
            proyectado[ruta] = [
                {k: v for k, v in fila.items() if k != "telefono"}
                if isinstance(fila, dict) and isinstance(fila.get("telefono"), dict)
                and telefono_parcial_de_ficha(fila["telefono"]) else fila
                for fila in nodo
            ]


def grupos_de(assignment: dict, base: Path) -> list[tuple[str, ...]] | None:
    try:
        ruta = ruta_de_marcadores(base, assignment["insurer"], assignment["template"])
    except (ValueError, FileNotFoundError) as exc:
        log.warning("%s: sin receta de marcadores (%s). No se comprueba que"
                    " la proyeccion cubra el formato.", assignment["id"], exc)
        return None
    return grupos_de_plantilla(ruta)


def compilar(assignment: dict, maestro: dict, base_marcadores: Path,
             representante_comun: str | None = None,
             graves: set[str] | None = None,
             fecha: dt.date | None = None,
             reglas_cobertura: dict | None = None,
             reglas_obra: dict | None = None,
             reglas_sustento: dict | None = None,
             decisiones_obras: dict[str, dict[str, dict]] | None = None,
             seleccion_experiencias: dict | None = None) -> dict:

    _seleccion_formatos.comprobar([assignment], base_marcadores)
    scope = assignment["scope"]
    plano = hojas_y_listas(maestro)
    _scopes.comprobar_existe(scope, plano)

    mapa = _scopes.proyectar(plano, scope, representante_comun)
    if scope == _scopes.NS_CONSORCIO and representante_comun:
        for ruta, hoja in plano.items():
            canonica = _scopes.heredable(ruta, representante_comun)
            propia = plano.get(mapa.get(canonica), {})
            if (canonica == "tomador.domicilio_legal" and isinstance(hoja, dict)
                    and str(hoja.get("value") or "").strip()
                    and isinstance(propia, dict) and propia.get("falta_aceptada")):
                mapa[canonica] = ruta
    proyectado = {canonica: plano[origen] for canonica, origen in mapa.items()}
    quitar_telefonos_incompletos(proyectado)
    avisos = []

    proyectado.update(derivar_obra_defaults(proyectado, reglas_obra or {}))
    from _derivados import derivar_obligacion, depurar_denominacion
    proyectado.update(depurar_denominacion(proyectado))
    proyectado.update(derivar_obligacion(proyectado))
    proyectado.update(derivar_nacimiento(proyectado))
    sin_regla: list[str] = []
    if fecha is not None:
        proyectado.update(derivar_entrega(fecha))
        derivados = derivar_cobertura(proyectado, fecha, reglas_cobertura or {})
        proyectado.update(derivados)
        sin_regla = sorted(r for r, h in derivados.items() if h.get("no_aplica"))
        if sin_regla:
            log.warning("%s: %s; %s salen en blanco. Hace falta una regla o el dato"
                        " explicito para esa modalidad.", assignment["id"],
                        derivados[sin_regla[0]]["source"], ", ".join(sin_regla))

    notas_manuales, orden = [], {}
    receta = grupos_de(assignment, base_marcadores)
    grupos = receta or []
    imprime = {ruta for grupo in grupos for ruta in grupo}
    if receta is not None:
        from _templates import comprobar_destinatario, valores_por_defecto, revision_manual, orden_listas
        from _derivados import hoja
        ruta_receta = ruta_de_marcadores(base_marcadores, assignment["insurer"], assignment["template"])
        comprobar_destinatario(ruta_receta, scope, proyectado)
        notas_manuales, orden = revision_manual(ruta_receta), orden_listas(ruta_receta)
        for campo, regla in valores_por_defecto(ruta_receta).items():
            actual = proyectado.get(campo) or {}
            if (campo in imprime and not actual.get("value") and not actual.get("no_aplica")
                    and not actual.get("falta_aceptada")):
                proyectado[campo] = hoja(regla["value"], regla["evidencia"])
    if scope == _scopes.NS_CONSORCIO:
        proyectado.update(derivar_no_aplica_del_consorcio(proyectado, imprime if receta else None))

    if receta is None or {"consorcio.nombre", "consorcio.ruc"} & imprime:
        proyectado.update(derivar_consorcio(
            proyectado, mapa, scope == _scopes.NS_CONSORCIO, not maestro.get("participants")))
    campos_facturacion = {"tomador.razon_social_facturacion", "tomador.ruc_facturacion"}
    if imprime & campos_facturacion:
        from _derivados import derivar_facturacion
        proyectado.update(derivar_facturacion(
            proyectado, maestro.get("participants") or {}, scope == _scopes.NS_CONSORCIO))

    reporta = (lambda lista: receta is None or lista in imprime)
    sustento = reglas_sustento if reglas_sustento is not None else cargar_reglas_sustento()

    excluidas: list[dict] = []
    seleccion_efectiva: dict = {}
    antiguas: list[dict] = []
    titulos_no_usados: list[dict] = []
    plazos_derivados: list[str] = []
    ubicaciones_derivadas: list[str] = []
    provisionales: list[dict] = []
    sin_fila: list[dict] = []
    movidas: list[dict] = []
    aviso: dict | None = None

    if "participantes_consorcio" not in proyectado and (receta is None or "participantes_consorcio" in imprime):
        if scope == _scopes.NS_CONSORCIO or not maestro.get("participants"):
            proyectado["participantes_consorcio"] = participantes_consorcio(maestro)
    rutas = rutas_de_obras(mapa)
    if scope.startswith("participant:"):
        rutas = {l: f"participants.{scope.split(':', 1)[1]}.{l}" for l in rutas}
    por_lista = {lista: (decisiones_obras or {}).get(rutas[lista]) or {} for lista in rutas}

    def huerfana(lista: str, d: dict) -> dict:
        return {"lista": rutas[lista], "id": d["id"], "obra": d.get("obra"),
                "accion": d.get("accion"), "por_que": d["por_que"]}

    originales = {l: proyectado[l] for l in rutas if isinstance(proyectado.get(l), list)}
    a_mover = {}
    for lista, filas in originales.items():
        vigentes, huerfanas = decisiones_vigentes(
            filas, {i: d for i, d in por_lista[lista].items() if d.get("accion") in MOVER})
        a_mover[lista] = vigentes
        if reporta(lista):
            sin_fila += [huerfana(lista, d) for d in huerfanas]
    if any(a_mover.values()):
        nuevas, movidas_aqui, no_movidas = mover_entre_listas(originales, a_mover)
        for lista in rutas:
            if nuevas.get(lista):
                proyectado[lista] = nuevas[lista]
            else:
                proyectado.pop(lista, None)
        movidas = [m for m in movidas_aqui if reporta(m["de"]) or reporta(m["a"])]
        sin_fila += [huerfana(MOVER[d["accion"]][0], d) for d in no_movidas
                     if reporta(MOVER[d["accion"]][0])]

    for lista in (EXPERIENCIA, EN_EJECUCION):
        if not isinstance(proyectado.get(lista), list):
            if not scope.startswith("persona:"):
                _decisiones_experiencia.seleccion_para(seleccion_experiencias, rutas[lista], [])
            continue
        filas, plazos = completar_plazo(proyectado[lista])
        filas, ubicaciones = completar_ubicacion(filas)
        if lista in imprime:
            plazos_derivados += plazos
            ubicaciones_derivadas += ubicaciones
        decisiones, huerfanas = decisiones_vigentes(
            filas, {i: d for i, d in por_lista[lista].items() if d.get("accion") not in MOVER})
        seleccion = _decisiones_experiencia.seleccion_para(seleccion_experiencias, rutas[lista], filas)
        dentro, fuera, viejas = filtrar_experiencia(filas, lista, sustento, fecha, decisiones, seleccion)
        from _listas import id_fila
        seleccion_efectiva[lista] = {"incluidas": [id_fila(f) for f in dentro],
            "excluidas": [{"id": id_fila(e["registro"]), "motivo": e["motivo"]} for e in fuera]}
        if reporta(lista):
            excluidas += fuera
            antiguas += viejas
            sin_fila += [huerfana(lista, d) for d in huerfanas]

        dentro = [dict(f) for f in dentro]
        for fila in dentro:
            fila.pop("_movida", None)
            marca = fila.pop("_provisional", None)
            if marca and reporta(lista):
                provisionales.append({"lista": lista, "id": fila_valor(fila, "_id"),
                                      "entidad": fila_valor(fila, "entidad"),
                                      "licitacion_objeto": fila_valor(fila, "licitacion_objeto"),
                                      **marca})
        for excluida in fuera:
            excluida["registro"] = {k: v for k, v in excluida["registro"].items() if k != "_movida"}
        if lista == EXPERIENCIA:
            dentro = ordenar_experiencia(dentro, sustento)
            aviso = aviso_similar(dentro, (proyectado.get("obra.monto_contrato")
                                           or proyectado.get("obra.monto_referencial")
                                           or {}).get("value"), sustento,
                                  (proyectado.get("obra.monto_referencial") or {}).get("value"))
        dentro, no_usados = aplicar_titulo_corto(dentro, lista, sustento)
        if lista in imprime:
            titulos_no_usados += no_usados
        if lista in orden:
            from _listas import ordenar_cronologicamente
            dentro = ordenar_cronologicamente(dentro, orden[lista])
        proyectado[lista] = completar_opcionales(completar_consorcio(dentro), lista)
        if not proyectado[lista]:
            del proyectado[lista]
    if plazos_derivados:
        log.info("%s: plazo derivado de las dos fechas en %s", assignment["id"],
                 ", ".join(plazos_derivados))
    if ubicaciones_derivadas:
        log.info("%s: ubicacion tomada del domicilio del contratante en %s", assignment["id"],
                 ", ".join(ubicaciones_derivadas))
    if isinstance(proyectado.get("fianzas_vigentes"), list):
        proyectado["fianzas_vigentes"] = ordenar_fianzas(proyectado["fianzas_vigentes"])

    partes = _scopes.partes(scope)
    prefijo_personas = ("personas." if partes["tipo"] == "tomador"
                        else _scopes._prefijo_participante(partes["participante"]) + "personas."
                        if partes["tipo"] == "participant" else "")
    if prefijo_personas:
        principal = {c[len("representante."):]: h for c, h in proyectado.items()
                     if c.startswith("representante.") and isinstance(h, dict)}
        por_documento = _socios.personas_por_documento(plano, prefijo_personas, principal)
        for lista in ("accionistas", "representantes_legales"):
            if isinstance(proyectado.get(lista), list):
                proyectado[lista] = _socios.completar_filas_con_personas(proyectado[lista], por_documento)

    otros = representantes_adicionales(proyectado.get("representantes_legales"),
                                       (proyectado.get("representante.dni") or {}).get("value"))
    if otros is not None:
        proyectado["representantes_adicionales"] = otros

        proyectado["gerentes_administracion"] = gerentes_administracion(otros)
    if "gerentes_generales" in imprime and isinstance(proyectado.get("representantes_legales"), list):
        generales = gerentes_generales(proyectado["representantes_legales"])
        if generales is None:
            avisos.append({"tipo": "gerentes_generales_ambiguos",
                           "campo": "representantes_legales.cargo",
                           "mensaje": "Varios representantes figuran como GERENTE GENERAL; "
                                      "la ficha deja ese bloque sin dato para revisión."})
            log.warning("%s: varios representantes figuran como gerente general; revisar la ficha",
                        assignment["id"])
        else:
            proyectado["gerentes_generales"] = generales
            if not generales:
                avisos.append({"tipo": "gerente_general_no_identificado",
                               "campo": "representantes_legales.cargo",
                               "mensaje": "Ningún representante figura como GERENTE GENERAL; "
                                          "la ficha deja ese bloque sin dato para revisión."})

    representacion = str((proyectado.get("tomador.tipo_representacion") or {}).get("value") or "").upper()
    aviso_conjunto = None
    if ("CONJUNTA" in representacion and any(r.startswith("representante.") for r in imprime)
            and not any(r.startswith("representantes_adicionales") for r in imprime)):
        aviso_conjunto = {"tipo_representacion": representacion,
                          "otros_firmantes": [
                              {"nombre": (f.get("nombre") or {}).get("value"),
                               "documento": (f.get("documento") or {}).get("value")}
                              for f in (otros or [])]}
    mayores = accionistas_mas_de(proyectado.get("accionistas"))
    if mayores is not None:
        proyectado["accionistas_relevantes"] = mayores

        proyectado["accionistas_diez_o_mas"] = accionistas_mas_de(
            proyectado.get("accionistas"), Decimal("10"), incluye_umbral=True)

    if not proyectado.get("beneficiarios_finales"):
        finales = beneficiarios_finales_de(proyectado.get("accionistas"))
        if finales:
            proyectado["beneficiarios_finales"] = finales

    heredados = sorted(
        c for c, origen in mapa.items()
        if representante_comun and scope == _scopes.NS_CONSORCIO
        and _scopes.heredable(origen, representante_comun) == c)

    def aceptada(ruta: str) -> bool:
        return isinstance(proyectado.get(ruta), dict) and bool(proyectado[ruta].get("falta_aceptada"))

    sin_dato = [grupo[0] for grupo in grupos if not any(r in proyectado for r in grupo)]
    aceptadas = [grupo[0] for grupo in grupos
                 if any(aceptada(r) for r in grupo)
                 and not any(r in proyectado and not aceptada(r) for r in grupo)]
    faltan = sin_dato + aceptadas

    if scope == _scopes.NS_CONSORCIO:

        del_miembro = [r for r in sin_dato
                       if _scopes.raiz_de(r) not in _scopes.NS_COMPARTIDO]

        if graves is not None:
            del_miembro = [r for r in del_miembro if r in graves]
        if del_miembro:
            raise AmbitoImposible(
                f"{assignment['id']}: la plantilla conjunta imprime"
                f" {', '.join(del_miembro)} y el namespace `consorcio` no lo tiene. No se"
                f" toma el dato de ningun miembro: hace falta extraer los datos del"
                f" propio consorcio (contrato y promesa de consorcio).")

    salida = anidar(proyectado)
    if maestro.get("cliente_dir"):
        salida["cliente_dir"] = maestro["cliente_dir"]
    return {"json": salida, "campos": len(proyectado), "heredados": heredados, "revision_manual": notas_manuales,
            "seleccion_experiencias": seleccion_efectiva,
            "marcadores_sin_dato": sorted(faltan), "sin_regla": sin_regla,
            "experiencia_excluidas": excluidas, "plazos_derivados": plazos_derivados,
            "ubicaciones_derivadas": ubicaciones_derivadas, "experiencia_antiguas": antiguas,
            "aviso_similar": aviso if EXPERIENCIA in imprime else None,
            "aviso_representacion_conjunta": aviso_conjunto,
            "titulos_no_usados": titulos_no_usados,
            "experiencia_provisionales": provisionales, "decisiones_sin_fila": sin_fila,
            "obras_movidas": movidas, "avisos": avisos}


def rutas_de_obras(mapa: dict[str, str]) -> dict[str, str]:
    rutas = {lista: mapa.get(lista) for lista in (EXPERIENCIA, EN_EJECUCION)}
    for lista, ruta in list(rutas.items()):
        otra = OTRA_LISTA[lista]
        if ruta is None and rutas.get(otra):
            rutas[lista] = rutas[otra][: -len(otra)] + lista
    return {lista: ruta or lista for lista, ruta in rutas.items()}


def run(args: argparse.Namespace) -> dict:
    maestro = cargar(args.approved, "approved maestro")
    manifest = cargar(args.manifest, "manifiesto")
    asignaciones = manifest.get("template_assignments") or []
    if not asignaciones:
        raise ValueError(
            f"El manifiesto no declara ninguna template_assignment: {args.manifest}."
            " Correlo con init_case.py --assignment.")

    if args.assignment:
        conocidas = {a["id"] for a in asignaciones}
        desconocidas = [i for i in args.assignment if i not in conocidas]
        if desconocidas:
            raise ValueError(f"El manifiesto no tiene la asignacion {desconocidas[0]!r}."
                             f" Hay: {', '.join(sorted(conocidas))}")
        asignaciones = [a for a in asignaciones if a["id"] in args.assignment]

    representante_comun = manifest.get("representante_comun")
    _seleccion_formatos.comprobar(asignaciones, Path(args.marcadores_dir),
                                 manifest["template_assignments"])
    reglas = cargar(args.rules, "reglas")
    graves = campos_graves(reglas)
    reglas_cobertura = reglas.get("cobertura") or {}
    reglas_obra = {**(reglas.get("obra_defaults") or {}),
                   **{k: v for k, v in (reglas.get("defaults_perfil") or {}).items()
                      if not k.startswith("_")}}
    reglas_sustento = cargar_reglas_sustento(args.sustento_rules)
    log.info("Sustento de experiencia: %s", reglas_sustento.get("version"))
    if args.experiencias and not Path(args.experiencias).is_file():
        raise FileNotFoundError(f"No existe el archivo de decisiones de experiencia: {args.experiencias}")
    seleccion_experiencias = _decisiones_experiencia.cargar(args.experiencias)
    decisiones_obras = _decisiones_experiencia.por_lista(seleccion_experiencias)
    if decisiones_obras:
        log.info("Decisiones del especialista sobre %d obra(s) de experiencia",
                 sum(len(d) for d in decisiones_obras.values()))
    if representante_comun:
        log.info("Representante comun declarado: %s (hereda %s)", representante_comun,
                 ", ".join(_scopes.HERENCIA_CONSORCIO))
    fecha = dt.date.fromisoformat(args.fecha)
    log.info("Fecha de entrega: %s%s", fecha.isoformat(),
             "" if reglas_cobertura else " (las reglas no traen `cobertura`: no se calculan"
             " Datos de Cobertura)")

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    base_marcadores = Path(args.marcadores_dir)

    resultados = []
    avisadas: set[tuple] = set()
    for asignacion in asignaciones:
        compilado = compilar(asignacion, maestro, base_marcadores, representante_comun,
                             graves, fecha, reglas_cobertura, reglas_obra, reglas_sustento,
                             decisiones_obras, seleccion_experiencias)

        for fila in compilado["experiencia_excluidas"]:
            clave = (fila.get("lista"), fila.get("entidad"), fila.get("licitacion_objeto"))
            if clave not in avisadas:
                avisadas.add(clave)
                log.warning("Obra fuera de %s (%s): %s | %s", fila.get("lista"), fila["motivo"],
                            fila.get("entidad"), fila.get("licitacion_objeto"))
        destino = out_dir / f"{asignacion['id']}.json"
        destino.write_text(json.dumps(compilado["json"], ensure_ascii=False, indent=2),
                           encoding="utf-8")
        log.info("%s (%s): %d campos, %d marcadores sin dato -> %s", asignacion["id"],
                 asignacion["scope"], compilado["campos"],
                 len(compilado["marcadores_sin_dato"]), destino)
        resultados.append({"id": asignacion["id"], "scope": asignacion["scope"],
                           "insurer": asignacion["insurer"], "template": asignacion["template"],
                           "out": str(destino), "campos": compilado["campos"],
                           "revision_manual": compilado["revision_manual"],

                           "heredados": compilado["heredados"],
                           "marcadores_sin_dato": compilado["marcadores_sin_dato"],

                           "sin_regla": compilado["sin_regla"],

                           "experiencia_excluidas": compilado["experiencia_excluidas"],
                           "seleccion_experiencias": compilado["seleccion_experiencias"],

                           "plazos_derivados": compilado["plazos_derivados"],

                           "ubicaciones_derivadas": compilado["ubicaciones_derivadas"],

                           "experiencia_antiguas": compilado["experiencia_antiguas"],

                           "aviso_similar": compilado["aviso_similar"],

                           "aviso_representacion_conjunta": compilado["aviso_representacion_conjunta"],
                           "avisos": compilado["avisos"],

                           "titulos_no_usados": compilado["titulos_no_usados"],

                           "experiencia_provisionales": compilado["experiencia_provisionales"],

                           "decisiones_sin_fila": compilado["decisiones_sin_fila"],

                           "obras_movidas": compilado["obras_movidas"]})

    return {"ok": True, "asignaciones": resultados}


AVISOS_UNICOS = ("aviso_similar", "aviso_representacion_conjunta")


def resumir(resultado: dict, detalle: Path) -> dict:
    incidencias = []
    salidas = []
    for asignacion in resultado["asignaciones"]:
        salidas.append({k: asignacion[k] for k in ("id", "scope", "out")})
        claves = ("experiencia_excluidas", "plazos_derivados", "ubicaciones_derivadas",
                  "experiencia_antiguas", "aviso_similar", "aviso_representacion_conjunta",
                  "titulos_no_usados", "experiencia_provisionales", "decisiones_sin_fila",
                  "obras_movidas", "revision_manual", "avisos")
        if (asignacion["marcadores_sin_dato"] or asignacion["sin_regla"]
                or asignacion["heredados"] or any(asignacion.get(c) for c in claves)):
            incidencias.append({
                "id": asignacion["id"],
                "scope": asignacion["scope"],
                "marcadores_sin_dato": asignacion["marcadores_sin_dato"],
                "sin_regla": asignacion["sin_regla"],
                "heredados": asignacion["heredados"],
                **{c: asignacion.get(c) or (None if c in AVISOS_UNICOS else [])
                   for c in claves},
            })
    return {
        "ok": resultado["ok"],
        "detalle": str(detalle),
        "asignaciones_compiladas": len(resultado["asignaciones"]),
        "salidas": salidas,
        "incidencias": incidencias,
    }


def guardar_reporte(path: Path, resultado: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(resultado, ensure_ascii=False, indent=2), encoding="utf-8")


def main() -> int:
    args = parse_args()
    try:
        salida = run(args)
        reporte = (Path(args.report) if args.report else
                   Path(args.out_dir) / "_compilacion.json" if args.resumen else None)
        if reporte:
            guardar_reporte(reporte, salida)
    except AmbitoImposible as exc:
        log.error("Ambito imposible: %s", exc)
        return 2
    except Exception:
        log.exception("Fallo la compilacion")
        return 1
    stdout = resumir(salida, reporte) if args.resumen else salida
    print(json.dumps(stdout, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
