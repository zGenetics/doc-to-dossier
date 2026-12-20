import re
from decimal import Decimal, InvalidOperation

from _extract_common import V, correo_hoja, normalize, sin_tildes
from _parse_ficha_ruc import PIE_REPORTE_RE, es_ficha_ruc

_GRUPO = re.compile(r"\S(?:[^ ]| (?! ))*")
_FECHA = re.compile(r"\d{2}/\d{2}/\d{4}")
_DOCUMENTO = re.compile(r"\d{8}|\d{11}")
_CODIGO_AREA_SOLO = re.compile(r"\d{1,3}\s*-?")


def telefono_parcial_de_ficha(hoja: dict) -> bool:
    origen = re.sub(r"[^a-z]", "", str(hoja.get("source") or "").lower())
    return hoja.get("method") == "text" and "ficharuc" in origen and bool(
        _CODIGO_AREA_SOLO.fullmatch(str(hoja.get("value") or "").strip()))


def _grupos(linea):
    return [(m.group().strip(), (m.start() + m.end()) / 2)
            for m in _GRUPO.finditer(linea.expandtabs())]


def _centros(linea, etiquetas):
    salida = {}
    for texto, centro in _grupos(linea):
        plano = sin_tildes(texto).upper()
        for campo, etiqueta in etiquetas.items():
            if etiqueta in plano:
                salida[campo] = centro
    return salida


def _celdas(linea, centros):
    salida = {}
    for texto, centro in _grupos(linea):
        campo = min(centros, key=lambda k: abs(centros[k] - centro))
        salida.setdefault(campo, []).append(texto)
    return {campo: normalize(' '.join(partes)) for campo, partes in salida.items()}


def _hoja(partes, source, method):
    valor = normalize(' '.join(texto for texto, _ in partes))
    if not valor or not valor.strip(' -'):
        return None
    hoja = V(valor, source, method)
    if hoja:
        hoja.update(page=partes[0][1], evidence='\n'.join(t for t, _ in partes))
    return hoja


def _fila(lineas, cabecera, source, method):
    pagina, encabezado = lineas[cabecera]
    vinculo = 'VINCULO' in sin_tildes(encabezado).upper()
    centros = _centros(encabezado, {
        'nombre': 'APELLIDOS Y NOMBRES', 'cargo': 'CARGO', 'vinculo': 'VINCULO',
        'fecha_desde': 'FECHA DESDE', 'origen': 'ORIGEN', 'pct_participacion': 'PORCENTAJE',
        'documento': 'TIPO Y'})
    for _, anterior in lineas[max(0, cabecera - 2):cabecera]:
        centros.update(_centros(anterior, {'documento': 'TIPO Y', 'fecha_nacimiento': 'FECHA DE',
                                          '_orden': 'NRO. ORDEN'}))
    if not {'nombre', 'documento', 'fecha_nacimiento'} <= centros.keys():
        return None, 'tabla sin columnas de identidad reconocibles'
    principal = centros.copy()
    campos = {}
    documentos = []
    tipos = []
    modo = 'principal'
    for pg, linea in lineas[cabecera + 1:]:
        plano = sin_tildes(linea).upper()
        if 'DIRECCION' in plano and 'UBIGEO' in plano:
            centros = _centros(linea, {'domicilio': 'DIRECCION', 'ubigeo': 'UBIGEO',
                                      'telefono': 'TELEFONO', 'correo': 'CORREO'})
            centros['documento'] = principal['documento']
            documento = _celdas(linea, centros).get('documento', '')
            if documento:
                tipos.append(documento)
            modo = 'contacto'
            continue
        if 'PAIS DE RESIDENCIA' in plano:
            centros = _centros(linea, {'pais_residencia': 'PAIS DE RESIDENCIA',
                                      'pais_constitucion': 'PAIS DE CONSTITUCION'})
            centros['documento'] = principal['documento']
            modo = 'pais'
            continue
        if 'APELLIDOS Y NOMBRES' in plano or re.match(r'\s*(Importante:|Dependencia SUNAT:)', linea, re.I):
            break
        if ('NACIMIENTO' in plano and 'REPRESENTACION' in plano) or plano.strip() == 'NACIMIENTO':
            continue
        for campo, texto in _celdas(linea, centros).items():
            if campo == '_orden':
                continue
            if campo == 'documento':
                if _DOCUMENTO.fullmatch(texto):
                    documentos.append((texto, pg))
                elif re.search(r'NACIONAL|IDENTIDAD|EXTRANJER|PASAPORTE|\bRUC\b', sin_tildes(texto), re.I):
                    tipos.append(texto)
                continue
            if campo.startswith('fecha_') and not _FECHA.fullmatch(texto):
                continue
            if modo == 'principal' and texto in {'Documento', 'Representación', 'Nacimiento'}:
                continue
            if texto.strip(' -'):
                campos.setdefault(campo, []).append((texto, pg))
    numeros = set(d for d, _ in documentos)
    if len(numeros) != 1 or not campos.get('nombre'):
        return None, 'fila sin un documento unico y un nombre completo'
    fila = {campo: hoja for campo, partes in campos.items()
            if (hoja := _hoja(partes, source, method))}
    fila['documento'] = _hoja([documentos[0]], source, method)
    tipo = sin_tildes(' '.join(tipos)).upper()
    codigo = ('DNI' if 'IDENTIDAD' in tipo and 'EXTRANJER' not in tipo else
              'CEX' if 'EXTRANJER' in tipo else 'RUC' if 'RUC' in tipo else
              'PASAPORTE' if 'PASAPORTE' in tipo else None)
    if codigo:
        fila['tipo_documento'] = _hoja([(codigo, documentos[0][1])], source, method)
    if 'telefono' in fila:
        hoja = fila['telefono']
        literal = hoja['value']
        movil = re.fullmatch(r'(?:\d{1,3}(?:\s*-\s*|\s+))?(9\d{8})', literal)
        if movil:
            hoja['value'] = movil.group(1)
            fila['celular'] = dict(hoja)
        elif _CODIGO_AREA_SOLO.fullmatch(literal):

            del fila['telefono']
    pct = fila.get('pct_participacion')
    if pct:

        try:
            numero = Decimal(pct['value'].replace(',', '.').rstrip('%').strip())
        except InvalidOperation:
            numero = None
        if numero is not None:
            texto = f'{numero.quantize(Decimal("0.01")):f}'.rstrip('0').rstrip('.')
            pct['value'] = texto
    if 'correo' in fila:
        original = fila.pop('correo')
        correo = correo_hoja(original['value'], source, method)
        if correo:
            fila['correo'] = {**original, **correo}
    return fila, None


def parse_personas_ficha_ruc(pages, source, method='text'):
    salida = {'representantes': [], 'accionistas': [], 'warnings': []}
    if not es_ficha_ruc(pages):
        return salida
    lineas = [(pg, linea) for pg, texto in enumerate(pages, 1) for linea in texto.splitlines()
              if linea.strip() and not PIE_REPORTE_RE.match(linea)]
    seccion = None
    encontrados = []
    for i, (pg, linea) in enumerate(lineas):
        plano = sin_tildes(normalize(linea)).upper()
        if plano == 'REPRESENTANTES LEGALES':
            seccion = 'representantes'
        elif plano == 'OTRAS PERSONAS VINCULADAS':
            seccion = 'accionistas'
        elif seccion and 'APELLIDOS Y NOMBRES' in plano and ('CARGO' in plano or 'VINCULO' in plano):
            encontrados.append((i, seccion, pg))
    for j, (inicio, seccion, pg) in enumerate(encontrados):
        fin = encontrados[j + 1][0] if j + 1 < len(encontrados) else len(lineas)
        if j + 1 < len(encontrados):
            for k in range(max(inicio + 1, fin - 2), fin):
                anterior = sin_tildes(lineas[k][1]).upper()
                if ('TIPO Y' in anterior or ('FECHA DE' in anterior and 'ORDEN' in anterior)
                        or normalize(anterior) == 'FECHA DE'):
                    fin = k
                    break

        for k in range(inicio + 1, fin):
            if sin_tildes(normalize(lineas[k][1])).upper() in {'REPRESENTANTES LEGALES', 'OTRAS PERSONAS VINCULADAS'}:
                fin = k
                break
        fila, aviso = _fila(lineas[:fin], inicio, source, method)
        if aviso:
            salida['warnings'].append(f'{source}, pagina {pg}: {aviso}; revisar la tabla de personas.')
        elif seccion != 'accionistas' or re.fullmatch(r'SOCIO|ACCIONISTA', (fila.get('vinculo') or {}).get('value', ''), re.I):
            salida[seccion].append(fila)
    if not encontrados and any('REPRESENTANTES LEGALES' in sin_tildes(l).upper() for _, l in lineas):
        salida['warnings'].append(f'{source}: tabla de representantes sin columnas reconocibles; revisar la Ficha RUC.')
    return salida
