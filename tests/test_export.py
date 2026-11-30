"""Exportar resultados: formatos (CSV, Excel, JSON, INSERT) y el asistente paso a paso."""
import datetime
import json
import xml.etree.ElementTree as ET
import zipfile
from decimal import Decimal

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog

from minisql.export import ExportOptions, export_to_file, render_text, select_columns
from minisql.ui import result_panel as panel_module
from minisql.ui.connection_tab import ConnectionTab
from minisql.ui.export_wizard import ExportPlan, ExportSource, ExportWizard

from support import FakeConn, FakeCursor, make_session, run_and_wait, wait_until

HEADERS = ["ID", "NOMBRE", "SALDO", "ALTA", "FIRMA", "nota"]
ROWS = [
    [1, "Ana, \"la\" jefa", Decimal("150.75"), datetime.datetime(2024, 1, 5), b"\x89P", None],
    [2, "Ñandú", Decimal("10"), datetime.datetime(2024, 1, 5, 14, 30), None, "it's"],
]


def test_csv_quotes_and_formats_values():
    text = render_text(HEADERS, ROWS, ExportOptions(fmt="csv", null_text="NULL"))
    lines = text.splitlines()
    assert lines[0] == "ID,NOMBRE,SALDO,ALTA,FIRMA,nota"
    assert lines[1] == '1,"Ana, ""la"" jefa",150.75,2024-01-05,8950,NULL'
    assert lines[2] == "2,Ñandú,10,2024-01-05 14:30:00,NULL,it's"
    semi = render_text(HEADERS, ROWS, ExportOptions(fmt="csv", delimiter=";", headers=False))
    assert semi.splitlines()[0] == '1;"Ana, ""la"" jefa";150.75;2024-01-05;8950;'      # sin encabezados


def test_json_keeps_numbers_as_numbers():
    data = json.loads(render_text(HEADERS, ROWS, ExportOptions(fmt="json")))
    assert data[0]["SALDO"] == 150.75 and data[1]["SALDO"] == 10 and data[0]["nota"] is None
    assert data[0]["ALTA"] == "2024-01-05" and data[0]["FIRMA"] == "8950"


def test_insert_statements():
    sql = render_text(HEADERS, ROWS, ExportOptions(fmt="sql", table="VENTAS.CLIENTES")).splitlines()
    assert sql[0] == ('INSERT INTO VENTAS.CLIENTES (ID, NOMBRE, SALDO, ALTA, FIRMA, "nota") VALUES '
                      "(1, 'Ana, \"la\" jefa', 150.75, TO_DATE('2024-01-05', 'YYYY-MM-DD'), HEXTORAW('8950'), NULL);")
    assert sql[1].endswith("'it''s');")


def test_xlsx_is_a_valid_workbook_with_types(tmp_path):
    path = tmp_path / "r.xlsx"
    assert export_to_file(path, HEADERS, ROWS, ExportOptions(fmt="xlsx")) == 2
    with zipfile.ZipFile(path) as z:
        assert {"[Content_Types].xml", "xl/workbook.xml", "xl/styles.xml", "xl/worksheets/sheet1.xml"} <= set(
            z.namelist())
        parts = {name: ET.fromstring(z.read(name)) for name in z.namelist()}   # todo XML bien formado
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    sheet = parts["xl/worksheets/sheet1.xml"]
    cells = {c.get("r"): c for c in sheet.iter(f"{{{ns['m']}}}c")}
    assert cells["A1"].get("s") == "1" and "".join(cells["A1"].itertext()) == "ID"       # encabezado en negrita
    assert cells["C2"].get("t") is None and cells["C2"].find("m:v", ns).text == "150.75"   # número
    assert cells["D2"].get("s") == "2" and float(cells["D2"].find("m:v", ns).text) == 45296.0   # fecha
    assert cells["D3"].get("s") == "3"                                                      # fecha y hora
    assert "".join(cells["B3"].itertext()) == "Ñandú" and "F2" not in cells                 # NULL: celda vacía
    assert sheet.find("m:sheetViews/m:sheetView/m:pane", ns).get("state") == "frozen"


def test_csv_file_for_excel_has_bom(tmp_path):
    path = tmp_path / "r.csv"
    export_to_file(path, *select_columns(HEADERS, ROWS, [1, 0]), ExportOptions(fmt="csv"))
    raw = path.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf") and raw.decode("utf-8-sig").splitlines()[0] == "NOMBRE,ID"


def test_wizard_walks_through_the_steps(app, tmp_path):
    source = ExportSource(headers=["ID", "NOMBRE"], loaded=200, filtered=200, has_more=True, name="emp_x",
                          table="EMP")
    wizard = ExportWizard(source, str(tmp_path))
    wizard.show()
    wizard.format_page.radios["csv"].setChecked(True)
    wizard.next()                                                      # 2. qué exportar
    content = wizard.content_page
    assert content.scope() == "all" and set(content.scopes) == {"all", "loaded"}
    content.columns.item(1).setCheckState(Qt.Unchecked)
    assert content.isComplete()
    content.columns.item(0).setCheckState(Qt.Unchecked)
    assert not content.isComplete()                                    # sin columnas no se puede seguir
    content.columns.item(0).setCheckState(Qt.Checked)
    wizard.next()                                                      # 3. opciones
    assert wizard.options_page.csv_box.isVisibleTo(wizard) and not wizard.options_page.sql_box.isVisibleTo(wizard)
    wizard.options_page.delimiter.setCurrentIndex(1)                   # punto y coma
    wizard.next()                                                      # 4. destino
    dest = wizard.destination_page
    assert dest.path.text().endswith("emp_x.csv") and "columna(s)" in dest.summary.text()
    plan = wizard.plan()
    assert plan.options.fmt == "csv" and plan.options.delimiter == ";" and plan.columns == [0]
    assert plan.scope == "all" and not plan.to_clipboard
    wizard.back()
    wizard.back()
    wizard.back()
    wizard.format_page.radios["xlsx"].setChecked(True)
    for _ in range(3):
        wizard.next()
    assert dest.path.text().endswith("emp_x.xlsx") and not dest.to_clipboard.isEnabled()   # Excel: solo archivo
    wizard.close()


def test_export_all_fetches_the_missing_rows(app, tmp_path, monkeypatch):
    tab = ConnectionTab(make_session(FakeConn()), "T", "PROD")
    sheet = tab.current_sheet()
    run_and_wait(app, sheet, "select * from big_table")
    panel = sheet.results
    assert panel.export_btn.isVisible() or panel.export_btn.isVisibleTo(panel)
    path = tmp_path / "todo.csv"
    plan = ExportPlan(options=ExportOptions(fmt="csv"), scope="all", columns=[0], path=str(path), open_after=False)

    class Wizard:                                                      # el usuario completó el asistente
        def __init__(self, source, folder, parent):
            assert source.has_more and source.loaded == 200 and source.name.startswith("big_table_")

        def exec(self):
            return QDialog.Accepted

        def plan(self):
            return plan
    monkeypatch.setattr(panel_module, "ExportWizard", Wizard)
    monkeypatch.setattr(panel_module, "save_settings", lambda data: None)
    panel.export()
    assert wait_until(app, path.exists)
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    assert len(lines) == 1 + FakeCursor.big_rows and lines[0] == panel.model.headers[0]
    assert "exportadas a todo.csv" in panel.state.text()
