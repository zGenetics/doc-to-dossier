import hashlib
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path, PurePosixPath

EDITABLES = {'.docx', '.doc', '.xlsx', '.xls', '.xlsm'}
INTERMEDIOS = Path(__file__).resolve().parents[1] / '.tmp/pdf_oficina'


OFFICE = r'''
$ErrorActionPreference = 'Stop'
$app = $null; $doc = $null
try {
  if ($env:DOSSIER_PDF_TIPO -eq 'word') {
    $app = New-Object -ComObject Word.Application
    $app.Visible = $false; $app.DisplayAlerts = 0
    $app.AutomationSecurity = 3
    $doc = $app.Documents.Open($env:DOSSIER_PDF_ENTRADA, $false, $true)
    $doc.ExportAsFixedFormat($env:DOSSIER_PDF_SALIDA, 17)
  } else {
    $app = New-Object -ComObject Excel.Application
    $app.Visible = $false; $app.DisplayAlerts = $false
    $app.AutomationSecurity = 3
    $doc = $app.Workbooks.Open($env:DOSSIER_PDF_ENTRADA, 0, $true)
    $impresionFija = @{}
    foreach ($definedName in $doc.Names) {
      if ($definedName.Name -like '*_dossier_impresion_firma_*' -or $definedName.Name -like '*_dossier_impresion_paginas_*') {
        $impresionFija[$definedName.RefersToRange.Worksheet.Name] = $true
      }
    }
    foreach ($sheet in $doc.Worksheets) {
      # Conserva la escala o cantidad de páginas que fijó la receta.
      if ($impresionFija.ContainsKey($sheet.Name)) { continue }
      $sheet.PageSetup.Zoom = $false
      $sheet.PageSetup.FitToPagesWide = 1
      $sheet.PageSetup.FitToPagesTall = $false
      foreach ($cell in $sheet.UsedRange.Cells) {
        if ($cell.Value2 -is [string] -and $cell.Value2.Length -gt 120 -and -not $cell.MergeCells) {
          $cell.WrapText = $true
          $cell.EntireRow.AutoFit() | Out-Null
        }
      }
    }
    $doc.ExportAsFixedFormat(0, $env:DOSSIER_PDF_SALIDA)
  }
} finally {
  if ($null -ne $doc) { $doc.Close($false) }
  if ($null -ne $app) { $app.Quit() }
}
'''


def validar(path):
    from pypdf import PdfReader
    reader = PdfReader(str(path))
    if reader.is_encrypted or not reader.pages:
        raise ValueError('PDF vacío o cifrado')
    return len(reader.pages)


def solo_editable(formato: dict) -> bool:
    return bool(formato.get('solo_editable', False))


def _convertir_copia(origen: Path, destino: Path):
    errores = []
    if os.name == 'nt':
        env = dict(os.environ, DOSSIER_PDF_ENTRADA=str(origen.resolve()),
                   DOSSIER_PDF_SALIDA=str(destino.resolve()),
                   DOSSIER_PDF_TIPO='word' if origen.suffix.lower() in ('.doc', '.docx') else 'excel')
        try:
            subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', OFFICE],
                           env=env, check=True, capture_output=True, timeout=180)
            validar(destino)
            return
        except Exception as exc:
            errores.append(str(exc))
            destino.unlink(missing_ok=True)
    candidates = [Path(r'C:\Program Files\LibreOffice\program\soffice.exe'),
                  Path(r'C:\Program Files (x86)\LibreOffice\program\soffice.exe')]
    soffice = next((str(p) for p in candidates if p.is_file()), None) or shutil.which('soffice')
    if soffice:
        try:
            with tempfile.TemporaryDirectory(dir=destino.parent) as tmp:
                folder = Path(tmp)
                subprocess.run([soffice, '-env:UserInstallation=' + (folder / 'perfil').as_uri(),
                                '--headless', '--convert-to', 'pdf', '--outdir', str(folder), str(origen.resolve())],
                               check=True, capture_output=True, timeout=180)
                pdf = folder / (origen.stem + '.pdf')
                validar(pdf)
                shutil.copy2(pdf, destino)
            return
        except Exception as exc:
            errores.append(str(exc))
    raise RuntimeError(f'No se pudo crear el PDF de {origen.name}. Se necesita Word/Excel o LibreOffice. '
                       + '; '.join(errores))


def convertir(origen: Path, destino: Path):
    if origen.suffix.lower() not in EDITABLES:
        raise ValueError(f'Formato no convertible: {origen.suffix}')
    INTERMEDIOS.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='c-', dir=INTERMEDIOS) as tmp:
        folder = Path(tmp)
        copia = folder / ('entrada' + origen.suffix.lower())
        pdf = folder / 'salida.pdf'
        shutil.copy2(origen, copia)
        _convertir_copia(copia, pdf)
        validar(pdf)
        destino.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(pdf, destino)


def completar(formatos: list[dict], cache: Path) -> list[dict]:
    editables = [f for f in formatos if f['origen'].suffix.lower() in EDITABLES and not solo_editable(f)]
    if not editables:
        return formatos
    cache.mkdir(parents=True, exist_ok=True)
    nuevos = []
    claves = set()
    for f in editables:
        src = f['origen']
        with src.open('rb') as stream:
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        target_dir = cache / ('pdf-v2-' + digest + src.suffix.lower())
        target_dir.mkdir(exist_ok=True)
        pdf = target_dir / 'formato.pdf'
        if pdf.is_file():
            try:
                validar(pdf)
            except Exception:
                pdf.unlink()
        if not pdf.exists():
            parcial = target_dir / 'nuevo.pdf'
            try:
                convertir(src, parcial)
                validar(parcial)
                parcial.replace(pdf)
            finally:
                parcial.unlink(missing_ok=True)
        resto = str(PurePosixPath(f['resto']).with_suffix('.pdf'))
        key = (f['aseguradora'], f.get('scope'), resto.casefold())
        if key in claves:
            raise ValueError(f'Dos editables producirían el mismo PDF: {resto}')
        claves.add(key)
        nuevos.append({**f, 'origen': pdf, 'resto': resto})

    salida = [f for f in formatos if (f['aseguradora'], f.get('scope'), f['resto'].casefold()) not in claves]
    return salida + nuevos
