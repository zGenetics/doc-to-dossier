import json
from openpyxl.workbook.defined_name import DefinedName
from openpyxl.utils import quote_sheetname
from _fill_common import get_dotted, NO_APLICA

PREFIX = '_dossier_control_'


def definir_control(wb, marca):
    campo, opcion = marca.get('campo'), marca.get('opcion')
    if not campo or not isinstance(opcion, str) or not opcion:
        raise ValueError('control_xlsx dinámico requiere campo y opcion')
    if marca.get('texto') != '{{x:%s=%s}}' % (campo, opcion):
        raise ValueError('control_xlsx: texto y campo/opcion no coinciden')
    if marca['hoja'] not in wb.sheetnames:
        raise ValueError('control_xlsx: hoja inexistente')
    metadata = {k: marca[k] for k in ('hoja', 'control', 'campo', 'opcion')}
    nombre = PREFIX + str(sum(n.startswith(PREFIX) for n in wb.defined_names) + 1)
    wb.defined_names.add(DefinedName(nombre, hidden=True,
        attr_text=quote_sheetname(marca['hoja']) + '!$A$1',
        comment=json.dumps(metadata, ensure_ascii=False)))


def controles_del_libro(wb):
    return [json.loads(dn.comment) for name, dn in wb.defined_names.items()
            if name.startswith(PREFIX)]


def llenar_controles(wb, data, stats):
    cambios, vistos = {}, set()
    for marca in controles_del_libro(wb):
        campo = marca['campo']
        valor = get_dotted(data, campo)
        ausente = valor is None or valor == ''
        cambios[(marca['hoja'], marca['control'])] = int(
            valor is not NO_APLICA and not ausente
            and str(valor).strip().casefold() == marca['opcion'].strip().casefold())
        if campo not in vistos:
            stats['missing' if ausente else 'filled'] += 1
            vistos.add(campo)
    return cambios
