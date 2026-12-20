import re
from pathlib import Path, PurePosixPath

from _entregables import carpeta
from _sustento import EN_EJECUCION, EXPERIENCIA, en_consorcio, valor

FINANZAS, FORMATOS, LEGAL, EXPERIENCIA_DIR, PROYECTO = (
    "01 Finanzas", "02 Formatos", "03 Legal", "04 Experiencia", "05 Proyecto")
CARPETAS = (FINANZAS, FORMATOS, LEGAL, EXPERIENCIA_DIR, PROYECTO)


POR_CATEGORIA = {"Finanzas": FINANZAS, "Legal": LEGAL, "Identidad": LEGAL,
                 "Experiencia": EXPERIENCIA_DIR, "Proyecto": PROYECTO}
SIN_CLASIFICAR = "sin_clasificar"
INDICE = "INDICE_EXPEDIENTE.txt"
INTERNOS = ("_expediente", "_extraccion", "entregas", "originales")


CLASES = (("contrato", ("soporte_contrato",)),
          ("culminacion", ("soporte_culminacion", "evidencia_culminacion")),
          ("consorcio", ("soporte_consorcio",)))
NOMBRE_CLASE = {"contrato": "contrato", "culminacion": "conformidad o acta",
                "consorcio": "contrato de consorcio"}
LARGO_TITULO = 50


def _reconocidos(doc: dict) -> list[dict]:
    return [t for t in doc.get("tramos", []) if _es_reconocido(t)]


def _es_reconocido(t: dict) -> bool:
    return t.get("tipo") not in (None, SIN_CLASIFICAR) and not t.get("generico")


def _fecha(valor_) -> str:
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", str(valor_ or ""))
    return f"{m.group(3)}/{m.group(2)}/{m.group(1)}" if m else str(valor_ or "")


def _texto_fecha(fecha: dict | None) -> str:
    if not fecha or not fecha.get("valor"):
        return ""
    if fecha.get("tipo") == "caducidad":
        return ", no caduca" if fecha["valor"] == "no_caduca" else f", vence el {_fecha(fecha['valor'])}"
    return " " + _fecha(fecha["valor"])


def paginas(t: dict, corto: bool = False) -> str:
    if t.get("desde") == t.get("hasta"):
        return f"pág. {t.get('desde')}"
    return f"págs. {t.get('desde')}{'-' if corto else '–'}{t.get('hasta')}"


def _etiqueta(t: dict) -> str:
    return t.get("etiqueta") or t.get("tipo") or "Documento"


def meta_tramo(t: dict | None) -> dict | None:
    if not t:
        return None
    return {"tipo": t.get("tipo"), "etiqueta": _etiqueta(t), "fecha": t.get("fecha"),
            "rucs": [r.get("numero") for r in t.get("rucs") or [] if r.get("numero")],
            "dnis": [d.get("numero") for d in t.get("dnis") or [] if d.get("numero")]}


def _meta_unica(tramos: list[dict]) -> dict | None:
    reconocidos = [t for t in tramos if _es_reconocido(t)]
    if not reconocidos:
        return None
    tipos = {t.get("tipo") for t in reconocidos}

    if tipos == {"renta_anual", "constancia_sunat"}:

        anios = {str((t.get("fecha") or {}).get("valor") or "") for t in reconocidos} - {""}

        declarantes = {(t.get("rucs") or [{}])[0].get("numero") for t in reconocidos} - {None}
        if len(anios) == 1 and len(declarantes) <= 1:
            anio = next(iter(anios))
            meta = meta_tramo(next(t for t in reconocidos if t.get("tipo") == "renta_anual"))
            meta["fecha"] = {"tipo": "ejercicio", "valor": anio}
            meta["con_constancia"] = True
            return meta
        return None
    if len({(t.get("tipo"), str(t.get("fecha"))) for t in reconocidos}) != 1:
        return None
    return meta_tramo(reconocidos[0])


def describir(doc: dict | None) -> str:
    if not doc:
        return "no se leyó"
    tramos = doc.get("tramos", [])
    if not _reconocidos(doc):
        return "no se reconoció qué documento es"
    partes = []
    for t in tramos:
        if not _es_reconocido(t):
            partes.append(f"{paginas(t)} sin reconocer")
        else:
            partes.append(f"{_etiqueta(t)}{_texto_fecha(t.get('fecha'))} ({paginas(t)})")
    if len(partes) > 6:
        return f"{len(partes)} tramos, entre ellos " + " · ".join(partes[:4]) + " · …"
    return " · ".join(partes)


def _categorias(doc: dict) -> list[str]:
    categorias = []
    for t in _reconocidos(doc):
        cat = t.get("categoria")
        if cat and cat not in categorias:
            categorias.append(cat)
    return categorias


def carpeta_de(doc: dict | None) -> tuple[str | None, str]:
    if not doc:
        return None, "no se leyó: no se sabe qué documento es"
    categorias = _categorias(doc)
    if not categorias:
        return None, "no se reconoció qué documento es"
    if len(categorias) > 1:
        etiquetas = []
        for t in _reconocidos(doc):
            if _etiqueta(t) not in etiquetas:
                etiquetas.append(_etiqueta(t))
        return None, "mezcla " + ", ".join(etiquetas[:4]) + ": va completo"
    if categorias[0] == "Formatos":
        return None, "formato que trajo el cliente (no es un borrador de esta entrega)"
    destino = POR_CATEGORIA.get(categorias[0])
    if destino is None:
        return None, f"categoría {categorias[0]} sin carpeta"
    return destino, ""


def ruta_segura(*partes: str) -> str:
    limpias = []
    for parte in partes:
        for trozo in re.split(r"[\\/]+", str(parte)):
            if trozo in ("", "."):
                continue
            if trozo == ".." or ":" in trozo:
                raise ValueError(f"Ruta insegura para el ZIP: {'/'.join(partes)!r}")
            limpias.append(trozo)
    if not limpias:
        raise ValueError("Ruta vacía para el ZIP")
    return str(PurePosixPath(*limpias))


def _unico(destino: str, usados: set[str]) -> str:
    if destino.casefold() not in usados:
        usados.add(destino.casefold())
        return destino
    p = PurePosixPath(destino)
    n = 2
    while True:
        candidato = str(p.with_name(f"{p.stem} ({n}){p.suffix}"))
        if candidato.casefold() not in usados:
            usados.add(candidato.casefold())
            return candidato
        n += 1


def clave_de(nombre: str) -> str:
    return str(nombre).replace("\\", "/").casefold()


def _nombre_seguro(texto: str, largo: int = LARGO_TITULO) -> str:
    plano = re.sub(r"\s+", " ", str(texto or "")).strip()
    if len(plano) > largo:
        corte = plano[:largo].rsplit(" ", 1)[0]
        plano = (corte if len(corte) >= largo // 2 else plano[:largo]).rstrip(" ,.;-")
    try:
        return carpeta(plano)
    except ValueError:
        return ""


def _titulo(fila: dict, obra_id: str) -> str:
    for campo in ("titulo_corto", "licitacion_objeto"):
        if valor(fila, campo):
            return str(valor(fila, campo))
    partes = [str(valor(fila, c)) for c in ("entidad", "numero_contrato") if valor(fila, c)]
    return " ".join(partes) or obra_id


def _filas(grupo: dict, lista: str) -> list[dict]:
    filas = grupo.get(lista) or []
    if isinstance(filas, dict):
        filas = filas.get("value") or []
    return [f for f in filas if isinstance(f, dict)]


def _citas(fila: dict) -> list[dict]:
    citas = []
    for clase, campos in CLASES:
        for campo in campos:
            hoja = fila.get(campo)
            if isinstance(hoja, dict) and hoja.get("source") and hoja.get("value") not in (None, ""):
                try:
                    pagina = int(hoja.get("page"))
                except (TypeError, ValueError):
                    pagina = None
                citas.append({"clase": clase, "source": str(hoja["source"]), "page": pagina})
                break
    return citas


def obras(approved: dict | None, estados: dict | None = None,
          empresas: dict | None = None, fecha=None) -> list[dict]:

    if not approved:
        return []
    grupos: list[tuple[str | None, dict]] = [(None, approved)]
    for pid, grupo in (approved.get("participants") or {}).items():
        if isinstance(grupo, dict):
            grupos.append((pid, grupo))
    salida = []
    for pid, grupo in grupos:
        empresa = None
        if pid is not None:
            empresa = ((empresas or {}).get(pid)
                       or valor((grupo.get("tomador") or {}), "razon_social") or pid)
        n = 0
        for lista in (EXPERIENCIA, EN_EJECUCION):
            filas = _filas(grupo, lista)
            seleccionadas, motivos = None, {}
            if lista == EXPERIENCIA:
                from _listas import seleccionar_mejores, id_fila
                from _sustento import cargar_reglas, MOTIVO_SIN_ROL, MOTIVO_ROL_DESCONOCIDO, rol_consorcio
                reglas = cargar_reglas()
                aplicables = []
                for f in filas:
                    rol = rol_consorcio(f)
                    if en_consorcio(f) and rol not in reglas["roles_que_acreditan"]:
                        motivos[id_fila(f)] = MOTIVO_SIN_ROL if rol else MOTIVO_ROL_DESCONOCIDO
                    else:
                        aplicables.append(f)
                admitidas, no_elegidas = seleccionar_mejores(aplicables, reglas)
                seleccionadas = {id_fila(f) for f in admitidas}
                motivos.update({id_fila(f): "fuera de las tres mejores experiencias aplicables" for f in no_elegidas})
            for fila in filas:
                n += 1
                from _listas import id_fila
                obra_id = id_fila(fila)
                titulo = _titulo(fila, obra_id)
                nombre = f"{n:02d} {_nombre_seguro(titulo)}".rstrip()
                if lista == EN_EJECUCION:
                    nombre += " (en ejecución)"
                seleccionada = seleccionadas is None or id_fila(fila) in seleccionadas
                estado_compilado = (estados or {}).get((pid, obra_id))
                if estado_compilado is not None:
                    seleccionada = estado_compilado.startswith("en el formato")
                partes = [EXPERIENCIA_DIR] + ([carpeta(str(empresa))] if empresa else []) + [nombre]
                salida.append({
                    "clave": f"{pid or ''}/{obra_id}", "id": obra_id, "empresa": empresa,
                    "lista": lista, "titulo": re.sub(r"\s+", " ", titulo).strip(),
                    "entidad": valor(fila, "entidad"), "carpeta": ruta_segura(*partes),
                    "estado": estado_compilado or (None if seleccionada else
                        "no seleccionada: " + motivos.get(id_fila(fila), "no aplicable")),
                    "seleccionada": seleccionada,
                    "en_consorcio": en_consorcio(fila),
                    "monto": valor(fila, "monto_contrato"),
                    "pct_participacion": valor(fila, "pct_participacion"),
                    "citas": _citas(fila), "notas": []})
    return salida


def _faltan(obra: dict) -> list[str]:
    tiene = {c["clase"] for c in obra["citas"]}
    pide = ["contrato"] if obra["lista"] == EN_EJECUCION else ["contrato", "culminacion"]
    if obra.get("en_consorcio"):
        pide.append("consorcio")
    return [f"no cita su {NOMBRE_CLASE[c]}" for c in pide if c not in tiene]


def titulares_por_ruc(approved: dict | None) -> dict[str, set[str]]:
    resultado: dict[str, set[str]] = {}
    for pid, grupo in ((approved or {}).get("participants") or {}).items():
        ruc = re.sub(r"\D", "", str(valor(grupo.get("tomador") or {}, "ruc") or ""))
        if len(ruc) == 11:
            resultado.setdefault(ruc, set()).add(pid)
    return resultado


def plan(originales: list[dict], inventario: dict, formatos: list[dict],
         lista_obras: list[dict] | None = None, paginas_pdf: dict | None = None,
         titulares: dict[str, set[str]] | None = None) -> list[dict]:

    lista_obras = lista_obras or []
    paginas_pdf = paginas_pdf or {}
    por_archivo = {clave_de(d["file"]): d for d in inventario.get("documentos", [])}
    por_original = {clave_de(o["archivo"]): o for o in originales}
    usados: set[str] = set()
    titulares = titulares or {}

    def dueno(o, tramos):
        if o.get("de"):
            return o["de"]
        actores = {pid for t in tramos if t.get("categoria") in ("Finanzas", "Identidad", "Legal")
                   and t.get("tipo") not in ("contrato_consorcio", "promesa_consorcio")
                   for dato in t.get("rucs", []) for pid in titulares.get(dato.get("numero"), ())}
        return next(iter(actores)) if len(actores) == 1 else None

    citados: dict[str, dict[int, list[tuple[dict, str]]]] = {}
    for obra in lista_obras:
        for cita in obra["citas"]:
            clave = clave_de(cita["source"])
            doc, original = por_archivo.get(clave), por_original.get(clave)
            que = NOMBRE_CLASE[cita["clase"]]
            nombre = Path(cita["source"].replace("\\", "/")).name
            if original is None or doc is None:
                obra["notas"].append(f"su {que} se citó de «{nombre}», que no está en el expediente")
                continue
            indice_t = next((i for i, t in enumerate(doc.get("tramos", []))
                             if cita["page"] is not None and t["desde"] <= cita["page"] <= t["hasta"]), None)
            if indice_t is None:
                obra["notas"].append(f"su {que} se citó de la pág. {cita['page']} de «{nombre}»,"
                                     " que no tiene esa página")
                continue
            t = doc["tramos"][indice_t]
            if not _es_reconocido(t):
                obra["notas"].append(f"su {que} está en «{nombre}», pág. {cita['page']}, pero no se"
                                     f" reconocieron sus límites ({paginas(t)} sin reconocer): búscalo"
                                     " en el original")
                continue
            lista = citados.setdefault(clave, {}).setdefault(indice_t, [])
            if all(o is not obra for o, _ in lista):
                lista.append((obra, cita["clase"]))

    salida = []
    for o in sorted(originales, key=lambda x: clave_de(x["archivo"])):
        clave = clave_de(o["archivo"])
        doc = por_archivo.get(clave)
        nombre = Path(str(o.get("nombre") or o["archivo"]).replace("\\", "/")).name
        tramos = (doc or {}).get("tramos", [])
        reconocidos = [i for i, t in enumerate(tramos) if _es_reconocido(t)]
        tipos = {_etiqueta(tramos[i]) for i in reconocidos}
        titulo_documento = next(iter(tipos)) if len(tipos) == 1 else None
        meta_entero = _meta_unica(tramos)
        de_entero = dueno(o, (tramos[i] for i in reconocidos))
        citas = citados.get(clave, {})
        obras_del_archivo = []
        for i in sorted(citas):
            for obra, _ in citas[i]:
                if all(x is not obra for x in obras_del_archivo):
                    obras_del_archivo.append(obra)
        mixto = len(_categorias(doc)) > 1 if doc else False

        def entero(destino_carpeta, motivo, obra=None, partes_extra=()):
            partes = [destino_carpeta] if destino_carpeta else []
            partes += list(partes_extra)
            salida.append({"origen": o["origen"], "destino": _unico(ruta_segura(*partes, nombre), usados),
                           "carpeta": destino_carpeta, "motivo": motivo, "contiene": describir(doc),
                           "de": de_entero, "obra": obra["clave"] if obra else None,
                           "archivo": nombre, "ruta_origen": o["archivo"], "titulo_documento": titulo_documento,
                           "tramo": meta_entero})

        if (citas and len(reconocidos) == len(tramos) and set(citas) == set(reconocidos)
                and (len(obras_del_archivo) == 1 or len(reconocidos) == 1)):
            for obra in obras_del_archivo:
                salida.append({"origen": o["origen"],
                               "destino": _unico(ruta_segura(obra["carpeta"], nombre), usados),
                               "carpeta": EXPERIENCIA_DIR, "motivo": "", "contiene": describir(doc),
                               "de": de_entero, "obra": obra["clave"], "archivo": nombre, "ruta_origen": o["archivo"],
                               "titulo_documento": titulo_documento, "tramo": meta_entero})
            continue

        recortar = bool(citas) or mixto
        motivo_no = None
        if recortar:
            if (doc or {}).get("unidad", "pagina") != "pagina" or not nombre.lower().endswith(".pdf"):
                motivo_no = "no es un PDF"
            elif paginas_pdf.get(clave) is None:
                motivo_no = "el PDF no se pudo abrir (cifrado o dañado)"
            elif paginas_pdf[clave] != doc.get("pages_total"):
                motivo_no = (f"el PDF tiene {paginas_pdf[clave]} páginas y el inventario"
                             f" {doc.get('pages_total')}")

        if not recortar or motivo_no:
            destino_carpeta, motivo = carpeta_de(doc)
            if mixto and motivo_no:
                motivo += f"; no se separó: {motivo_no}"
            extra = [carpeta(de_entero)] if destino_carpeta and de_entero else []
            entero(destino_carpeta, motivo, partes_extra=extra)
            if motivo_no:
                donde = salida[-1]["destino"]
                for i, lista in citas.items():
                    for obra, clase in lista:
                        obra["notas"].append(f"su {NOMBRE_CLASE[clase]} está en «{donde}», {paginas(tramos[i])}:"
                                             f" no se pudo separar ({motivo_no})")
            continue

        separados, sin_asociar = [], []
        stem = Path(nombre).stem
        for i, t in enumerate(tramos):
            de_tramo = dueno(o, (t,))
            base = {"fuente": o["origen"], "desde": t["desde"], "hasta": t["hasta"], "motivo": "",
                    "archivo": nombre, "ruta_origen": o["archivo"], "de": de_tramo,
                    "titulo_documento": f"{_etiqueta(t)} ({paginas(t, True)})", "tramo": meta_tramo(t),
                    "contiene": f"{_etiqueta(t)}, {paginas(t)} de «{nombre}»"}
            if i in citas:
                for obra, _ in citas[i]:
                    destino = _unico(ruta_segura(obra["carpeta"], f"{_etiqueta(t)} ({paginas(t, True)}).pdf"), usados)
                    salida.append({**base, "destino": destino, "carpeta": EXPERIENCIA_DIR, "obra": obra["clave"]})
                    separados.append(destino)
            elif (mixto and _es_reconocido(t) and POR_CATEGORIA.get(t.get("categoria"))
                  and t.get("categoria") != "Experiencia"):

                cat = POR_CATEGORIA[t["categoria"]]
                partes = [cat] + ([carpeta(de_tramo)] if de_tramo else [])
                archivo = f"{_nombre_seguro(stem, 60)} - {_etiqueta(t)} ({paginas(t, True)}).pdf"
                destino = _unico(ruta_segura(*partes, archivo), usados)
                salida.append({**base, "destino": destino, "carpeta": cat, "obra": None})
                separados.append(destino)
            elif _es_reconocido(t):
                sin_asociar.append(f"{_etiqueta(t)} ({paginas(t)})")
        motivo = "se separó en " + "; ".join(separados)
        if sin_asociar:
            motivo += ". Sin asociar a una obra: " + ", ".join(sin_asociar)
        motivo += ". Este es el original completo"
        salida.append({"origen": o["origen"], "destino": _unico(ruta_segura(nombre), usados),
                       "carpeta": None, "motivo": motivo, "contiene": describir(doc), "de": de_entero,
                       "obra": None, "archivo": nombre, "ruta_origen": o["archivo"],
                       "separado": True, "sin_asociar": len(sin_asociar)})

    for obra in lista_obras:
        obra["notas"].extend(_faltan(obra))
    for f in sorted(formatos, key=lambda x: (x["aseguradora"], x["resto"])):
        destino = ruta_segura(FORMATOS, carpeta(f["aseguradora"]), f["resto"])
        salida.append({"origen": f["origen"], "destino": _unico(destino, usados), "carpeta": FORMATOS,
                       "motivo": "", "contiene": "borrador de esta entrega",
                       "scope": f.get("scope"),
                       "aseguradora": f["aseguradora"], "obra": None, "editado": bool(f.get("editado"))})
    return salida


def aplicar_separacion_revisada(entradas: list[dict], originales: list[dict], revisada: dict,
                               paginas_pdf: dict, shas: dict,
                               lista_obras: list[dict] | None = None,
                               omitidos: set[str] | None = None) -> list[dict]:

    if not isinstance(revisada, dict) or revisada.get("formato") != "separacion-revisada-1":
        raise ValueError("Formato de separación revisada no reconocido")
    documentos = revisada.get("documentos")
    if not isinstance(documentos, list) or not documentos:
        raise ValueError("La separación revisada no contiene documentos")
    por_archivo = {clave_de(o["archivo"]): o for o in originales}
    obras_validas = {o["clave"] for o in lista_obras or []}
    sustituidos, nuevos = set(), []

    def datos_destino(datos):
        if not isinstance(datos, dict):
            raise ValueError("Destino de separación revisada inválido")
        texto = datos.get("destino")
        if not isinstance(texto, str) or texto.startswith(("/", "\\")):
            raise ValueError("Destino de separación revisada debe ser relativo")
        destino = ruta_segura(texto)
        categoria = datos.get("carpeta")
        if categoria is not None and (categoria not in CARPETAS or not destino.startswith(categoria + "/")):
            raise ValueError("El destino no corresponde a su carpeta")
        obra = datos.get("obra")
        if obra is not None and obra not in obras_validas:
            raise ValueError("Obra de separación revisada desconocida")
        return {"destino": destino, "carpeta": categoria, "contiene": datos.get("contiene") or "Documento revisado",
                "de": datos.get("de"), "obra": obra, "motivo": "Separación revisada contra el original"}

    for documento in documentos:
        if not isinstance(documento, dict):
            raise ValueError("Documento de separación revisada inválido")
        clave = clave_de(documento.get("archivo", ""))
        original = por_archivo.get(clave)
        if original is None or clave in sustituidos:
            raise ValueError("Original desconocido o repetido en la separación revisada")
        if documento.get("sha256") != shas.get(str(original["origen"])):
            raise ValueError("El original cambió desde la revisión: SHA-256 no coincide")
        conservar = documento.get("conservar_original", True)
        if not isinstance(conservar, bool):
            raise ValueError("conservar_original debe ser verdadero o falso")
        if conservar:
            entero = datos_destino(documento.get("entero"))
            entero.update(origen=original["origen"], archivo=original["archivo"])
            nuevos.append(entero)
        recortes = documento.get("recortes", [])
        if not isinstance(recortes, list):
            raise ValueError("Recortes de separación revisada inválidos")
        if not conservar and not recortes:
            raise ValueError("Un original excluido del ZIP necesita al menos un recorte revisado")
        for recorte in recortes:
            datos = datos_destino(recorte)
            desde, hasta = recorte.get("desde"), recorte.get("hasta")
            total = paginas_pdf.get(clave)
            if (not str(original["origen"]).lower().endswith(".pdf") or total is None
                    or type(desde) is not int or type(hasta) is not int
                    or not 1 <= desde <= hasta <= total):
                raise ValueError("Rango de páginas físicas inválido en la separación revisada")
            datos.update(fuente=original["origen"], archivo=original["archivo"], desde=desde, hasta=hasta)
            nuevos.append(datos)
        sustituidos.add(clave)
    origenes = {str(por_archivo[c]["origen"]) for c in sustituidos}
    if omitidos is not None:
        omitidos.update(origenes - {str(e["origen"]) for e in nuevos if e.get("origen")})
    def conservar(e):
        origen = str(e.get("origen") or e.get("fuente"))
        if origen not in origenes:
            return True
        if not e.get("fuente") or "desde" not in e or "hasta" not in e:
            return False
        return not any(str(r.get("fuente")) == origen
                       and e["desde"] <= r["hasta"] and r["desde"] <= e["hasta"]
                       for r in nuevos if r.get("fuente"))

    conservadas = [e for e in entradas if conservar(e)]
    resultado = conservadas + nuevos
    destinos = [e["destino"].casefold() for e in resultado]
    if len(destinos) != len(set(destinos)):
        raise ValueError("Destinos repetidos en la separación revisada")
    return resultado


def filtrar_experiencias_revisadas(entradas, lista_obras, avisos):
    if any(e.get("motivo") == "Separación revisada contra el original"
           and e.get("carpeta") == EXPERIENCIA_DIR and e.get("obra") for e in entradas):
        elegidas = {o["clave"] for o in lista_obras if o.get("seleccionada")}
        entradas = [e for e in entradas if not (
            e.get("carpeta") == EXPERIENCIA_DIR and e.get("fuente")
            and e.get("obra") and e["obra"] not in elegidas)]
        for e in entradas:
            if (e.get("carpeta") == EXPERIENCIA_DIR and e.get("origen")
                    and not e.get("fuente") and e.get("obra") and e["obra"] not in elegidas):
                avisos.append("Se conserva en Experiencia el original de una obra no seleccionada: "
                              + e["archivo"])
    return entradas


def avisar_originales_fuera(entradas, originales, omitidos, avisos):
    enteros = {str(e["origen"]) for e in entradas if e.get("origen") and not e.get("fuente")}
    presentes = enteros | {str(e["fuente"]) for e in entradas if e.get("fuente")}
    omitidos -= enteros
    for original in originales:
        origen = str(original["origen"])
        if origen in omitidos:
            avisos.append("Original conservado fuera del ZIP, en el expediente fuente; "
                          "solo van al ZIP las páginas revisadas: " + original["archivo"])
            if origen not in presentes:
                avisos.append("No entra al ZIP porque su recorte pertenece a una experiencia "
                              "no seleccionada: " + original["archivo"])


def indice(entradas: list[dict], requisitos: dict | None, cabecera: dict,
           lista_obras: list[dict] | None = None, avisos: list[str] | None = None,
           no_salieron: list[dict] | None = None, estructura: dict | None = None) -> str:

    lista_obras = lista_obras or []
    no_salieron = no_salieron or []
    lineas = [
        "ÍNDICE DEL EXPEDIENTE",
        f"Cliente: {cabecera.get('cliente') or '—'}",
        f"Expediente: {cabecera.get('expediente') or '—'}",
        f"Generación de los formatos: {cabecera.get('generacion') or '—'}",
        f"Fecha: {cabecera.get('fecha') or '—'}",
        "",
        "Los formatos son borradores: revísalos antes de enviarlos a la aseguradora.",
    ]
    lineas += [f"AVISO: {a}" for a in avisos or []]
    lineas.append("")
    grupos = []
    if estructura:
        for actor in estructura["actores"]:
            nombre = actor["carpeta"]
            if actor["tipo"] == "consorcio":
                grupos.append((None, nombre, [e for e in entradas if e["actor"] == nombre
                                             and e["carpeta"] not in (FORMATOS, EXPERIENCIA_DIR, PROYECTO)], []))
                grupos.append((FORMATOS, ruta_segura(nombre, FORMATOS),
                               [e for e in entradas if e["actor"] == nombre and e["carpeta"] == FORMATOS], []))
            else:
                for c in (FINANZAS, FORMATOS, LEGAL):
                    grupos.append((c, ruta_segura(nombre, c),
                                   [e for e in entradas if e["actor"] == nombre and e["carpeta"] == c],
                                   [o for o in lista_obras if o.get("actor") == nombre]))
                otros = [e for e in entradas if e["actor"] == nombre and e["carpeta"] is None]
                if otros:
                    grupos.append((None, nombre, otros, []))
            experiencia = [e for e in entradas if e["actor"] == nombre and e["carpeta"] == EXPERIENCIA_DIR]
            obras_actor = [o for o in lista_obras if o.get("actor") == nombre]
            if experiencia or obras_actor:
                grupos.append((EXPERIENCIA_DIR, ruta_segura(nombre, EXPERIENCIA_DIR),
                               experiencia, obras_actor))
        grupos.append((PROYECTO, "Proyecto", [e for e in entradas if e["carpeta"] == PROYECTO], []))
    else:
        grupos = [(c, c, [e for e in entradas if e["carpeta"] == c], lista_obras) for c in CARPETAS]
    for c, base, suyas, sus_obras in grupos:
        lineas.append(f"{base}/ — {len(suyas)} archivo(s)")
        if c == FORMATOS:
            for aseg in sorted({e.get("aseguradora") for e in suyas if e.get("aseguradora")}):
                lineas.append(f"  {aseg}:")
                for e in suyas:
                    if e.get("aseguradora") == aseg:
                        rel = PurePosixPath(e["destino"]).relative_to(base)
                        if rel.parts and len(rel.parts) > 1 and rel.parts[0] == carpeta(aseg):
                            rel = PurePosixPath(*rel.parts[1:])
                        lineas.append(f"    - {rel}" + (" (editado a mano después de generar)" if e.get("editado") else ""))
        elif c == EXPERIENCIA_DIR and sus_obras:
            lineas.append("  Un PDF por experiencia con sus sustentos citados; originales completos conservados."
                          if estructura else "  Una carpeta por obra, con los documentos que cita la obra.")
            lineas.append("  La agrupación no acredita una obra: su estado y pendientes se indican abajo.")
            for obra in sus_obras:
                docs = [e for e in suyas if e.get("obra") == obra["clave"]]
                if obra.get("documento"):
                    cabeza = f"  {PurePosixPath(obra['documento']).relative_to(base)}"
                    docs = [e for e in docs if e["destino"] != obra["documento"]]
                    detalle_doc = next((e["contiene"] for e in suyas if e["destino"] == obra["documento"]), "")
                elif docs or not estructura:
                    cabeza = f"  {PurePosixPath(obra['carpeta']).relative_to(base)}/"
                    detalle_doc = ""
                else:

                    cabeza = f"  {obra['titulo']}"
                    detalle_doc = ""
                detalles = [x for x in (obra.get("entidad"), obra.get("estado")) if x]
                if detalles:
                    cabeza += " — " + " · ".join(str(x) for x in detalles)
                lineas.append(cabeza)
                if detalle_doc:
                    lineas.append(f"    {detalle_doc}")
                for e in docs:
                    lineas.append(f"    - {PurePosixPath(e['destino']).name}: {e['contiene']}")
                if not docs and not detalle_doc:
                    lineas.append("    (sin documentos asociados)")
                for nota in obra["notas"]:
                    lineas.append(f"    ! {nota}")
            sueltos = [e for e in suyas if not e.get("obra")]
            if sueltos:
                lineas.append("  Sin obra asociada:")
                for e in sueltos:
                    lineas.append(f"  - {PurePosixPath(e['destino']).relative_to(base)}: {e['contiene']}")
        else:
            for e in suyas:
                descripcion = e.get("motivo") if c is None and e.get("motivo") else e["contiene"]
                ruta_origen = e.get("ruta_origen") or e.get("archivo")
                original = f" (origen «{ruta_origen}»)" if ruta_origen and ruta_origen != PurePosixPath(e["destino"]).name else ""
                lineas.append(f"  - {PurePosixPath(e['destino']).relative_to(base)}: {descripcion}{original}"
                              + (" (editado a mano después de generar)" if e.get("editado") else ""))
            for obra in sus_obras if c is None else []:
                lineas.append(f"  Obra: {obra['titulo']} — {obra.get('estado') or 'sin estado de compilación'}")
                lineas.extend(f"    ! {nota}" for nota in obra["notas"])
        if not suyas:
            lineas.append("  (vacía)")
        lineas.append("")
    if no_salieron:
        lineas.append("No salieron (no están en el ZIP):")
        for f in no_salieron:
            lineas.append(f"  ! {f.get('aseguradora')}: {f.get('nombre')} — {f.get('estado') or 'sin archivo'}")
        lineas.append("")
    raiz = [e for e in entradas if e["carpeta"] is None and not estructura]
    lineas.append(f"En la raíz — {len(raiz)} archivo(s)")
    for e in raiz:
        lineas.append(f"  - {e['destino']}: {e['motivo']}")
    lineas.append("")
    lineas.append("Lo que falta o hay que revisar (checklist de documentos)")
    if not requisitos:
        lineas.append("  El checklist no estaba disponible: ábrelo en la pestaña «Documentos» de la ficha.")
    else:
        hubo = False
        for p in requisitos.get("participantes", []):
            for l in p.get("requisitos", []):
                if l.get("estado") in ("falta", "vencido", "verificar"):
                    hubo = True
                    quien = f"{p.get('nombre')}: " if len(requisitos.get("participantes", [])) > 1 else ""
                    lineas.append(f"  [{l['estado'].upper()}] {quien}{l.get('etiqueta')} — {l.get('detalle', '')}")
        for l in (requisitos.get("comun") or {}).get("requisitos", []):
            if l.get("estado") in ("falta", "vencido", "verificar"):
                hubo = True
                lineas.append(f"  [{l['estado'].upper()}] Consorcio: {l.get('etiqueta')} — {l.get('detalle', '')}")
        if not hubo:
            lineas.append("  Nada: el cliente trajo todo lo que se pide.")
    return "\n".join(lineas) + "\n"
