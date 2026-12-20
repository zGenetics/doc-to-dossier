import copy
import re
from decimal import Decimal, InvalidOperation

import _campos
from _derivados import normalizar_tipado

EDITABLES = frozenset({"representantes_legales", "accionistas"})


def validar(ruta, filas, catalogo=None):
    ns, campo = _campos.partir(ruta)
    if campo is not None or ns not in EDITABLES:
        raise ValueError("Solo se admite edición estructurada de representantes_legales y accionistas.")
    spec = (catalogo or _campos.cargar())[ns]
    if not isinstance(filas, list) or not filas:
        raise ValueError("Aporta al menos una persona o deja la lista pendiente explícitamente.")
    salida = copy.deepcopy(filas)
    documentos, ids = set(), set()
    for numero, fila in enumerate(salida, 1):
        if not isinstance(fila, dict):
            raise ValueError(f"Registro {numero}: debe ser un objeto.")
        desconocidas = set(fila) - set(spec["campos"]) - {"_id"}
        if desconocidas:
            raise ValueError(f"Registro {numero}: columnas desconocidas: {', '.join(sorted(desconocidas))}.")
        if "_id" in fila:
            ident = fila["_id"]

            if isinstance(ident, dict):
                ident = ident.get("value")
            if not isinstance(ident, str) or not ident.strip() or ident in ids:
                raise ValueError(f"Registro {numero}: identificador vacío o duplicado.")
            ids.add(ident)
        for columna, hoja in fila.items():
            if columna == "_id":
                continue
            if not isinstance(hoja, dict) or not isinstance(hoja.get("value"), str):
                raise ValueError(f"Registro {numero}, {columna}: necesita una hoja con value de texto.")
            valor = hoja["value"].strip()
            if valor and not str(hoja.get("source") or "").strip():
                raise ValueError(f"Registro {numero}, {columna}: indica la fuente del dato.")
            tipo = spec.get("tipos", {}).get(columna)
            if valor and tipo:
                normalizar_tipado(tipo, valor)
            if valor and columna == "pep" and valor.lower() not in ("si", "sí", "no"):
                raise ValueError(f"Registro {numero}: PEP debe ser sí o no; sin respuesta queda vacío.")
        def valor(c):
            return fila.get(c, {}).get("value", "").strip()
        if not valor("nombre"):
            raise ValueError(f"Registro {numero}: indica el nombre de la persona.")
        doc, tipo = valor("documento"), valor("tipo_documento").upper()
        if doc:
            patron = r"\d{8}" if tipo == "DNI" else r"(?:10|15|16|17|20)\d{9}" if tipo == "RUC" else None
            if patron and not re.fullmatch(patron, doc):
                raise ValueError(f"Registro {numero}: documento {tipo} inválido.")
            clave = (tipo, doc)
            if clave in documentos:
                raise ValueError(f"Registro {numero}: documento duplicado en la lista.")
            documentos.add(clave)
        pct = valor("pct_participacion")
        if pct:
            try:
                numero_pct = Decimal(pct.replace("%", "").replace(",", ".").strip())
                valido = numero_pct.is_finite() and 0 <= numero_pct <= 100
            except InvalidOperation:
                valido = False
            if not valido:
                raise ValueError(f"Registro {numero}: participación debe estar entre 0 y 100.")
    return salida
