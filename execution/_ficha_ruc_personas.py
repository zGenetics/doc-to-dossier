import copy
import re

from _campos import campos_de
from _extract_common import sin_tildes


_LISTAS = [('accionistas', 'accionistas'), ('administradores', 'representantes'),
           ('representantes_legales', 'representantes')]
AVISO_VARIAS_EMPRESAS = ('Ficha RUC: hay Fichas RUC de varias empresas en una misma lectura; sus socios'
                         ' y representantes no se atribuyen hasta separar los documentos por empresa.')


def _filas(lectura, nombre, origen):
    return [{k: copy.deepcopy(v) for k, v in fila.items() if k in campos_de(nombre)}
            for fila in lectura[origen]]


def incorporar_personas(result, lectura, ruc):
    result.setdefault('warnings', []).extend(lectura['warnings'])
    anteriores = result.setdefault('_personas_ficha_ruc', [])
    anteriores.append({'ruc': ruc, **copy.deepcopy(lectura)})
    if len({p.get('ruc') for p in anteriores}) > 1:
        for previa in anteriores[:-1]:
            for nombre, origen in _LISTAS:
                quitar = _filas(previa, nombre, origen)
                if quitar and nombre in result:
                    result[nombre] = [f for f in result[nombre] if f not in quitar]
                    if not result[nombre]:
                        del result[nombre]
        if AVISO_VARIAS_EMPRESAS not in result['warnings']:
            result['warnings'].append(AVISO_VARIAS_EMPRESAS)
        return
    for nombre, origen in _LISTAS:
        filas = _filas(lectura, nombre, origen)
        if filas:
            result.setdefault(nombre, []).extend(filas)


def _hojas(data, prefijo=''):
    for clave, valor in data.items():
        if clave.startswith('_') or not isinstance(valor, dict):
            continue
        ruta = f'{prefijo}.{clave}' if prefijo else clave
        if 'value' in valor:
            yield ruta, valor
        else:
            yield from _hojas(valor, ruta)


def _lecturas(data, prefijo=''):
    for lectura in data.get('_personas_ficha_ruc', []):
        yield prefijo, lectura
    for pid, participante in data.get('participants', {}).items():
        yield from _lecturas(participante, f'participants.{pid}.')


def _ambitos(data, prefijo=''):
    yield prefijo, data
    for pid, participante in data.get('participants', {}).items():
        yield from _ambitos(participante, f'participants.{pid}.')


def _complementos_listas(fuentes):
    ambitos = {}
    for _, data in fuentes:
        for prefijo, nodo in _ambitos(data):
            ambitos.setdefault(prefijo, []).append(nodo)
    salida = {}
    for prefijo, nodos in ambitos.items():
        proveedores = []
        for nodo in nodos:
            for lectura in nodo.get('_personas_ficha_ruc', []):
                proveedores.extend(lectura['representantes'])
            for fila in nodo.get('administradores', []):
                proveedores.append({k: v for k, v in fila.items()
                                     if k in ('documento', 'nacionalidad', 'profesion')})
            rep = nodo.get('representante', {})
            if rep.get('dni'):
                proveedores.append({'documento': rep['dni'],
                                     **{k: rep[k] for k in ('nacionalidad', 'profesion') if k in rep}})
        for ns in ('accionistas', 'representantes_legales'):
            for nodo in nodos:
                for fila in nodo.get(ns, []):
                    documento = (fila.get('documento') or {}).get('value')
                    if not documento:
                        continue
                    for proveedor in proveedores:
                        if (proveedor.get('documento') or {}).get('value') != documento:
                            continue
                        complemento = {k: copy.deepcopy(v) for k, v in proveedor.items()
                                       if k in campos_de(ns) and k not in fila}
                        if complemento:
                            salida.setdefault(prefijo + ns, []).append(
                                {'documento': copy.deepcopy(fila['documento']), **complemento})
    datos = {}
    for ruta, filas in salida.items():
        nodo = datos
        partes = ruta.split('.')
        for parte in partes[:-1]:
            nodo = nodo.setdefault(parte, {})
        nodo[partes[-1]] = filas
    return datos


def fuentes_de_personas(fuentes):
    identidades = {}
    empresas = {}
    nombres_regex = {}
    for metodo, datos in fuentes:
        for ruta, hoja in _hojas(datos):
            if ruta.endswith('.representante.dni') or ruta == 'representante.dni':
                identidades.setdefault(ruta[:-4], set()).add(str(hoja['value']).strip())
            if ruta.endswith('tomador.ruc'):
                empresas.setdefault(ruta[:-len('tomador.ruc')], set()).add(str(hoja['value']).strip())
            if metodo == 'regex' and ruta.endswith('representante.nombre'):
                nombres_regex.setdefault(ruta, set()).add(str(hoja['value']))
    adicionales = {}
    avisos = []
    for _, datos in fuentes:
        for prefijo, lectura in _lecturas(datos):
            if lectura.get('ruc') and empresas.get(prefijo) != {lectura['ruc']}:
                avisos.append('Ficha RUC: identidad de la empresa sin resolver; '
                              'los contactos personales quedan sin atribuir.')
                continue
            for ruta, documentos in identidades.items():
                if not ruta.startswith(prefijo):
                    continue
                if not prefijo and ruta.startswith('participants.'):
                    ambito = '.'.join(ruta.split('.')[:2]) + '.'
                    if not lectura.get('ruc') or empresas.get(ambito) != {lectura['ruc']}:
                        continue
                if len(documentos) != 1:
                    avisos.append(f'{ruta}: documento en conflicto; no se atribuyeron datos de la Ficha RUC.')
                    continue
                for fila in lectura['representantes']:
                    if ((fila.get('tipo_documento') or {}).get('value') != 'DNI'
                            or (fila.get('documento') or {}).get('value') not in documentos):
                        continue
                    for campo, hoja in fila.items():
                        if campo in campos_de('representante'):
                            clave = f'{ruta}.{campo}'
                            copia = copy.deepcopy(hoja)
                            if campo == 'nombre' and len(variantes := nombres_regex.get(clave, set())) == 1:
                                nombre = next(iter(variantes))
                                literal = str(hoja['value'])

                                if _palabras_nombre(nombre) == _palabras_nombre(literal):
                                    copia['value'] = nombre
                                    copia.setdefault('evidence', literal)
                            adicionales.setdefault(clave, []).append(copia)

                    ubigeo = fila.get('ubigeo')
                    if ubigeo:
                        partes = ubigeo['value'].split()
                        if len(partes) == 3 and len(set(partes)) == 1:
                            for campo in ('departamento', 'provincia', 'distrito'):
                                adicionales.setdefault(f'{ruta}.{campo}', []).append(
                                    {**copy.deepcopy(ubigeo), 'value': partes[0]})
    complementos = _complementos_listas(fuentes)
    if not adicionales and not avisos and not complementos:
        return fuentes
    return [*fuentes, ('regex', {**complementos, '_field_candidates': adicionales,
                                'warnings': sorted(set(avisos))})]


def _palabras_nombre(nombre):
    return sorted(re.findall(r'[A-Z]+', sin_tildes(nombre).upper()))
