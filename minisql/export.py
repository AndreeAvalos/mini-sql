"""Exportar resultados a CSV, Excel (.xlsx), JSON o sentencias INSERT. Sin Qt: recibe encabezados y filas (listas de
valores tal como llegan de Oracle) y escribe el archivo. El .xlsx se arma a mano (es un zip con XML), sin depender de
otra biblioteca."""
import csv
import datetime
import io
import json
import zipfile
from dataclasses import dataclass
from decimal import Decimal
from xml.sax.saxutils import escape

from .db.grid import sql_literal

FORMATS = {
    "xlsx": ("Excel (.xlsx)", ".xlsx", "Una hoja de Excel con los tipos de dato: números como números y fechas como "
                                       "fechas. Lista para filtrar, sumar o hacer tablas dinámicas."),
    "csv": ("CSV (.csv)", ".csv", "Texto separado por comas (o punto y coma / tabulador). Lo abre Excel y casi "
                                  "cualquier programa; ideal para importar en otra base."),
    "json": ("JSON (.json)", ".json", "Una lista de objetos {columna: valor}, para usar desde código o una API."),
    "sql": ("Sentencias INSERT (.sql)", ".sql", "Un INSERT por fila, para cargar los mismos datos en otra tabla o "
                                                "en otra base."),
}
TEXT_FORMATS = ("csv", "json", "sql")      # los que también se pueden copiar al portapapeles
DELIMITERS = {",": "Coma ( , )", ";": "Punto y coma ( ; )", "\t": "Tabulador"}


@dataclass
class ExportOptions:
    fmt: str = "xlsx"
    headers: bool = True                   # CSV/Excel: primera fila con los nombres de las columnas
    delimiter: str = ","                   # CSV
    excel_bom: bool = True                 # CSV: UTF-8 con BOM, así Excel muestra bien los acentos
    null_text: str = ""                    # CSV: cómo se escribe NULL
    table: str = "TABLA"                   # INSERT: tabla destino
    pretty: bool = True                    # JSON: con sangría


def text_value(value, null_text=""):
    """Un valor como texto para CSV: fechas ISO, binarios en hexadecimal, NULL como null_text."""
    if value is None:
        return null_text
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).hex().upper()
    if isinstance(value, datetime.datetime):
        if value.microsecond:
            return value.isoformat(sep=" ")
        if value.time() == datetime.time():
            return value.strftime("%Y-%m-%d")
        return value.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(value, datetime.date):
        return value.strftime("%Y-%m-%d")
    return str(value)


def json_value(value):
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    return text_value(value)


# --- formatos de texto
def render_text(headers, rows, options):
    """CSV, JSON o INSERT como texto (también para copiar al portapapeles)."""
    if options.fmt == "csv":
        out = io.StringIO()
        writer = csv.writer(out, delimiter=options.delimiter, lineterminator="\r\n")
        if options.headers:
            writer.writerow(headers)
        for row in rows:
            writer.writerow([text_value(v, options.null_text) for v in row])
        return out.getvalue()
    if options.fmt == "json":
        data = [{h: json_value(v) for h, v in zip(headers, row, strict=True)} for row in rows]
        return json.dumps(data, ensure_ascii=False, indent=2 if options.pretty else None) + "\n"
    if options.fmt == "sql":
        cols = ", ".join(_identifier(h) for h in headers)
        lines = [f"INSERT INTO {options.table} ({cols}) VALUES ({', '.join(sql_literal(v) for v in row)});"
                 for row in rows]
        return "\n".join(lines) + ("\n" if lines else "")
    raise ValueError(f"Formato sin versión de texto: {options.fmt}")


def _identifier(name):
    """Nombre de columna para el INSERT: tal cual si es un nombre simple en mayúsculas; si no, entre comillas."""
    simple = name.isupper() and name.replace("_", "").replace("$", "").replace("#", "").isalnum() \
        and name[0].isalpha()
    return name if simple else '"' + name.replace('"', '""') + '"'


# --- Excel
_EXCEL_EPOCH = datetime.datetime(1899, 12, 30)
_STYLE_HEADER, _STYLE_DATE, _STYLE_DATETIME = 1, 2, 3
_MAX_XLSX_ROWS = 1_048_576


def _col_letter(i):
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def _xlsx_cell(ref, value):
    if value is None:
        return ""
    if isinstance(value, bool):
        value = str(value)
    if isinstance(value, (int, float, Decimal)):
        return f'<c r="{ref}"><v>{value}</v></c>'
    if isinstance(value, (datetime.datetime, datetime.date)):
        dt = value if isinstance(value, datetime.datetime) else datetime.datetime(value.year, value.month, value.day)
        serial = (dt - _EXCEL_EPOCH).total_seconds() / 86400
        style = _STYLE_DATE if dt.time() == datetime.time() else _STYLE_DATETIME
        return f'<c r="{ref}" s="{style}"><v>{serial!r}</v></c>'
    text = escape(text_value(value))[:32767]                     # límite de una celda de Excel
    return f'<c r="{ref}" t="inlineStr"><is><t xml:space="preserve">{text}</t></is></c>'


def write_xlsx(stream, headers, rows, options):
    rows = list(rows)
    if len(rows) + options.headers > _MAX_XLSX_ROWS:
        raise ValueError(f"Excel admite hasta {_MAX_XLSX_ROWS:,} filas por hoja: exporta a CSV.".replace(",", "."))
    widths = [min(max(len(str(h)), 8), 60) for h in headers]
    body = []
    n = 0
    if options.headers:
        n += 1
        cells = "".join(f'<c r="{_col_letter(j)}1" t="inlineStr" s="{_STYLE_HEADER}"><is><t>{escape(str(h))}</t>'
                        "</is></c>" for j, h in enumerate(headers))
        body.append(f'<row r="1">{cells}</row>')
    for row in rows:
        n += 1
        body.append(f'<row r="{n}">' + "".join(_xlsx_cell(f"{_col_letter(j)}{n}", v) for j, v in enumerate(row))
                    + "</row>")
        if n <= 200:                                             # ancho de columna: mirar las primeras filas
            for j, v in enumerate(row):
                widths[j] = min(max(widths[j], len(text_value(v)) + 1), 60)
    cols = "".join(f'<col min="{j + 1}" max="{j + 1}" width="{w + 2}" customWidth="1"/>' for j, w in enumerate(widths))
    freeze = ('<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" '
              'state="frozen"/></sheetView></sheetViews>') if options.headers else ""
    sheet = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
             '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
             f'{freeze}<cols>{cols}</cols><sheetData>{"".join(body)}</sheetData>'
             + (f'<autoFilter ref="A1:{_col_letter(len(headers) - 1)}{max(n, 1)}"/>'
                if options.headers and headers else "") + '</worksheet>')
    parts = {
        "[Content_Types].xml":
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            '<Override PartName="/xl/styles.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/></Types>',
        "_rels/.rels":
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/'
            'officeDocument" Target="xl/workbook.xml"/></Relationships>',
        "xl/workbook.xml":
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            '<sheets><sheet name="Resultados" sheetId="1" r:id="rId1"/></sheets></workbook>',
        "xl/_rels/workbook.xml.rels":
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/'
            'worksheet" Target="worksheets/sheet1.xml"/>'
            '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/'
            'styles" Target="styles.xml"/></Relationships>',
        "xl/styles.xml":
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<numFmts count="2"><numFmt numFmtId="164" formatCode="yyyy-mm-dd"/>'
            '<numFmt numFmtId="165" formatCode="yyyy-mm-dd hh:mm:ss"/></numFmts>'
            '<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font>'
            '<font><b/><sz val="11"/><name val="Calibri"/></font></fonts>'
            '<fills count="2"><fill><patternFill patternType="none"/></fill>'
            '<fill><patternFill patternType="gray125"/></fill></fills>'
            '<borders count="1"><border/></borders>'
            '<cellStyleXfs count="1"><xf/></cellStyleXfs>'
            '<cellXfs count="4"><xf/><xf fontId="1" applyFont="1"/>'
            '<xf numFmtId="164" applyNumberFormat="1"/><xf numFmtId="165" applyNumberFormat="1"/></cellXfs>'
            '</styleSheet>',
        "xl/worksheets/sheet1.xml": sheet,
    }
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in parts.items():
            z.writestr(name, data)


# --- punto de entrada
def export_to_file(path, headers, rows, options):
    """Escribe el archivo y devuelve cuántas filas se exportaron."""
    rows = list(rows)
    if options.fmt == "xlsx":
        with open(path, "wb") as f:
            write_xlsx(f, headers, rows, options)
    else:
        encoding = "utf-8-sig" if options.fmt == "csv" and options.excel_bom else "utf-8"
        with open(path, "w", encoding=encoding, newline="") as f:
            f.write(render_text(headers, rows, options))
    return len(rows)


def select_columns(headers, rows, columns):
    """Solo las columnas elegidas (índices, en ese orden)."""
    return [headers[i] for i in columns], [[row[i] for i in columns] for row in rows]
