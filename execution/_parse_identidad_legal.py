import re

from _extract_common import V, sin_tildes
from _anexo1 import detectar_inicio, empresa as empresa_postora, es_plantilla_en_blanco, ruc_ok
from _promesa import es_titulo


def _hojas(campos, archivo, pagina, metodo):
    return {clave: {**hoja, 'page': pagina} for clave, valor in campos.items()
            if (hoja := V(valor, archivo, metodo)) is not None}


def parse_constancia_0710(pages, source, method):
    for pagina, original in enumerate(pages, 1):
        texto = original.upper()
        cabecera = re.search(r'(?m)^\s*CONSTANCIA FORMULARIO\s*[-–:]?\s*0?710\b', texto[:2000])
        if not cabecera:
            continue
        bloque = texto[cabecera.end():cabecera.end() + 1600]
        datos = re.search(r'(?m)^\s*(?:N[ÚU]MERO DE )?RUC\s*:\s*((?:10|15|16|17|20)\d{9})\s*$'
                          r'\s*^\s*(?:NOMBRE O )?RAZ[ÓO]N SOCIAL[ \t]*:[ \t]*([A-Z0-9ÁÉÍÓÚÑ][^\n]*)', bloque)
        if datos and ruc_ok(datos.group(1)):
            return _hojas(dict(zip(('ruc', 'razon_social'), datos.groups())), source, pagina, method)
    return {}


def parse_vigencia(pages, source, method):
    for pagina, original in enumerate(pages, 1):
        texto = original.upper()
        if not re.search(r'(?m)^\s*CERTIFICADO DE VIGENCIA\s*$', texto[:2000]):
            continue
        bloque = texto[:4500]
        rep = re.search(r'CONSTA REGISTRADO Y VIGENTE EL (?:NOMBRAMIENTO|PODER) A FAVOR DE\s+'
                        r"([A-ZÁÉÍÓÚÑÜ][A-ZÁÉÍÓÚÑÜ ,.’'\-\n]{5,140}?),?\s+IDENTIFICAD[OA]\s+CON\s+"
                        r'D\.?\s*N\.?\s*I\.?(?:\s*N[^\d\n]{0,5})?\s*[:.]?\s*(\d{8})(?!\d)', bloque)
        empresa = re.search(r'(?m)^\s*DENOMINACI[ÓO]N O RAZ[ÓO]N SOCIAL[ \t]*:[ \t]*([A-Z0-9ÁÉÍÓÚÑ][^\n]*)', bloque)
        if not rep or not empresa:
            continue
        cargo = re.search(r'(?m)^\s*CARGO[ \t]*:[ \t]*([A-Z][^\n]*)', bloque[empresa.end():])
        nombre = ' '.join(rep.group(1).strip(' ,').split())
        campos = {'razon_social': empresa.group(1), 'nombre': nombre,
                  'dni': rep.group(2), 'tipo_documento': 'DNI'}
        partes = [p.strip() for p in nombre.split(',')]
        if len(partes) == 2 and all(partes):
            campos.update(apellidos=partes[0], nombres=partes[1], nombre=f'{partes[1]} {partes[0]}')
        if cargo:
            campos['cargo'] = cargo.group(1)
        return _hojas(campos, source, pagina, method)
    return {}


def _identidad(hoja):
    nombre = re.sub(r'[^A-Z0-9]', '', sin_tildes(hoja.get('value', '')).upper())
    for larga, corta in (('SOCIEDADANONIMACERRADA', 'SAC'), ('SOCIEDADANONIMA', 'SA'),
                         ('EMPRESAINDIVIDUALDERESPONSABILIDADLIMITADA', 'EIRL'),
                         ('SOCIEDADCOMERCIALDERESPONSABILIDADLIMITADA', 'SRL')):
        if nombre.endswith(larga):
            return nombre[:-len(larga)] + corta
    return nombre


def parse_declaracion_postor(pages, source, method):
    for pagina, texto in enumerate(pages, 1):
        cabecera = sin_tildes(texto[:2600]).upper()
        if ('DECLARACION JURADA DE DATOS DEL POSTOR' not in cabecera
                or 'DATOS DEL POSTOR EN CONSORCIO' in cabecera
                or not detectar_inicio(texto) or es_plantilla_en_blanco(texto)):
            continue
        separacion = re.search(r'(?im)^\s*DATOS\s+DEL\s+POSTOR\s*$', texto)
        if not separacion:
            continue
        postor = empresa_postora(texto[separacion.end():])
        if not postor['ruc'] or not postor['razon_social']:
            continue
        domicilio = re.sub(r'^DOMICILIO(?:\s+LEGAL)?\s*:?\s*', '', postor['domicilio'], flags=re.I)
        campos = {'ruc': postor['ruc'], 'razon_social': postor['razon_social'],
                  'domicilio_legal': domicilio, 'correo': postor['correo']}
        telefonos = postor['telefonos'].split(' / ')
        if len(telefonos) == 1 and telefonos[0]:
            clave = 'celular' if len(telefonos[0]) == 9 else 'telefono'
            campos[clave] = telefonos[0]
        tomador = _hojas(campos, source, pagina, method)
        if 'razon_social' not in tomador:
            continue
        rep = re.search(r'(?is)\bEl que (?:se\s+)?suscribe\s*,?\s*([^,\n]+),\s*'
                        r'Representante Legal de\s+(.{4,140}?)\s*,?\s*'
                        r'identificad[oa]\s+con\s+D\.?N\.?I\.?\s*(?:N[^\d\n]{0,5})?\s*(\d{8})(?!\d)',
                        texto[:separacion.start()])
        firmante = {}
        if rep and _identidad({'value': rep.group(2)}) == _identidad(tomador['razon_social']):
            firmante = _hojas({'nombre': rep.group(1), 'dni': rep.group(3), 'tipo_documento': 'DNI'},
                              source, pagina, method)
        return tomador, firmante
    return {}, {}


def parse_promesa_fianzas(pages, source, method):
    for pagina, texto in enumerate(pages, 1):
        if not es_titulo([linea for linea in texto.splitlines() if linea.strip()], primeras=24):
            continue
        entidad = re.search(r'(?im)^[ \t]*Integrantes del (CONSORCIO[ \t]+[^\n]{3,90})[ \t]*$', texto)
        rep = re.search(r'(?is)\bDesignamos\s+a\s+([^,\n]{5,140}),\s*identificad[oa]\s+con\s+'
                        r'D\.?N\.?I\.?\s*(?:N[^\d\n]{0,5})?\s*(\d{8})(?!\d)\s*[,;]?\s*'
                        r'(?:[a-z]\)\s+)?como\s+representante\s+com[uú]n\s+del\s+consorcio', texto)
        if entidad and rep:
            return texto, {'tomador': _hojas({'razon_social': entidad.group(1)}, source, pagina, method),
                           'representante': _hojas({'nombre': rep.group(1), 'dni': rep.group(2),
                                                     'tipo_documento': 'DNI'}, source, pagina, method)}
    return '', {}


def cargo_firmante(hoja_cargo):
    cargo = sin_tildes((hoja_cargo or {}).get('value', '')).upper()
    if re.search(r'\bSUB[\s-]*GERENTE\b', cargo):
        return False
    return bool(re.search(r'\bGERENTE\s+GENERAL\b|\bREPRESENTANTE\s+LEGAL\b|\bTITULAR[\s-]*GERENTE\b',
                          cargo))


def es_firmante(certificado):
    return bool(certificado.get('_representante_expreso')) or cargo_firmante(certificado.get('cargo'))


def completar_firmante_ficha(result):
    filas = [f for f in result.get('representantes_legales') or [] if f.get('documento')]
    if not filas:
        return
    firmantes = {}
    for fila in filas:
        if cargo_firmante(fila.get('cargo')):
            firmantes.setdefault(_identidad(fila['documento']), fila)
    avisos = result['warnings']
    representante = result.get('representante') or {}
    if representante.get('dni'):
        if firmantes and _identidad(representante['dni']) not in firmantes:
            avisos.append('La Ficha RUC y la vigencia nombran firmantes distintos. Confirma quién firma.')
        return
    if len(firmantes) > 1:
        avisos.append('La Ficha RUC trae varios representantes con cargo de firmante. Confirma quién firma.')
        return
    if not firmantes:
        if not any('confirma quién firma' in w.lower() for w in avisos):
            cargos = sorted({f['cargo']['value'] for f in filas if f.get('cargo')})
            avisos.append('La Ficha RUC no trae gerente general ni representante legal'
                          + (f' (solo: {", ".join(cargos)})' if cargos else '') + '. Confirma quién firma.')
        return
    fila = next(iter(firmantes.values()))
    representante = result.setdefault('representante', {})
    for clave, origen in (('nombre', 'nombre'), ('dni', 'documento'),
                          ('tipo_documento', 'tipo_documento'), ('cargo', 'cargo')):
        if origen in fila:
            representante.setdefault(clave, dict(fila[origen]))


def completar_identidad(result, constancias, vigencias, declaraciones):
    tomador = result['tomador']
    nombre = _identidad(tomador.get('razon_social', {}))
    ruc = _identidad(tomador.get('ruc', {}))
    recibos = [c for c in [*constancias, *(d[0] for d in declaraciones)] if (not ruc or _identidad(c['ruc']) == ruc)
               and (not nombre or _identidad(c['razon_social']) == nombre)]
    if len({(_identidad(c['ruc']), _identidad(c['razon_social'])) for c in recibos}) == 1:
        for clave in {k for c in recibos for k in c}:
            disponibles = [c[clave] for c in recibos if clave in c]
            normalizar = _identidad if clave in ('ruc', 'razon_social') else lambda v: v['value'].casefold()
            if len({normalizar(v) for v in disponibles}) == 1:
                tomador.setdefault(clave, disponibles[0])
    elif recibos and not ruc:
        result['warnings'].append('Hay distintas empresas en las constancias SUNAT. Confirma cuál es el tomador.')
        return

    nombre = _identidad(tomador.get('razon_social', {}))
    if not nombre and tomador.get('ruc'):
        return
    certificados = [v for v in vigencias if not nombre or _identidad(v['razon_social']) == nombre]
    if not certificados and tomador.get('ruc'):

        certificados = [{**rep, 'razon_social': titular['razon_social'], '_representante_expreso': True}
                        for titular, rep in declaraciones
                        if rep and _identidad(titular['ruc']) == _identidad(tomador['ruc'])]
    if len({(_identidad(v['razon_social']), _identidad(v['dni']), _identidad(v['nombre']))
            for v in certificados}) != 1:
        if certificados:
            result['warnings'].append('Las vigencias acreditan identidades distintas. Confirma quién firma.')
        return
    vigente = certificados[0]
    tomador.setdefault('razon_social', vigente['razon_social'])
    if es_firmante(vigente):
        representante = result.setdefault('representante', {})
        for clave in ('nombre', 'nombres', 'apellidos', 'dni', 'tipo_documento', 'cargo'):
            disponibles = [v[clave] for v in certificados if clave in v]
            if len({_identidad(v) for v in disponibles}) == 1:
                representante.setdefault(clave, disponibles[0])
        fila = {k: representante[k] for k in ('nombre', 'tipo_documento', 'cargo') if k in representante}
        fila['documento'] = representante['dni']
    else:

        cargo = vigente.get('cargo', {}).get('value')
        result['warnings'].append(
            f'La vigencia de poder acredita el cargo «{cargo}», que no es gerente general ni'
            ' representante legal: confirma quién firma.' if cargo else
            'La vigencia de poder no trae el cargo: no se sabe si es gerente general o'
            ' representante legal. Confirma quién firma.')
        fila = {k: vigente[k] for k in ('nombre', 'tipo_documento', 'cargo') if k in vigente}
        fila['documento'] = vigente['dni']
    registrados = result.get('representantes_legales')
    if not registrados:
        result['representantes_legales'] = [fila]
        return
    for registrado in registrados:
        if _identidad(registrado.get('documento', {})) == _identidad(fila['documento']):
            for clave, hoja in fila.items():
                registrado.setdefault(clave, hoja)
