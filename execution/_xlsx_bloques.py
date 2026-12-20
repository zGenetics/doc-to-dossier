import json
import math
import textwrap
import re
from copy import copy

from openpyxl.utils import get_column_letter, column_index_from_string
from openpyxl.utils.cell import range_boundaries
from openpyxl.workbook.defined_name import DefinedName

from _derivados import formato_salida
from _fill_common import LIST_MARKER_RE, celdas_existentes, es_opcional, marca_faltante

PREFIJO_NOMBRE = "bloque_"
FILTROS = ("ruc", "dni")

RE_FORMA_SOCIETARIA = re.compile(
    r"(?<![A-Z])(S\.?\s?A\.?\s?C?\.?|S\.?\s?A\.?\s?A\.?|S\.?\s?R\.?\s?L(?:TDA)?\.?|"
    r"S\.?\s?C\.?\s?R\.?\s?L\.?|E\.?\s?I\.?\s?R\.?\s?L\.?|LTDA\.?|CONSORCIO|"
    r"ASOCIACI[OÓ]N|COOPERATIVA|SOCIEDAD|EMPRESA|FUNDACI[OÓ]N|INVERSIONES|CORPORACI[OÓ]N)"
    r"(?![A-Z])", re.IGNORECASE)


RE_RELLENO_ADMITIDO = re.compile(r"^\s*(\d+\s*[.)]?|-)\s*$")


def tipo_de_documento(valor) -> str | None:
    digitos = re.sub(r"[\s.-]", "", str(valor or ""))
    if not digitos.isdigit():
        return None
    if len(digitos) == 11 and digitos[:2] in ("10", "15", "16", "17", "20"):
        return "ruc"
    if len(digitos) == 8:
        return "dni"
    return None


def tipo_de_persona(registro: dict) -> str | None:
    doc = _valor_de(registro, "documento")
    tipo = tipo_de_documento(doc)
    if tipo == "ruc":
        return "juridica" if re.sub(r"\D", "", str(doc)).startswith("20") else "natural"
    if tipo == "dni":
        return "natural"
    nombre = _valor_de(registro, "nombre") or _valor_de(registro, "razon_social") or ""
    if RE_FORMA_SOCIETARIA.search(str(nombre)):
        return "juridica"
    return None


def _espec(columna) -> tuple[str, str | None]:
    if isinstance(columna, dict):
        campo, solo = columna.get("campo"), columna.get("solo")
        if not campo:
            raise ValueError(f"bloque_xlsx: columna sin `campo`: {columna!r}")
        if solo is not None and solo not in FILTROS:
            raise ValueError(f"bloque_xlsx: filtro `solo` desconocido {solo!r}; vale"
                             f" {' o '.join(FILTROS)}")
        return campo, solo
    return str(columna), None


def _slug(texto: str) -> str:
    texto = re.sub(r"[^0-9A-Za-z]+", "_", texto).strip("_").lower()
    return texto or "hoja"


def nombre_de_bloque(lista: str, hoja: str) -> str:
    return f"{PREFIJO_NOMBRE}{lista}__{_slug(hoja)}"


def rango_de(marca: dict) -> str:
    cols = sorted(column_index_from_string(c) for c in marca["columnas"])
    fila = int(marca["fila_inicial"])
    fin = fila + (int(marca["capacidad"]) - 1) * _paso(marca)
    hoja = marca["hoja"].replace("'", "''")
    return (f"'{hoja}'!${get_column_letter(cols[0])}${fila}"
            f":${get_column_letter(cols[-1])}${fin}")


def es_merged_no_ancla(cell) -> bool:
    return type(cell).__name__ == "MergedCell"


def _paso(marca):
    paso = marca.get('paso', 1)
    if not isinstance(paso, int) or isinstance(paso, bool) or paso < 1:
        raise ValueError('bloque_xlsx: paso debe ser un entero positivo')
    return paso


def definir_bloque(wb, marca: dict) -> int:
    hoja = marca["hoja"]
    if hoja not in wb.sheetnames:
        raise KeyError(f"bloque_xlsx: la plantilla no tiene la hoja {hoja!r}")
    if int(marca.get("capacidad", 0)) < 1:
        raise ValueError(f"bloque_xlsx de {marca['lista']!r}: capacidad debe ser >= 1")
    if not marca.get("columnas"):
        raise ValueError(f"bloque_xlsx de {marca['lista']!r}: sin columnas")
    ws = wb[hoja]
    fila = int(marca["fila_inicial"])
    for col, columna in marca["columnas"].items():
        campo, solo = _espec(columna)
        cell = ws[f"{col}{fila}"]
        if es_merged_no_ancla(cell):
            raise ValueError(f"bloque_xlsx: {hoja}!{col}{fila} no es la celda ancla de su"
                             " rango combinado")
        marcador = "{{%s[].%s%s}}" % (marca["lista"], campo, f":{solo}" if solo else "")

        viejo = "" if cell.value is None else LIST_MARKER_RE.sub("", str(cell.value)).rstrip()
        cell.value = f"{viejo} {marcador}" if viejo else marcador

    for col, ajuste in (marca.get("ajuste") or {}).items():
        if ajuste not in ("reducir", "envolver"):
            raise ValueError(f"bloque_xlsx de {marca['lista']!r}: ajuste desconocido {ajuste!r}"
                             f" en la columna {col} (conocidos: 'reducir', 'envolver')")
        if col not in marca["columnas"]:
            raise ValueError(f"bloque_xlsx de {marca['lista']!r}: ajuste en {col}, que no es"
                             " una columna del bloque")
        for i in range(int(marca["capacidad"])):
            celda = ws[f"{col}{fila + i * _paso(marca)}"]
            alineacion = copy(celda.alignment)
            alineacion.shrink_to_fit, alineacion.wrap_text = ajuste == "reducir", ajuste == "envolver"
            celda.alignment = alineacion
    nombre = nombre_de_bloque(marca["lista"], hoja)
    envolver = [col for col, ajuste in (marca.get("ajuste") or {}).items() if ajuste == "envolver"]
    paso = _paso(marca)
    ajustes = {"envolver": envolver, "paso": paso}
    if adicionales := marca.get("listas_adicionales"):
        ajustes["listas_adicionales"] = adicionales
    comentario = "dossier-ajuste:" + json.dumps(ajustes) if envolver or paso != 1 or adicionales else None
    wb.defined_names[nombre] = DefinedName(nombre, attr_text=rango_de(marca), comment=comentario)
    return len(marca["columnas"])


def bloques_del_libro(wb) -> list[dict]:
    salida = []
    for nombre, dn in wb.defined_names.items():
        if not nombre.startswith(PREFIJO_NOMBRE):
            continue
        destinos = list(dn.destinations)
        if len(destinos) != 1:
            raise ValueError(f"El nombre {nombre} no apunta a un unico rango")
        hoja, rango = destinos[0]
        if hoja not in wb.sheetnames:
            raise ValueError(f"El nombre {nombre} apunta a la hoja {hoja!r}, que no existe")
        ws = wb[hoja]
        c1, r1, c2, r2 = range_boundaries(rango.replace("$", ""))
        columnas: dict[str, str] = {}
        lista = None
        for c in range(c1, c2 + 1):
            valor = ws.cell(row=r1, column=c).value
            m = LIST_MARKER_RE.search(str(valor)) if isinstance(valor, str) else None
            if not m:
                continue
            if lista and m.group(1) != lista:
                raise ValueError(f"{nombre}: la fila {r1} mezcla {lista} y {m.group(1)}")
            lista = m.group(1)
            columnas[get_column_letter(c)] = ({"campo": m.group(2), "solo": m.group(3)}
                                              if m.group(3) else m.group(2))
        if not columnas:
            raise ValueError(f"El nombre {nombre} no tiene marcadores {{{{lista[].campo}}}}"
                             f" en su primera fila ({hoja}!{r1})")
        bloque = {"nombre": nombre, "hoja": hoja, "lista": lista, "fila_inicial": r1,
                  "capacidad": r2 - r1 + 1, "columnas": columnas}
        if dn.comment and dn.comment.startswith("dossier-ajuste:"):
            ajustes = json.loads(dn.comment[len("dossier-ajuste:"):])
            envolver = ajustes.get("envolver", [])
            if not isinstance(envolver, list) or any(c not in columnas for c in envolver):
                raise ValueError("El ajuste de texto del bloque no corresponde a sus columnas")
            bloque["envolver"] = envolver
            adicionales = ajustes.get("listas_adicionales", [])
            if (not isinstance(adicionales, list)
                    or any(not isinstance(n, str) or not n or n == lista for n in adicionales)
                    or len(set(adicionales)) != len(adicionales)):
                raise ValueError("Listas adicionales inválidas para el bloque")
            bloque["listas_adicionales"] = adicionales
            paso = _paso(ajustes)
            if (r2 - r1) % paso:
                raise ValueError('El rango del bloque no coincide con su paso')
            bloque['paso'] = paso
            bloque['capacidad'] = (r2 - r1) // paso + 1
        salida.append(bloque)
    return sorted(salida, key=lambda b: (b["hoja"], b["fila_inicial"]))


def _sin_marcador(texto) -> str:
    return LIST_MARKER_RE.sub("", str(texto))


def _prefijo(cell, es_primera: bool) -> str:
    valor = cell.value
    if valor is None:
        return ""
    if es_primera:
        return _sin_marcador(valor)
    texto = str(valor).rstrip()
    return f"{texto} " if texto else ""


def _valor_de(registro: dict, campo: str, lista: str | None = None):
    hoja = registro.get(campo) if isinstance(registro, dict) else None
    if isinstance(hoja, dict):
        return formato_salida(f"{lista}[].{campo}" if lista else campo, hoja)
    return hoja


def _celdas_de_registro(registro: dict, columnas: dict, lista: str, n: int, log=None
                        ) -> tuple[dict[str, str | None], int]:

    salida: dict[str, str | None] = {}
    faltas = 0
    filtradas: dict[str, dict[str, str]] = {}
    for col, columna in columnas.items():
        campo, solo = _espec(columna)
        if solo:
            filtradas.setdefault(campo, {})[solo] = col
            continue
        hoja = registro.get(campo) if isinstance(registro, dict) else None
        if isinstance(hoja, dict) and hoja.get("no_aplica"):

            salida[col] = None
            continue
        valor = _valor_de(registro, campo, lista)
        if valor not in (None, ""):
            salida[col] = str(valor)
        else:
            salida[col] = marca_faltante()
            faltas += 1
            if log:
                log.warning("{{%s[].%s}} sin dato en el registro %d", lista, campo, n)

    a_columna = {"juridica": "ruc", "natural": "dni"}
    for campo, cols in filtradas.items():
        valor = _valor_de(registro, campo, lista)
        tiene = valor not in (None, "")
        destino = tipo_de_documento(valor) if tiene else None
        if destino not in cols:
            destino = a_columna.get(tipo_de_persona(registro))
        texto = str(valor) if tiene else marca_faltante()
        if not tiene:
            faltas += 1
        if destino in cols:
            for solo, col in cols.items():
                salida[col] = texto if solo == destino else None
        else:

            for col in cols.values():
                salida[col] = texto
            if log:
                log.warning("{{%s[].%s}} del registro %d: no se distingue si es persona"
                            " juridica o natural; va en las columnas %s", lista, campo, n,
                            "/".join(sorted(cols.values())))
        if not tiene and log and destino in cols:
            log.warning("{{%s[].%s}} sin dato en el registro %d (persona %s: [FALTA] en la"
                        " columna %s)", lista, campo, n, tipo_de_persona(registro),
                        cols[destino])
    return salida, faltas


def llenar_bloque(ws, bloque: dict, data: dict, stats: dict, log=None) -> dict:
    lista = bloque["lista"]
    no_aplica = False
    registros = []
    for fuente in (lista, *bloque.get("listas_adicionales", [])):
        filas = data.get(fuente) or []
        if isinstance(filas, dict) and filas.get("no_aplica"):
            no_aplica = no_aplica or fuente == lista
            continue
        if not isinstance(filas, list):
            raise ValueError(f"{fuente} en el JSON no es una lista")
        registros.extend((fuente, registro) for registro in filas)
    if no_aplica and not registros:

        for col in bloque["columnas"]:
            cell = ws[f"{col}{bloque['fila_inicial']}"]
            cell.value = _prefijo(cell, True).rstrip() or None
        return {"hoja": bloque["hoja"], "fila_inicial": bloque["fila_inicial"], "registros": 0,
                "capacidad": bloque["capacidad"], "escritos": 0, "omitidos": 0, "no_aplica": True}
    cap = bloque["capacidad"]
    fila0 = bloque["fila_inicial"]
    escritos = min(len(registros), cap)

    if not registros and log:
        log.warning("Bloque {{%s[].*}} (%s!%d): la lista no tiene registros, se marca como"
                    " falta", lista, bloque["hoja"], fila0)
    for i in range(cap):
        es_primera = i == 0
        registro = registros[i] if i < len(registros) else None
        textos: dict[str, str | None] = {}
        if registro is not None:
            fuente, fila = registro
            textos, faltas = _celdas_de_registro(fila, bloque["columnas"], fuente, i + 1, log)
            stats["missing"] += faltas
        for col in bloque["columnas"]:
            cell = ws[f"{col}{fila0 + i * _paso(bloque)}"]
            if es_merged_no_ancla(cell):
                raise ValueError(f"{bloque['nombre']}: {bloque['hoja']}!{col}{fila0 + i} no es"
                                 " la celda ancla de su rango combinado")
            prefijo = _prefijo(cell, es_primera)
            if registro is not None:
                texto = textos.get(col)
                if texto is None:
                    cell.value = prefijo.rstrip() or None
                else:

                    cell.value = f"{prefijo}{texto}" if texto else (prefijo.rstrip() or None)
                    if texto != marca_faltante():
                        stats["filled"] += 1
            elif es_primera:

                if es_opcional(lista, _espec(bloque["columnas"][col])[0]):
                    cell.value = prefijo.rstrip() or None
                    continue
                cell.value = f"{prefijo}{marca_faltante()}".rstrip() or None
                stats["missing"] += 1
    for i in range(escritos):
        for col in bloque.get("envolver", []):
            cell = ws[f"{col}{fila0 + i * _paso(bloque)}"]
            if cell.value in (None, ""):
                continue
            size = float(cell.font.sz or 11)
            width = float(ws.column_dimensions[col].width or 13)
            capacity = max(4, int(width * 11 / size - 2))
            lines = sum(max(1, len(textwrap.wrap(line, width=capacity)))
                        for line in str(cell.value).splitlines())
            height = lines * (size + 3) + 3
            if height > 409:
                raise ValueError(f"{bloque['hoja']}!{cell.coordinate}: el texto excede la altura imprimible de una fila")
            row = ws.row_dimensions[fila0 + i * _paso(bloque)]
            row.height = max(row.height or ws.sheet_format.defaultRowHeight or 15, height)
    resumen = {"hoja": bloque["hoja"], "fila_inicial": fila0, "registros": len(registros),
               "capacidad": cap, "escritos": escritos,
               "omitidos": max(0, len(registros) - cap)}
    if resumen["omitidos"] and log:
        log.warning("Bloque {{%s[].*}} (%s!%d): %d registro(s) y capacidad %d; se escriben"
                    " los %d primeros en el orden del expediente y quedan %d FUERA del"
                    " documento", lista, bloque["hoja"], fila0, len(registros), cap, cap,
                    resumen["omitidos"])
    return resumen


def marcadores_de_lista_sueltos(wb, bloques: list[dict]) -> list[str]:
    cubiertas = {(b["hoja"], b["fila_inicial"], col) for b in bloques for col in b["columnas"]}
    sueltos = []
    for ws in wb.worksheets:
        for cell in celdas_existentes(ws):
            v = cell.value
            if isinstance(v, str) and LIST_MARKER_RE.search(v):
                if (ws.title, cell.row, get_column_letter(cell.column)) not in cubiertas:
                    sueltos.append(f"{ws.title}!{cell.coordinate}")
    return sueltos
