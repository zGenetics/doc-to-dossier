import hashlib
import sys
import tempfile
import unittest
from pathlib import Path

from pypdf import PdfReader, PdfWriter

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import _expediente_proyecto as proyecto


class ProyectoTest(unittest.TestCase):
    def test_mantiene_ficha_y_solo_sustento_seleccionado_de_fuentes_proyecto(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            def pdf(path,count):
                writer=PdfWriter()
                for _ in range(count): writer.add_blank_page(width=100,height=100)
                with path.open('wb') as f: writer.write(f)
            good=root/'buena.pdf'; bases=root/'bases.pdf'; source=root/'oferta.pdf'
            pdf(good,1); pdf(bases,1); pdf(source,3)
            selection={'formato':'dossier-proyecto-1','oferta_completa':False,'documentos':[
                {'archivo':'buena.pdf','tipo':'buena_pro','orden':1,'sha256':hashlib.sha256(good.read_bytes()).hexdigest()},
                {'archivo':'bases.pdf','tipo':'bases','orden':1,'sha256':hashlib.sha256(bases.read_bytes()).hexdigest()},
                {'archivo':'oferta.pdf','tipo':'oferta','orden':1,'sha256':hashlib.sha256(source.read_bytes()).hexdigest()}]}
            originals=[{'archivo':p.name,'origen':p} for p in (good,bases,source)]
            config=(selection,{'buena_pro':[good],'bases':[bases],'oferta':[source]})
            entries=[
                {'origen':source,'destino':'oferta.pdf','carpeta':None,'motivo':'original'},
                {'fuente':source,'destino':'03 Legal/Ficha RUC.pdf','carpeta':'03 Legal','motivo':'Separación revisada contra el original','desde':2,'hasta':2},
                {'fuente':source,'destino':'04 Experiencia/Obra/Soporte.pdf','carpeta':'04 Experiencia','motivo':'Separación revisada contra el original','desde':3,'hasta':3,'obra':'/elegida'},
                {'fuente':source,'destino':'04 Experiencia/Otra/Soporte.pdf','carpeta':'04 Experiencia','motivo':'Separación revisada contra el original','desde':1,'hasta':1,'obra':'/excluida'},
                {'fuente':source,'destino':'05 Proyecto/Extra.pdf','carpeta':'05 Proyecto','motivo':'Separación revisada contra el original','desde':1,'hasta':1},
                {'origen':root/'reporte.pdf','destino':'Proyecto/Reporte.pdf','carpeta':'05 Proyecto','motivo':'Clasificación automática'},
            ]
            result,_=proyecto.aplicar(entries,originals,config,root/'scratch',[
                {'clave':'/elegida','seleccionada':True},{'clave':'/excluida','seleccionada':False}])
            paths={e['destino'] for e in result}
            self.assertIn('03 Legal/Ficha RUC.pdf',paths)
            self.assertIn('04 Experiencia/Obra/Soporte.pdf',paths)
            self.assertNotIn('04 Experiencia/Otra/Soporte.pdf',paths)
            self.assertNotIn('05 Proyecto/Extra.pdf',paths)
            self.assertNotIn('Proyecto/Reporte.pdf',paths)
            offer=next(e for e in result if e['destino']=='Proyecto/Oferta recibida - incompleta.pdf')
            self.assertEqual(len(PdfReader(__import__('io').BytesIO(offer['datos'])).pages),3)


if __name__ == '__main__': unittest.main()
