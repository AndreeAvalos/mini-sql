"""Asistente para exportar resultados, paso a paso: formato → qué filas y columnas → opciones → destino."""
from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QRadioButton,
    QVBoxLayout,
    QWidget,
    QWizard,
    QWizardPage,
)

from ..config import MAX_ROWS
from ..export import DELIMITERS, FORMATS, TEXT_FORMATS, ExportOptions
from .style import MUTED_COLOR


@dataclass
class ExportSource:
    """Lo que el asistente necesita saber de los resultados (sin tocar el panel)."""
    headers: list
    loaded: int                     # filas cargadas
    filtered: int                   # las que pasan el filtro (= loaded si no hay filtro)
    selected: int = 0               # filas seleccionadas
    has_more: bool = False          # quedan filas en Oracle sin traer
    name: str = "resultados"        # para el nombre del archivo
    table: str = "TABLA"            # para los INSERT


@dataclass
class ExportPlan:
    options: ExportOptions
    scope: str = "loaded"           # all | loaded | filtered | selected
    columns: list = field(default_factory=list)
    to_clipboard: bool = False
    path: str = ""
    open_after: bool = True


SCOPE_TEXT = {
    "all": "Toda la consulta: trae de Oracle las filas que faltan (hasta {max}) y las exporta",
    "loaded": "Las filas cargadas ({n})",
    "filtered": "Solo las que pasan el filtro ({n})",
    "selected": "Solo las filas seleccionadas ({n})",
}


def _hint(text):
    label = QLabel(text)
    label.setWordWrap(True)
    label.setStyleSheet(f"color: {MUTED_COLOR}; margin-left: 24px;")
    return label


class FormatPage(QWizardPage):
    def __init__(self):
        super().__init__()
        self.setTitle("1. Formato")
        self.setSubTitle("¿En qué formato quieres los resultados?")
        layout = QVBoxLayout(self)
        self.group = QButtonGroup(self)
        self.radios = {}
        for key, (label, _ext, help_text) in FORMATS.items():
            radio = QRadioButton(label)
            self.group.addButton(radio)
            self.radios[key] = radio
            layout.addWidget(radio)
            layout.addWidget(_hint(help_text))
            layout.addSpacing(4)
        layout.addStretch(1)
        self.radios["xlsx"].setChecked(True)

    def fmt(self):
        return next(k for k, r in self.radios.items() if r.isChecked())


class ContentPage(QWizardPage):
    def __init__(self, source):
        super().__init__()
        self.setTitle("2. Qué exportar")
        self.setSubTitle("Elige las filas y las columnas.")
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("<b>Filas</b>"))
        self.scopes = {}
        counts = {"loaded": source.loaded, "filtered": source.filtered, "selected": source.selected}
        available = (["all"] if source.has_more else []) + ["loaded"]
        if source.filtered != source.loaded:
            available.append("filtered")
        if source.selected:
            available.append("selected")
        group = QButtonGroup(self)
        for scope in available:
            radio = QRadioButton(SCOPE_TEXT[scope].format(n=f"{counts.get(scope, 0):,}".replace(",", "."),
                                                          max=f"{MAX_ROWS:,}".replace(",", ".")))
            group.addButton(radio)
            self.scopes[scope] = radio
            layout.addWidget(radio)
        default = ("selected" if source.selected > 1 else "filtered" if "filtered" in available
                   else "all" if source.has_more else "loaded")
        self.scopes[default].setChecked(True)

        layout.addSpacing(8)
        head = QHBoxLayout()
        head.addWidget(QLabel("<b>Columnas</b>"), 1)
        for text, state in (("Todas", Qt.Checked), ("Ninguna", Qt.Unchecked)):
            btn = QPushButton(text)
            btn.clicked.connect(lambda _c=False, s=state: self._check_all(s))
            head.addWidget(btn)
        layout.addLayout(head)
        self.columns = QListWidget()
        for header in source.headers:
            item = QListWidgetItem(str(header))
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked)
            self.columns.addItem(item)
        self.columns.itemChanged.connect(lambda _i: self.completeChanged.emit())
        layout.addWidget(self.columns, 1)

    def _check_all(self, state):
        for i in range(self.columns.count()):
            self.columns.item(i).setCheckState(state)

    def scope(self):
        return next(k for k, r in self.scopes.items() if r.isChecked())

    def checked_columns(self):
        return [i for i in range(self.columns.count()) if self.columns.item(i).checkState() == Qt.Checked]

    def isComplete(self):
        return bool(self.checked_columns())


class OptionsPage(QWizardPage):
    def __init__(self, source):
        super().__init__()
        self.setTitle("3. Opciones")
        layout = QVBoxLayout(self)
        self.headers = QCheckBox("Primera fila con los nombres de las columnas")
        self.headers.setChecked(True)
        layout.addWidget(self.headers)

        self.csv_box = QWidget()
        csv_form = QFormLayout(self.csv_box)
        csv_form.setContentsMargins(0, 8, 0, 0)
        self.delimiter = QComboBox()
        for sep, label in DELIMITERS.items():
            self.delimiter.addItem(label, sep)
        self.excel_bom = QCheckBox("Que Excel muestre bien los acentos (UTF-8 con BOM)")
        self.excel_bom.setChecked(True)
        self.null_text = QLineEdit()
        self.null_text.setPlaceholderText("vacío")
        csv_form.addRow("Separador", self.delimiter)
        csv_form.addRow(self.excel_bom)
        csv_form.addRow("Escribir NULL como", self.null_text)
        layout.addWidget(self.csv_box)

        self.xlsx_note = _hint("La fila de encabezados queda fija y con filtros. Números y fechas se guardan con su "
                               "tipo, así Excel puede ordenarlos y sumarlos.")
        layout.addWidget(self.xlsx_note)

        self.json_pretty = QCheckBox("Con sangría (más fácil de leer)")
        self.json_pretty.setChecked(True)
        layout.addWidget(self.json_pretty)

        self.sql_box = QWidget()
        sql_form = QFormLayout(self.sql_box)
        sql_form.setContentsMargins(0, 0, 0, 0)
        self.table = QLineEdit(source.table)
        self.table.textChanged.connect(lambda _t: self.completeChanged.emit())
        sql_form.addRow("Tabla destino", self.table)
        sql_form.addRow(_hint("Ejemplo: INSERT INTO TABLA (COL1, COL2) VALUES (…); — un INSERT por fila, sin "
                              "COMMIT."))
        layout.addWidget(self.sql_box)
        layout.addStretch(1)

    def initializePage(self):
        fmt = self.wizard().format_page.fmt()
        self.setSubTitle(f"Ajustes para {FORMATS[fmt][0]}.")
        self.headers.setVisible(fmt in ("csv", "xlsx"))
        self.csv_box.setVisible(fmt == "csv")
        self.xlsx_note.setVisible(fmt == "xlsx")
        self.json_pretty.setVisible(fmt == "json")
        self.sql_box.setVisible(fmt == "sql")

    def isComplete(self):
        fmt = self.wizard().format_page.fmt() if self.wizard() else None
        return fmt != "sql" or bool(self.table.text().strip())

    def options(self, fmt):
        return ExportOptions(fmt=fmt, headers=self.headers.isChecked(), delimiter=self.delimiter.currentData(),
                             excel_bom=self.excel_bom.isChecked(), null_text=self.null_text.text(),
                             table=self.table.text().strip() or "TABLA", pretty=self.json_pretty.isChecked())


class DestinationPage(QWizardPage):
    def __init__(self, source, folder):
        super().__init__()
        self.source, self.folder = source, folder
        self.setTitle("4. Destino")
        self.setSubTitle("¿Dónde lo guardo?")
        layout = QVBoxLayout(self)
        self.to_file = QRadioButton("Guardar en un archivo")
        self.to_clipboard = QRadioButton("Copiar al portapapeles (para pegarlo en otro programa)")
        group = QButtonGroup(self)
        group.addButton(self.to_file)
        group.addButton(self.to_clipboard)
        self.to_file.setChecked(True)
        layout.addWidget(self.to_file)
        row = QHBoxLayout()
        row.setContentsMargins(24, 0, 0, 0)
        self.path = QLineEdit()
        browse = QPushButton("Examinar…")
        browse.clicked.connect(self.browse)
        row.addWidget(self.path, 1)
        row.addWidget(browse)
        layout.addLayout(row)
        self.open_after = QCheckBox("Abrir el archivo al terminar")
        self.open_after.setChecked(True)
        self.open_after.setStyleSheet("margin-left: 24px;")
        layout.addWidget(self.open_after)
        layout.addSpacing(6)
        layout.addWidget(self.to_clipboard)
        layout.addSpacing(12)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        layout.addStretch(1)
        for w in (self.to_file, self.to_clipboard):
            w.toggled.connect(self._sync)
        self.path.textChanged.connect(lambda _t: self.completeChanged.emit())

    def initializePage(self):
        wizard = self.wizard()
        fmt = wizard.format_page.fmt()
        ext = FORMATS[fmt][1]
        current = self.path.text().strip()
        if not current:
            self.path.setText(str(Path(self.folder) / f"{self.source.name}{ext}"))
        else:
            self.path.setText(str(Path(current).with_suffix(ext)))         # cambió el formato: otra extensión
        self.to_clipboard.setEnabled(fmt in TEXT_FORMATS)
        if fmt not in TEXT_FORMATS:
            self.to_file.setChecked(True)
        scope = wizard.content_page.scope()
        rows = {"all": "toda la consulta", "loaded": f"{self.source.loaded:,} filas",
                "filtered": f"{self.source.filtered:,} filas", "selected": f"{self.source.selected:,} filas"}[scope]
        ncols = len(wizard.content_page.checked_columns())
        self.summary.setText(f"<b>Resumen:</b> {FORMATS[fmt][0]} · {rows.replace(',', '.')} · {ncols} columna(s).")
        self._sync()

    def _sync(self):
        on_file = self.to_file.isChecked()
        self.path.setEnabled(on_file)
        self.open_after.setEnabled(on_file)
        self.completeChanged.emit()

    def browse(self):
        fmt = self.wizard().format_page.fmt()
        label, ext, _help = FORMATS[fmt]
        path, _ = QFileDialog.getSaveFileName(self, "Exportar a", self.path.text(), f"{label} (*{ext})")
        if path:
            self.path.setText(path if path.lower().endswith(ext) else path + ext)

    def isComplete(self):
        return self.to_clipboard.isChecked() or bool(self.path.text().strip())


class ExportWizard(QWizard):
    def __init__(self, source, folder, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Exportar resultados")
        self.setWizardStyle(QWizard.ModernStyle)
        self.setOption(QWizard.NoBackButtonOnStartPage)
        self.resize(620, 520)
        for button, text in ((QWizard.NextButton, "Siguiente >"), (QWizard.BackButton, "< Atrás"),
                             (QWizard.FinishButton, "Exportar"), (QWizard.CancelButton, "Cancelar")):
            self.setButtonText(button, text)
        self.format_page = FormatPage()
        self.content_page = ContentPage(source)
        self.options_page = OptionsPage(source)
        self.destination_page = DestinationPage(source, folder)
        for page in (self.format_page, self.content_page, self.options_page, self.destination_page):
            self.addPage(page)

    def plan(self):
        fmt = self.format_page.fmt()
        dest = self.destination_page
        return ExportPlan(options=self.options_page.options(fmt), scope=self.content_page.scope(),
                          columns=self.content_page.checked_columns(), to_clipboard=dest.to_clipboard.isChecked(),
                          path=dest.path.text().strip(), open_after=dest.open_after.isChecked())
