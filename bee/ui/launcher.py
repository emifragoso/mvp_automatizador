from __future__ import annotations

import sys
from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt, QProcess
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QLabel, QPushButton, QLineEdit,
    QRadioButton, QButtonGroup, QVBoxLayout, QHBoxLayout, QGridLayout,
    QFileDialog, QMessageBox, QInputDialog
)

def _sanitize_filename(name: str) -> str:
    import re
    name = (name or "").strip()
    name = re.sub(r"[^a-zA-Z0-9_-]+", "_", name)
    return (name or "proyecto")[:60]

class Launcher(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("BEE")
        self.resize(820, 520)

        self.proc: Optional[QProcess] = None
        self.pending_recording_out: Optional[Path] = None
        self.pending_project_dir: Optional[Path] = None

        # --- UI elements (as mockup) ---
        title = QLabel("Bien venido a BEE")
        title.setAlignment(Qt.AlignCenter)
        title.setStyleSheet("font-size: 22px; font-weight: 600;")

        self.btn_open = QPushButton("Abrir Proyecto")
        self.btn_open.setFixedWidth(140)
        self.btn_open.clicked.connect(self.open_project)

        self.rb_new_project = QRadioButton("Nuevo Proyecto")
        self.rb_new_project.setChecked(True)

        self.project_name = QLineEdit()
        self.project_name.setPlaceholderText("Nombre proyecto")

        # Platform radios
        self.rb_web = QRadioButton("WEB")
        self.rb_mobile = QRadioButton("Mobile")
        self.rb_desktop = QRadioButton("DeskTop")
        self.rb_web.setChecked(True)

        self.platform_group = QButtonGroup(self)
        for rb in (self.rb_web, self.rb_mobile, self.rb_desktop):
            self.platform_group.addButton(rb)

        self.btn_start = QPushButton("Comenzar")
        self.btn_start.setFixedWidth(160)
        self.btn_start.clicked.connect(self.start)

        # Layout to resemble the image
        outer = QVBoxLayout()
        outer.addSpacing(30)
        outer.addWidget(title)
        outer.addSpacing(18)

        row_top = QHBoxLayout()
        row_top.addSpacing(40)
        row_top.addWidget(self.btn_open)
        row_top.addStretch(1)
        row_top.addWidget(self.rb_new_project)
        row_top.addSpacing(40)
        outer.addLayout(row_top)

        outer.addSpacing(22)

        row_name = QHBoxLayout()
        row_name.addSpacing(120)
        row_name.addWidget(self.project_name)
        row_name.addSpacing(120)
        outer.addLayout(row_name)

        outer.addSpacing(28)

        row_platform = QHBoxLayout()
        row_platform.addSpacing(150)
        row_platform.addWidget(self.rb_web)
        row_platform.addStretch(1)
        row_platform.addWidget(self.rb_mobile)
        row_platform.addStretch(1)
        row_platform.addWidget(self.rb_desktop)
        row_platform.addSpacing(150)
        outer.addLayout(row_platform)

        outer.addSpacing(30)

        row_start = QHBoxLayout()
        row_start.addStretch(1)
        row_start.addWidget(self.btn_start)
        row_start.addStretch(1)
        outer.addLayout(row_start)

        outer.addStretch(1)

        w = QWidget()
        w.setLayout(outer)
        self.setCentralWidget(w)

    # --- Behavior ---
    def _bee_root(self) -> Path:
        return Path(__file__).resolve().parents[2]  # .../BEE_MVP

    def _projects_root(self) -> Path:
        p = self._bee_root() / "proyectos"
        p.mkdir(parents=True, exist_ok=True)
        return p

    def open_project(self):
        folder = QFileDialog.getExistingDirectory(
            self,
            "Selecciona un proyecto",
            str(self._projects_root())
        )
        if not folder:
            return
        project_dir = Path(folder)

        # Try to auto-open latest recording (if any), otherwise open editor blank
        latest = None
        rec_dir = project_dir / "recordings"
        if rec_dir.exists():
            files = sorted(rec_dir.glob("*.json"), key=lambda x: x.stat().st_mtime, reverse=True)
            if files:
                latest = files[0]

        from .editor import MainWindow as EditorWindow
        editor = EditorWindow()
        editor.show()
        if latest:
            editor.load_recording_file(latest)
        else:
            # no recording: show message
            QMessageBox.information(self, "Proyecto abierto", "Proyecto abierto. No se encontró una grabación; usa File → Open recording JSON.")
        # keep reference
        self._child = editor

    def start(self):
        if not self.rb_new_project.isChecked():
            QMessageBox.information(self, "Nuevo proyecto", "Selecciona 'Nuevo Proyecto' para crear uno nuevo.")
            return

        name = self.project_name.text().strip()
        if not name:
            QMessageBox.warning(self, "Falta nombre", "Ingresa el nombre del proyecto.")
            return

        platform = "web" if self.rb_web.isChecked() else ("mobile" if self.rb_mobile.isChecked() else "desktop")

        bee_root = self._bee_root()
        project_dir = self._projects_root() / _sanitize_filename(name)
        project_dir.mkdir(parents=True, exist_ok=True)

        # scaffold if needed
        try:
            cfg = project_dir / "bee.json"
            if not cfg.exists():
                from ..generator.project_scaffold import scaffold
                engine = "selenium" if platform == "web" else "selenium"  # placeholder
                scaffold(project_dir, name=name, platform=platform, engine=engine)
        except Exception as e:
            QMessageBox.critical(self, "Error", f"No se pudo crear el proyecto:\n{e}")
            return

        # For web recording we need a URL; ask via dialog (screen stays like mockup)
        url = None
        if platform == "web":
            url, ok = QInputDialog.getText(self, "URL a probar", "Ingresa la URL (https://...):")
            if not ok:
                return
            url = (url or "").strip()
            if not url.startswith("http://") and not url.startswith("https://"):
                QMessageBox.warning(self, "URL inválida", "Ingresa una URL válida que inicie con http:// o https://")
                return

        if platform != "web":
            # Not implemented yet: just open editor
            from .editor import MainWindow as EditorWindow
            editor = EditorWindow()
            editor.show()
            QMessageBox.information(self, "Creado", "Proyecto creado. La grabación automática aún no está implementada para Mobile/Desktop.")
            self._child = editor
            return

        # Run recorder (close browser to stop)
        recordings = project_dir / "recordings"
        recordings.mkdir(parents=True, exist_ok=True)
        stamp = __import__("datetime").datetime.now().strftime("%Y%m%d_%H%M%S")
        out_path = recordings / f"{_sanitize_filename(name)}_{stamp}.json"

        self.pending_recording_out = out_path
        self.pending_project_dir = project_dir

        self.proc = QProcess(self)
        self.proc.setProgram(sys.executable)
        self.proc.setArguments(["-m", "bee.cli", "record", "--url", url, "--out", str(out_path)])
        self.proc.setWorkingDirectory(str(bee_root))
        self.proc.finished.connect(self._rec_finished)

        self.btn_start.setEnabled(False)
        self.statusBar().showMessage("Grabando... se abrirá el navegador. Para detener, cierra la ventana del navegador.")
        self.proc.start()

        if not self.proc.waitForStarted(3000):
            self.btn_start.setEnabled(True)
            QMessageBox.critical(self, "Error", "No se pudo iniciar el recorder. Verifica dependencias (selenium, chrome).")

    def _rec_finished(self, exit_code: int, _status):
        self.btn_start.setEnabled(True)
        out = self.pending_recording_out
        self.pending_recording_out = None

        if exit_code != 0 or not out or not out.exists():
            QMessageBox.warning(self, "Recorder", "La grabación terminó con error o no se generó el JSON.")
            return

        from .editor import MainWindow as EditorWindow
        editor = EditorWindow()
        editor.show()
        editor.load_recording_file(out)
        self._child = editor


def main():
    app = QApplication([])
    w = Launcher()
    w.show()
    app.exec()


if __name__ == "__main__":
    main()
