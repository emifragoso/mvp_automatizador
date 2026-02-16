from __future__ import annotations

import os
import sys
import time
import stat
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt, QProcess, QProcessEnvironment, Signal, QSize
from PySide6.QtGui import QFont, QPixmap, QIcon
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
    QFileDialog,
    QScrollArea,
)

from shiboken6 import isValid

from ..generator.project_scaffold import scaffold, ensure_project_dirs
from .editor import MainWindow as StepEditorWindow


def _tool_root() -> Path:
    # bee/ui/wizard.py -> bee/ui -> bee -> ROOT
    return Path(__file__).resolve().parents[2]


def _asset_path(filename: str) -> Path:
    """Ruta a assets embebidos en bee/ui/assets."""
    return _tool_root() / "bee" / "ui" / "assets" / filename


def _rmtree_force(path: Path, tries: int = 6, base_delay: float = 0.15) -> None:
    """Borra un directorio en Windows de forma más robusta (OneDrive/readonly/locks temporales)."""
    path = Path(path)

    def _onerror(func, p, exc_info):
        # Intentar quitar read-only y reintentar
        try:
            os.chmod(p, stat.S_IWRITE)
            func(p)
        except Exception:
            raise

    last_exc = None
    for i in range(max(1, tries)):
        try:
            shutil.rmtree(path, onerror=_onerror)
            return
        except PermissionError as e:
            last_exc = e
        except OSError as e:
            # WinError 5 = Access is denied
            if getattr(e, "winerror", None) == 5:
                last_exc = e
            else:
                raise
        # backoff incremental (útil con OneDrive/AV)
        time.sleep(base_delay * (i + 1))

    raise last_exc if last_exc else OSError(f"No se pudo eliminar: {path}")


def _sanitize_project(name: str) -> str:
    import re

    name = (name or "").strip()
    name = re.sub(r"[^a-zA-Z0-9_-]+", "_", name)
    return name[:60].strip("_") or "Proyecto"


@dataclass
class WizardState:
    project_name: str = ""
    platform: str = "web"
    url: str = ""
    browser: str = "chrome"


class ClickableCard(QFrame):
    """Tarjeta clickable con soporte de hover vía estilos Qt."""

    clicked = Signal()

    def __init__(self, *, width: int = 190, height: int = 160):
        super().__init__()
        self.setObjectName("actionCard")
        self.setFixedSize(width, height)
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover, True)
        self.setMouseTracking(True)

    def mouseReleaseEvent(self, event):
        try:
            if event.button() == Qt.LeftButton:
                self.clicked.emit()
        finally:
            super().mouseReleaseEvent(event)


class Wizard(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("BEE (MVP)")
        # Layout objetivo: 760x540 (resizable)
        self.resize(760, 540)
        self.setMinimumSize(760, 540)

        self.state = WizardState()
        self.proc: Optional[QProcess] = None
        self.run_proc: Optional[QProcess] = None
        self.gen_proc: Optional[QProcess] = None
        self._gen_out: str = ""
        self._gen_err: str = ""
        self._gen_project_dir: Optional[Path] = None
        self._gen_out_dir: Optional[Path] = None
        self._run_out: str = ""
        self._run_err: str = ""
        self._run_project_dir: Optional[Path] = None
        self._proc_out: str = ""
        self._proc_err: str = ""
        self._record_project_dir: Optional[Path] = None
        self._recording_path: Optional[Path] = None
        self._closing: bool = False
        self._last_recording: Optional[Path] = None
        self._editor: Optional[StepEditorWindow] = None

        # Root frame (borde exterior)
        outer = QFrame()
        outer.setObjectName("outerFrame")
        outer.setStyleSheet("QFrame#outerFrame { background: white; border: 2px solid #4ac1e0; }")
        self.setCentralWidget(outer)

        self.stack = QStackedWidget()
        outer_layout = QVBoxLayout(outer)
        outer_layout.setContentsMargins(0, 0, 0, 0)
        outer_layout.addWidget(self.stack)

        self.page_home = self._build_home()
        self.page_new_1 = self._build_new_project_page()
        self.page_new_2 = self._build_url_browser_page()


        self.page_projects = self._build_projects_page()
        self.stack.addWidget(self.page_home)
        self.stack.addWidget(self.page_new_1)
        self.stack.addWidget(self.page_new_2)

        self.stack.addWidget(self.page_projects)
        self.stack.setCurrentIndex(0)

    # ---------------- UI Pages ----------------
    def _top_bar(self, title: str = "", back_to_first: bool = False) -> QFrame:
        bar = QFrame()
        bar.setFixedHeight(46)
        bar.setStyleSheet("QFrame { background: white; border-bottom: 0px solid black; }")
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(18, 0, 18, 0)
        lay.setSpacing(10)

        if back_to_first:
            btn_home = QPushButton("← Inicio")
            btn_home.setFixedHeight(30)
            btn_home.setStyleSheet(
                "QPushButton { background: #7b868c; border: 0px; color: white; font-size: 12px; padding: 4px 12px; border-radius: 4px; }"
                "QPushButton:hover { background: #6d777c; }"
                "QPushButton:pressed { background: #616a6f; }"
            )
            # clicked(bool) => aceptar parámetro por compatibilidad
            btn_home.clicked.connect(self.go_first_page)
            lay.addWidget(btn_home)

        title_lab = QLabel(title)
        f = QFont()
        f.setPointSize(13)
        f.setBold(True)
        title_lab.setFont(f)
        title_lab.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        lay.addWidget(title_lab)
        lay.addStretch(1)
        return bar

    def go_first_page(self, checked: bool = False):
        """Regresa a la primera pantalla del wizard (Home)."""
        try:
            self.stack.setCurrentIndex(0)
        except Exception:
            pass

    def _build_home(self) -> QWidget:
        w = QWidget()
        w.setStyleSheet(
            """
            /* Home: sin bordes internos (solo el borde exterior del frame principal) */
            QLabel, QAbstractButton, QLineEdit {
                border: 0px;
                background: transparent;
            }

            QFrame#actionCard {
                background: #f2f2f2;
                border: 0px;
                border-radius: 8px;
            }
            QFrame#actionCard:hover {
                background: #eaeaea;
                /* hover sin borde azul */
                border: 0px;
            }
            QLabel#cardText {
                color: #000;
                background: transparent;
                border: 0px;
            }
            """
        )

        layout = QVBoxLayout(w)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(0)

        # --- Logo (arriba-izquierda) ---
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(0)

        logo = QLabel()
        logo.setStyleSheet("QLabel { background: transparent; border: 0px; }")
        try:
            p = _asset_path("logo_appwhere.png")
            if p.exists():
                px = QPixmap(str(p))
                if not px.isNull():
                    logo.setPixmap(px.scaledToWidth(220, Qt.SmoothTransformation))
        except Exception:
            pass
        logo.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        top.addWidget(logo, 0, Qt.AlignLeft | Qt.AlignTop)
        top.addStretch(1)
        layout.addLayout(top)

        # Espaciado para centrar contenido
        layout.addStretch(1)

        # --- Títulos centrados ---
        title1 = QLabel("Bienvenido")
        title1.setStyleSheet("QLabel { background: transparent; border: 0px; }")
        f1 = QFont("Verdana", 30)
        f1.setBold(True)
        title1.setFont(f1)
        title1.setAlignment(Qt.AlignHCenter)
        layout.addWidget(title1, 0, Qt.AlignHCenter)

        subtitle = QLabel("¿Qué deseas hacer?")
        subtitle.setStyleSheet("QLabel { background: transparent; border: 0px; }")
        f2 = QFont("Verdana", 18)
        f2.setBold(False)
        subtitle.setFont(f2)
        subtitle.setAlignment(Qt.AlignHCenter)
        layout.addSpacing(6)
        layout.addWidget(subtitle, 0, Qt.AlignHCenter)

        layout.addSpacing(34)

        def _make_card(text: str, icon_file: str, on_click) -> ClickableCard:
            card = ClickableCard(width=190, height=150)
            v = QVBoxLayout(card)
            v.setContentsMargins(18, 16, 18, 14)
            v.setSpacing(10)

            icon = QLabel()
            icon.setAlignment(Qt.AlignHCenter)
            icon.setStyleSheet("QLabel { background: transparent; border: 0px; }")
            try:
                ip = _asset_path(icon_file)
                if ip.exists():
                    px = QPixmap(str(ip))
                    if not px.isNull():
                        icon.setPixmap(px.scaled(76, 76, Qt.KeepAspectRatio, Qt.SmoothTransformation))
            except Exception:
                pass

            lab = QLabel(text)
            lab.setObjectName("cardText")
            lab.setStyleSheet("QLabel { background: transparent; border: 0px; }")
            lf = QFont("Verdana", 13)
            lf.setBold(True)
            lab.setFont(lf)
            lab.setAlignment(Qt.AlignHCenter)

            v.addStretch(1)
            v.addWidget(icon)
            v.addWidget(lab)
            v.addStretch(1)

            try:
                card.clicked.connect(on_click)
            except Exception:
                pass
            return card

        cards = QHBoxLayout()
        cards.setSpacing(54)
        cards.setAlignment(Qt.AlignHCenter)

        card_projects = _make_card("Mis Proyectos", "mis_proyectos.png", self.show_projects_page)
        card_new = _make_card("Nuevo Proyecto", "nuevo_proyecto.png", lambda: self.stack.setCurrentIndex(1))
        cards.addWidget(card_projects)
        cards.addWidget(card_new)

        layout.addLayout(cards)
        layout.addStretch(2)

        return w

    def _build_new_project_page(self) -> QWidget:
        w = QWidget()
        layout = QVBoxLayout(w)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        layout.addWidget(self._top_bar("Nuevo Proyecto", back_to_first=True))

        body = QWidget()
        body_l = QVBoxLayout(body)
        body_l.setContentsMargins(34, 28, 34, 28)
        body_l.setSpacing(22)

        self.project_name_edit = QLineEdit()
        self.project_name_edit.setPlaceholderText("Nombre proyecto")
        self.project_name_edit.setFixedHeight(44)
        self.project_name_edit.setStyleSheet(
            "QLineEdit { border: 2px solid black; padding-left: 10px; font-size: 16px; }"
        )
        body_l.addWidget(self.project_name_edit)

        # Platform radios
        plat_row = QHBoxLayout()
        plat_row.setSpacing(80)
        plat_row.setAlignment(Qt.AlignLeft)

        self.rb_web = QRadioButton("WEB")
        self.rb_mobile = QRadioButton("Mobile")
        self.rb_desktop = QRadioButton("DeskTop")
        self.rb_web.setChecked(True)

        for rb in (self.rb_web, self.rb_mobile, self.rb_desktop):
            rb.setStyleSheet("QRadioButton { font-size: 16px; }")
            plat_row.addWidget(rb)
        plat_row.addStretch(1)

        body_l.addLayout(plat_row)

        self.btn_next = QPushButton("Siguiente")
        self.btn_next.setFixedSize(160, 50)
        self.btn_next.setStyleSheet(
            "QPushButton { background: #4ac1e0; color: white; border: none; font-size: 16px; }"
            "QPushButton:hover { background: #39b4d4; }"
            "QPushButton:pressed { background: #2aa6c6; }"
            "QPushButton:focus { border: none; }"
        )
        self.btn_next.clicked.connect(self.go_to_url_page)

        btn_wrap = QWidget()
        btn_l = QHBoxLayout(btn_wrap)
        btn_l.setContentsMargins(0, 0, 0, 0)
        btn_l.addStretch(1)
        btn_l.addWidget(self.btn_next)
        btn_l.addStretch(1)

        body_l.addWidget(btn_wrap)
        body_l.addStretch(1)

        layout.addWidget(body)
        return w

    def _build_url_browser_page(self) -> QWidget:
        w = QWidget()
        layout = QVBoxLayout(w)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.header3 = self._top_bar("Nuevo Proyecto: Nombre del Proyecto", back_to_first=True)
        layout.addWidget(self.header3)

        body = QWidget()
        body_l = QVBoxLayout(body)
        body_l.setContentsMargins(34, 28, 34, 28)
        body_l.setSpacing(18)

        self.url_edit = QLineEdit()
        self.url_edit.setPlaceholderText("URL")
        self.url_edit.setFixedHeight(44)
        self.url_edit.setStyleSheet(
            "QLineEdit { border: 2px solid black; padding-left: 10px; font-size: 16px; }"
        )
        body_l.addWidget(self.url_edit)

        lab = QLabel("Seleccione navegador")
        lab.setStyleSheet("QLabel { font-size: 15px; }")
        body_l.addWidget(lab)

        browser_row = QHBoxLayout()
        browser_row.setSpacing(85)
        browser_row.setAlignment(Qt.AlignLeft)

        self.rb_chrome = QRadioButton("Chrome")
        self.rb_edge = QRadioButton("Edge")
        self.rb_firefox = QRadioButton("FireFox")
        self.rb_chrome.setChecked(True)

        for rb in (self.rb_chrome, self.rb_edge, self.rb_firefox):
            rb.setStyleSheet("QRadioButton { font-size: 16px; }")
            browser_row.addWidget(rb)
        browser_row.addStretch(1)
        body_l.addLayout(browser_row)

        self.status = QLabel("")
        self.status.setStyleSheet("QLabel { color: #333; font-size: 12px; }")
        body_l.addWidget(self.status)

        self.btn_start = QPushButton("Comenzar")
        self.btn_start.setFixedSize(160, 50)
        self.btn_start.setStyleSheet(
            "QPushButton { background: #4ac1e0; color: white; border: none; font-size: 16px; }"
            "QPushButton:hover { background: #39b4d4; }"
            "QPushButton:pressed { background: #2aa6c6; }"
            "QPushButton:focus { border: none; }"
        )
        self.btn_start.clicked.connect(self.start_recording)

        btn_wrap = QWidget()
        btn_l = QHBoxLayout(btn_wrap)
        btn_l.setContentsMargins(0, 0, 0, 0)
        btn_l.addStretch(1)
        btn_l.addWidget(self.btn_start)
        btn_l.addStretch(1)

        body_l.addWidget(btn_wrap)
        body_l.addStretch(1)

        layout.addWidget(body)
        return w


    # ---------------- Projects Dashboard ----------------
    def _projects_base_dir(self) -> Path:
        """Directorio base de proyectos.

        - Preferimos 'projects' (nuevo).
        - Si no existe y hay proyectos en 'proyectos' (legacy), usamos 'proyectos'.
        """
        root = _tool_root()
        new_dir = root / "projects"
        legacy_dir = root / "proyectos"
        try:
            if new_dir.exists():
                return new_dir
            if legacy_dir.exists() and any(legacy_dir.iterdir()):
                return legacy_dir
        except Exception:
            pass
        return new_dir

    def _project_roots(self) -> list[Path]:
        """Raíces donde buscar proyectos (nuevo + legacy)."""
        root = _tool_root()
        new_dir = root / "projects"
        legacy_dir = root / "proyectos"
        return [d for d in (new_dir, legacy_dir) if d.exists()]

    def _list_projects(self) -> list[Path]:
        projects: dict[str, Path] = {}
        for base in self._project_roots():
            try:
                for p in base.iterdir():
                    if p.is_dir() and not p.name.startswith("."):
                        projects[p.name] = p.resolve()
            except Exception:
                continue
        return sorted(projects.values(), key=lambda p: p.name.lower())

    def _latest_recording(self, project_dir: Path) -> Optional[Path]:
        """Devuelve el recording (.json) más reciente del proyecto.

        Busca en:
        - <project>/recordings
        - <project>/outputs/recordings
        - <project>/outputs
        - <project> (recording_*.json)
        y prioriza nombres que contengan 'record'/'recording'.
        """
        candidates: list[Path] = []

        search_dirs = [
            project_dir / "recordings",
            project_dir / "outputs" / "recordings",
            project_dir / "outputs",
        ]
        for d in search_dirs:
            try:
                if d.exists():
                    candidates.extend([p for p in d.glob("*.json") if p.is_file()])
            except Exception:
                pass

        try:
            candidates.extend([p for p in project_dir.glob("recording_*.json") if p.is_file()])
        except Exception:
            pass

        # Quita duplicados
        uniq = {}
        for p in candidates:
            try:
                uniq[str(p.resolve())] = p.resolve()
            except Exception:
                uniq[str(p)] = p
        candidates = list(uniq.values())

        if not candidates:
            return None

        def score(p: Path) -> tuple[int, float]:
            name = p.name.lower()
            is_rec = 1 if ("recording" in name or name.startswith("record_") or "record" in name) else 0
            try:
                mtime = p.stat().st_mtime
            except Exception:
                mtime = 0.0
            return (is_rec, mtime)

        return max(candidates, key=score)

    def show_projects_page(self, checked: bool = False, focus_project: Optional[str] = None):
        # Se usa desde botones; 'checked' existe por compatibilidad con señales Qt.
        try:
            self._refresh_projects_list(focus_project=focus_project)
        except Exception:
            pass
        try:
            idx = self.stack.indexOf(self.page_projects)
            if idx >= 0:
                self.stack.setCurrentIndex(idx)
        except Exception:
            pass

    def _build_projects_page(self) -> QWidget:
        w = QWidget()
        layout = QVBoxLayout(w)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        layout.addWidget(self._top_bar("Mi proyectos", back_to_first=True))

        header = QFrame()
        header.setFixedHeight(44)
        header.setStyleSheet("QFrame { background: white; border-top: 2px solid black; border-bottom: 2px solid black; }")
        h = QHBoxLayout(header)
        h.setContentsMargins(18, 0, 18, 0)

        lbl = QLabel("Nombre proyecto")
        lbl.setStyleSheet("QLabel { font-size: 13px; font-weight: 600; }")
        h.addWidget(lbl)
        h.addStretch(1)
        layout.addWidget(header)

        self.projects_status = QLabel("")
        self.projects_status.setStyleSheet("QLabel { font-size: 12px; padding: 6px 18px; }")
        layout.addWidget(self.projects_status)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)

        inner = QWidget()
        self.projects_list_layout = QVBoxLayout(inner)
        self.projects_list_layout.setContentsMargins(0, 0, 0, 0)
        self.projects_list_layout.setSpacing(0)

        scroll.setWidget(inner)
        layout.addWidget(scroll)

        return w

    def _clear_layout(self, lay: QVBoxLayout):
        while lay.count():
            item = lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()


    def _icon_action_btn(self, icon_filename: str, tooltip: str, *, width: int = 40, height: int = 32) -> QPushButton:
        """Botón cuadrado sin texto para acciones en lista (icon-only)."""
        btn = QPushButton()
        btn.setCursor(Qt.PointingHandCursor)
        btn.setToolTip(tooltip)
        icon_path = _asset_path(icon_filename)
        btn.setIcon(QIcon(str(icon_path)))
        btn.setIconSize(QSize(22, 22))
        btn.setFixedSize(width, height)
        btn.setStyleSheet(
            "QPushButton { background: transparent; border: none; padding: 2px; }"
            "QPushButton:hover { background: #e9e9e9; border-radius: 8px; }"
            "QPushButton:pressed { background: #d8d8d8; border-radius: 8px; }"
        )
        return btn

    def _refresh_projects_list(self, focus_project: Optional[str] = None):
        if not hasattr(self, "projects_list_layout"):
            return
        self._clear_layout(self.projects_list_layout)

        # Asegura existencia de raíz preferida para nuevos proyectos
        base = self._projects_base_dir()
        base.mkdir(parents=True, exist_ok=True)

        projects = self._list_projects()
        if not projects:
            empty = QLabel(f"No se encontraron proyectos en: {base}")
            empty.setStyleSheet("QLabel { padding: 18px; font-size: 13px; }")
            self.projects_list_layout.addWidget(empty)
            self.projects_list_layout.addStretch(1)
            return

        for p in projects:
            row = self._project_row(p, highlight=(focus_project == p.name))
            self.projects_list_layout.addWidget(row)

        self.projects_list_layout.addStretch(1)

    def _project_row(self, project_dir: Path, highlight: bool = False) -> QFrame:
        row = QFrame()
        row.setFixedHeight(52)
        bg = "#f5f5f5" if highlight else "white"
        row.setStyleSheet(
            f"QFrame {{ background: {bg}; border-bottom: 2px solid black; }}"
        )

        lay = QHBoxLayout(row)
        lay.setContentsMargins(18, 0, 18, 0)
        lay.setSpacing(14)

        name = QLabel(project_dir.name)
        name.setStyleSheet("QLabel { font-size: 13px; }")
        lay.addWidget(name)
        lay.addStretch(1)

        btn_del = self._icon_action_btn("btn_delete.png", "Eliminar")
        btn_del.clicked.connect(lambda _=False, p=project_dir: self._delete_project(p))
        lay.addWidget(btn_del)

        btn_edit = self._icon_action_btn("btn_edit.png", "Editar")
        btn_edit.clicked.connect(lambda _=False, p=project_dir: self._edit_project(p))
        lay.addWidget(btn_edit)

        btn_run = self._icon_action_btn("btn_Lanzar.png", "Lanzar prueba", width=44)
        btn_run.setIconSize(QSize(24, 24))
        btn_run.clicked.connect(lambda _=False, p=project_dir: self._run_project(p))
        lay.addWidget(btn_run)

        return row

    def _edit_project(self, project_dir: Path):
        try:
            ensure_project_dirs(project_dir)
        except Exception:
            pass
        rec = self._latest_recording(project_dir)
        self._open_editor(project_dir=project_dir, recording=rec)


    def _delete_project(self, project_dir: Path):
        """Elimina un proyecto (borra su carpeta) con confirmación."""
        # Evita borrar mientras se está ejecutando algo
        for proc in (self.proc, self.gen_proc, self.run_proc):
            try:
                if proc is not None and proc.state() == QProcess.Running:
                    QMessageBox.warning(
                        self,
                        "Eliminar proyecto",
                        "No se puede eliminar un proyecto mientras hay un proceso en ejecución. Detén la grabación/ejecución e intenta de nuevo.",
                    )
                    return
            except Exception:
                pass

        base = self._projects_base_dir().resolve()
        try:
            target = project_dir.resolve()
        except Exception:
            target = project_dir

        # Seguridad: solo permitir borrar dentro de projects/proyectos
        allowed = False
        try:
            allowed = target.is_relative_to(base)  # py3.9+
        except Exception:
            allowed = str(target).lower().startswith(str(base).lower())

        if not allowed:
            QMessageBox.critical(self, "Eliminar proyecto", f"Ruta no permitida para borrar:\n{target}")
            return

        msg = (
            f"¿Eliminar el proyecto '{project_dir.name}'?\n\n"
            "Esta acción borrará permanentemente la carpeta y todo su contenido:\n"
            f"{target}"
        )
        resp = QMessageBox.question(self, "Eliminar proyecto", msg, QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if resp != QMessageBox.Yes:
            return

        try:
            _rmtree_force(target)
        except Exception as e:
            QMessageBox.critical(self, "Eliminar proyecto", f"No se pudo eliminar el proyecto.\n\nError: {e}")
            return

        try:
            self.projects_status.setText(f"Proyecto eliminado: {project_dir.name}")
        except Exception:
            pass

        self._refresh_projects_list()

    def _find_runnable_script(self, project_dir: Path) -> Optional[Path]:
        """Intenta localizar el script generado por la grabación/generador."""
        preferred_dirs = [
            project_dir / "generated",
            project_dir / "scripts",
            project_dir / "tests",
            project_dir / "outputs" / "generated",
            project_dir / "outputs" / "scripts",
            project_dir / "outputs" / "tests",
            project_dir / "outputs",
        ]

        def pick_best(files: list[Path]) -> Optional[Path]:
            if not files:
                return None
            # Prioriza nombres comunes
            for key in ("run", "test", "case", "main"):
                hits = [f for f in files if key in f.stem.lower()]
                if hits:
                    return max(hits, key=lambda p: p.stat().st_mtime)
            return max(files, key=lambda p: p.stat().st_mtime)

        for d in preferred_dirs:
            if d.exists():
                py_files = [p for p in d.glob("*.py") if p.is_file() and not any(k in p.stem.lower() for k in ("recorded_xpaths", "selectors", "selector"))]
                best = pick_best(py_files)
                if best:
                    return best

        # Último recurso: busca en raíz del proyecto archivos *.py que parezcan ejecutables.
        root_candidates = []
        for p in project_dir.glob("*.py"):
            if p.is_file() and p.name.lower() not in ("__init__.py",) and not any(k in p.stem.lower() for k in ("recorded_xpaths", "selectors", "selector")):
                root_candidates.append(p)
        return pick_best(root_candidates)


    def _parse_generate_output(self, text: str):
        """Extrae rutas escritas por `bee generate` (feature y selector map) desde stdout/stderr."""
        if not text:
            return None, None
        # Ejemplos:
        #   Wrote feature: C:\...\outputs\generated\features\recorded.feature
        #   Wrote selector map: C:\...\outputs\generated\bee_selectors.json
        feat = None
        sel = None

        m = re.search(r"Wrote\s+feature:\s*(.+?\.feature)\s*$", text, flags=re.IGNORECASE | re.MULTILINE)
        if m:
            try:
                p = Path(m.group(1).strip().strip('"'))
                if p.exists():
                    feat = p
            except Exception:
                pass

        m = re.search(r"Wrote\s+selector\s+map:\s*(.+?\.json)\s*$", text, flags=re.IGNORECASE | re.MULTILINE)
        if m:
            try:
                p = Path(m.group(1).strip().strip('"'))
                if p.exists():
                    sel = p
            except Exception:
                pass

        return feat, sel

    def _find_generated_feature(self, project_dir: Path, hint_dir: Optional[Path] = None) -> Optional[Path]:
        """Busca el .feature más reciente generado para el proyecto."""
        candidates: list[Path] = []

        search_dirs = []
        if hint_dir:
            search_dirs.append(hint_dir)
        search_dirs += [
            project_dir / "outputs" / "generated",
            project_dir / "generated",
            project_dir / "outputs",
        ]

        for base in search_dirs:
            if not base.exists():
                continue
            # Caso típico: <out_dir>/features/*.feature
            for p in base.rglob("*.feature"):
                if p.is_file():
                    candidates.append(p)

        if not candidates:
            return None
        return max(candidates, key=lambda p: p.stat().st_mtime)

    def _find_selector_map(self, project_dir: Path, hint_dir: Optional[Path] = None) -> Optional[Path]:
        """Busca bee_selectors.json (o similar) más reciente."""
        candidates: list[Path] = []

        search_dirs = []
        if hint_dir:
            search_dirs.append(hint_dir)
        search_dirs += [
            project_dir / "outputs" / "generated",
            project_dir / "generated",
            project_dir / "outputs",
        ]

        for base in search_dirs:
            if not base.exists():
                continue
            # Nombre esperado
            p = base / "bee_selectors.json"
            if p.exists() and p.is_file():
                candidates.append(p)
            # Fallback: cualquier json que parezca selectors
            for j in base.rglob("*.json"):
                name = j.name.lower()
                if "selector" in name and j.is_file():
                    candidates.append(j)

        if not candidates:
            return None
        return max(candidates, key=lambda p: p.stat().st_mtime)

    def _ensure_behave_scaffold(self, base_dir: Path):
        """Crea `features/steps` y step-defs mínimos para ejecutar el `.feature` generado.

        Behave requiere `features/steps/` junto al `.feature`. El generador de Bee (MVP) genera
        `features/recorded.feature` y `bee_selectors.json`, pero no crea step definitions.
        """
        try:
            features_dir = base_dir / "features"
            steps_dir = features_dir / "steps"
            steps_dir.mkdir(parents=True, exist_ok=True)

            env_py = features_dir / "environment.py"
            steps_py = steps_dir / "bee_steps.py"

            env_code = r'''# Auto-generated by bee.ui.wizard (MVP)
import os
import time
import json
import logging
import subprocess
import threading
import faulthandler
from pathlib import Path

from selenium import webdriver
from selenium.webdriver.chrome.options import Options as ChromeOptions
from selenium.webdriver.chrome.service import Service as ChromeService
from selenium.webdriver.edge.options import Options as EdgeOptions
from selenium.webdriver.edge.service import Service as EdgeService
from selenium.webdriver.firefox.options import Options as FirefoxOptions
from selenium.webdriver.firefox.service import Service as FirefoxService


def _is_true(name: str, default: bool = False) -> bool:
    v = os.environ.get(name)
    if v is None:
        return default
    return str(v).strip().lower() in ("1", "true", "yes", "y", "on")


def _outputs_root() -> Path:
    """
    Siempre escribe artefactos en:
      <BEE_PROJECT_DIR>/outputs
    Si no existe BEE_PROJECT_DIR, usa BEE_OUT_DIR.
    """
    project_dir = (os.environ.get("BEE_PROJECT_DIR") or "").strip()
    out_dir = (os.environ.get("BEE_OUT_DIR") or "").strip()

    if project_dir:
        return (Path(project_dir).resolve() / "outputs")
    if out_dir:
        return Path(out_dir).resolve()
    return (Path.cwd() / "outputs").resolve()


def _resolve_outputs():
    out_dir = _outputs_root()

    logs_dir = out_dir / "logs"
    evid_dir = out_dir / "evidences"
    report_dir = out_dir / "report"
    report_archive_dir = out_dir / "report" / "archive"

    for d in (out_dir, logs_dir, evid_dir, report_dir, report_archive_dir):
        d.mkdir(parents=True, exist_ok=True)

    return out_dir, logs_dir, evid_dir, report_dir, report_archive_dir


def _setup_logger(logs_dir: Path):
    # Respeta BEE_RUN_ID y BEE_LOG_PATH si vienen del launcher
    run_id = (os.environ.get("BEE_RUN_ID") or "").strip() or time.strftime("%Y%m%d_%H%M%S")
    log_path_env = (os.environ.get("BEE_LOG_PATH") or "").strip()
    log_path = Path(log_path_env).resolve() if log_path_env else (logs_dir / f"run_{run_id}.log")

    logger = logging.getLogger("bee")
    logger.setLevel(logging.INFO)
    logger.handlers[:] = []

    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")

    fh = logging.FileHandler(log_path, encoding="utf-8")
    fh.setFormatter(fmt)
    logger.addHandler(fh)

    sh = logging.StreamHandler()
    sh.setFormatter(fmt)
    logger.addHandler(sh)

    return logger, log_path, run_id


def _driver_from_env(browser: str):
    """Usa un driver local si el usuario lo especifica explícitamente.

    Prioridad:
      1) BEE_DRIVER_PATH
      2) BEE_CHROMEDRIVER / BEE_EDGEDRIVER / BEE_GECKODRIVER según navegador
    Si no hay ruta explícita, regresa None -> Selenium Manager resolverá el driver compatible.
    """
    b = (browser or "chrome").strip().lower()

    p = (os.environ.get("BEE_DRIVER_PATH") or "").strip()
    if p:
        return p

    if b in ("edge", "msedge"):
        p = (os.environ.get("BEE_EDGEDRIVER") or "").strip()
        return p or None

    if b in ("firefox", "ff"):
        p = (os.environ.get("BEE_GECKODRIVER") or "").strip()
        return p or None

    # default chrome
    p = (os.environ.get("BEE_CHROMEDRIVER") or "").strip()
    return p or None


def _build_driver(logs_dir: Path, run_id: str):
    browser = (os.environ.get("BEE_BROWSER") or "chrome").lower()
    headless = _is_true("BEE_HEADLESS", default=False)

    # close browser by default
    detach = _is_true("BEE_DETACH", default=False)

    # driver log (muy útil cuando el proceso 'crashea' después de un click)
    try:
        driver_log = (logs_dir / f"{browser}driver_{run_id}.log").resolve()
        os.environ["BEE_DRIVER_LOG"] = str(driver_log)
    except Exception:
        driver_log = None

    def _service_log():
        # Selenium Service acepta path str en log_output
        try:
            return str(driver_log) if driver_log else subprocess.DEVNULL
        except Exception:
            return subprocess.DEVNULL

    common_args = [
        "--disable-gpu",
        "--disable-extensions",
        "--disable-dev-shm-usage",
        "--no-sandbox",
    ]

    logger = logging.getLogger("bee")
    driver_path = _driver_from_env(browser)
    if driver_path:
        os.environ["BEE_DRIVER_BIN"] = str(driver_path)
    else:
        # Selenium Manager (Selenium 4.6+) resolverá automáticamente el driver compatible.
        try:
            logger.info("Using Selenium Manager for %s (auto driver)", browser)
        except Exception:
            pass
        os.environ["BEE_DRIVER_BIN"] = "<selenium-manager>"

    if browser in ("edge", "msedge"):
        opts = EdgeOptions()
        try:
            pls = (os.environ.get("BEE_PAGELOAD_STRATEGY") or "eager").strip().lower()
            if pls in ("eager", "normal", "none"):
                opts.page_load_strategy = pls
        except Exception:
            pass



        if headless:
            opts.add_argument("--headless=new")
        for a in common_args:
            try:
                opts.add_argument(a)
            except Exception:
                pass
        # silence logs
        try:
            opts.add_argument("--log-level=3")
            opts.add_experimental_option("excludeSwitches", ["enable-logging"])
        except Exception:
            pass
        if detach:
            try:
                opts.add_experimental_option("detach", True)
            except Exception:
                pass
        if not driver_path:
            # Selenium Manager (sin driver explícito)
            return webdriver.Edge(options=opts)
        try:
            service = EdgeService(executable_path=driver_path, log_output=_service_log())
        except TypeError:
            service = EdgeService(executable_path=driver_path)
        return webdriver.Edge(service=service, options=opts)

    if browser in ("firefox", "ff"):
        opts = FirefoxOptions()

        try:
            pls = (os.environ.get("BEE_PAGELOAD_STRATEGY") or "eager").strip().lower()
            if pls in ("eager", "normal", "none"):
                opts.page_load_strategy = pls
        except Exception:
            pass
        if headless:
            opts.add_argument("-headless")
        if not driver_path:
            return webdriver.Firefox(options=opts)
        try:
            service = FirefoxService(executable_path=driver_path, log_output=_service_log())
        except TypeError:
            service = FirefoxService(executable_path=driver_path)
        return webdriver.Firefox(service=service, options=opts)

    # default: chrome
    opts = ChromeOptions()
    try:
        pls = (os.environ.get("BEE_PAGELOAD_STRATEGY") or "eager").strip().lower()
        if pls in ("eager", "normal", "none"):
            opts.page_load_strategy = pls
    except Exception:
        pass



    if headless:
        opts.add_argument("--headless=new")
    for a in common_args:
        try:
            opts.add_argument(a)
        except Exception:
            pass
    try:
        opts.add_argument("--log-level=3")
        opts.add_experimental_option("excludeSwitches", ["enable-logging"])
    except Exception:
        pass
    if detach:
        try:
            opts.add_experimental_option("detach", True)
        except Exception:
            pass
    if not driver_path:
        return webdriver.Chrome(options=opts)
    try:
        service = ChromeService(executable_path=driver_path, log_output=_service_log())
    except TypeError:
        service = ChromeService(executable_path=driver_path)
    return webdriver.Chrome(service=service, options=opts)


def before_all(context):
    out_dir, logs_dir, evid_dir, report_dir, report_archive_dir = _resolve_outputs()
    logger, log_path, run_id = _setup_logger(logs_dir)

    context.bee_out_dir = out_dir
    context.bee_logs_dir = logs_dir
    context.bee_evid_dir = evid_dir
    context.bee_report_dir = report_dir
    context.bee_report_archive_dir = report_archive_dir
    context.bee_logger = logger
    context.bee_log_path = str(log_path)
    context.bee_run_id = run_id
    context.bee_actions = []
    context.bee_started_at = time.time()

    logger.info("BEE run_id=%s", run_id)
    logger.info("project=%s", os.environ.get("BEE_PROJECT_DIR", ""))
    logger.info("outputs=%s", str(out_dir))
    logger.info("log=%s", str(log_path))

    # Load selector map produced by `bee generate`
    selectors_path = (os.environ.get("BEE_SELECTORS_PATH") or "").strip()
    if not selectors_path:
        try:
            generated_dir = Path(__file__).resolve().parents[1]  # features/
            selectors_path = str(generated_dir.parent / "bee_selectors.json")
            os.environ["BEE_SELECTORS_PATH"] = selectors_path
        except Exception:
            selectors_path = ""

    try:
        if selectors_path:
            context.bee_selectors = json.loads(Path(selectors_path).read_text(encoding="utf-8")) or {}
        else:
            context.bee_selectors = {}
    except Exception:
        context.bee_selectors = {}

    logger.info("selectors=%s", selectors_path or "<none>")

    # Dump tracebacks on hard crashes (si el proceso muere abruptamente)
    try:
        fh_path = (logs_dir / f"faulthandler_{run_id}.log").resolve()
        faulthandler.enable(open(fh_path, "w", encoding="utf-8", errors="replace"))
        logger.info("faulthandler=%s", str(fh_path))
    except Exception:
        pass

    # Build driver
    try:
        context.driver = _build_driver(logs_dir, run_id)
    except Exception as e:
        try:
            logger.exception(f"Driver init error: {e}")
        except Exception:
            pass
        raise

    # Timeouts: keep navigation/script waits bounded (prevents long stalls)
    try:
        context.driver.set_page_load_timeout(int(os.getenv("BEE_PAGELOAD_TIMEOUT", "35")))
    except Exception:
        pass
    try:
        context.driver.set_script_timeout(int(os.getenv("BEE_SCRIPT_TIMEOUT", "35")))
    except Exception:
        pass

    try:
        logger.info("driver_log=%s", os.environ.get("BEE_DRIVER_LOG",""))
    except Exception:
        pass
    try:
        logger.info("driver_bin=%s", os.environ.get("BEE_DRIVER_BIN",""))
    except Exception:
        pass
    try:
        context.driver.maximize_window()
    except Exception:
        pass
    try:
        context.driver.implicitly_wait(0)  # avoid implicit waits (keeps replay fast)
    except Exception:
        pass


def _write_html_report(context):
    actions = getattr(context, "bee_actions", []) or []
    out_root = _outputs_root()
    report_dir = Path(getattr(context, "bee_report_dir", out_root / "report"))
    archive_dir = Path(getattr(context, "bee_report_archive_dir", out_root / "report" / "archive"))
    report_dir.mkdir(parents=True, exist_ok=True)
    archive_dir.mkdir(parents=True, exist_ok=True)

    run_id = getattr(context, "bee_run_id", time.strftime("%Y%m%d_%H%M%S"))
    started = getattr(context, "bee_started_at", None)
    dur = (time.time() - started) if started else 0.0

    def esc(s: str) -> str:
        return (s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    def build_rows(prefix: str):
        rows = []
        for a in actions:
            idx = a.get("idx", "")
            action = esc(a.get("action", ""))
            name = esc(a.get("name", ""))
            status = esc(a.get("status", ""))
            shot = a.get("screenshot") or ""
            err = esc(a.get("error", ""))
            if shot:
                shot_link = f'<a href="{prefix}{esc(shot)}" target="_blank">screenshot</a>'
            else:
                shot_link = ""
            rows.append(f"<tr><td>{idx}</td><td>{action}</td><td>{name}</td><td>{status}</td><td>{shot_link}</td><td>{err}</td></tr>")
        return rows

    def build_html(prefix: str) -> str:
        rows = build_rows(prefix)
        return f"""<!doctype html>
<html><head><meta charset="utf-8"/>
<title>BEE report {esc(str(run_id))}</title>
<style>
body{{font-family:Arial, sans-serif; margin:18px}}
table{{border-collapse:collapse; width:100%}}
th,td{{border:1px solid #ddd; padding:6px; font-size:13px; vertical-align:top}}
th{{background:#f3f3f3}}
.bad{{color:#b00020; font-weight:700}}
.ok{{color:#0a7a28; font-weight:700}}
</style>
</head>
<body>
<h2>BEE report {esc(str(run_id))}</h2>
<p><b>Duration:</b> {dur:.2f}s</p>
<p><b>Outputs:</b> {esc(str(getattr(context,"bee_out_dir","")))}<br/>
<b>Log:</b> {esc(str(getattr(context,"bee_log_path","")))}</p>
<table>
<thead><tr><th>#</th><th>action</th><th>name</th><th>status</th><th>evidence</th><th>error</th></tr></thead>
<tbody>
{''.join(rows)}
</tbody>
</table>
</body></html>
"""

    # Latest report lives in outputs/report -> go up 1 level to outputs/
    (report_dir / "index.html").write_text(build_html("../"), encoding="utf-8")
    # Archive report lives in outputs/report/archive -> go up 2 levels to outputs/
    (archive_dir / f"report_{run_id}.html").write_text(build_html("../../"), encoding="utf-8")

    summary = {
        "run_id": run_id,
        "duration_s": dur,
        "outputs_dir": str(getattr(context, "bee_out_dir", "")),
        "log_path": str(getattr(context, "bee_log_path", "")),
        "actions": actions,
    }
    (report_dir / "summary_latest.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    (archive_dir / f"summary_{run_id}.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")


def after_all(context):
    logger = getattr(context, "bee_logger", None)
    if logger:
        logger.info("run finished. writing report...")

    try:
        _write_html_report(context)
    except Exception as e:
        if logger:
            logger.exception("report error: %s", e)

    # Close browser
    failed = bool(getattr(context, "bee_failed", False))
    keep_on_fail = _is_true("BEE_KEEP_BROWSER_OPEN_ON_FAIL", default=True)
    if failed and keep_on_fail:
        # Give time to visually inspect the failure point
        try:
            time.sleep(int(os.getenv("BEE_FAIL_PAUSE_SECONDS", "20")))
        except Exception:
            pass
    else:
        auto_quit = _is_true("BEE_AUTO_QUIT", default=True)
        if auto_quit:
            try:
                context.driver.quit()
            except Exception:
                pass

    # Close log handlers
    try:
        logger = getattr(context, "bee_logger", None)
        if logger:
            handlers = list(logger.handlers)
            for h in handlers:
                try:
                    h.flush()
                    h.close()
                except Exception:
                    pass
                try:
                    logger.removeHandler(h)
                except Exception:
                    pass
    except Exception:
        pass
'''

            steps_code = r'''# Auto-generated by bee.ui.wizard (MVP)
# Replay runner for Bee recordings (JSON) with evidence + logs + simple report support.

import json
import os
import re
import time
from pathlib import Path

from behave import when
from selenium.webdriver.common.by import By
from selenium.webdriver.common.action_chains import ActionChains
from selenium.webdriver.support.ui import WebDriverWait, Select
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import TimeoutException, ElementClickInterceptedException, StaleElementReferenceException, WebDriverException, NoSuchWindowException, InvalidSessionIdException


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (s or "").lower())


def _safe_fs(s: str, max_len: int = 60) -> str:
    s = re.sub(r"[^a-zA-Z0-9._-]+", "_", (s or "").strip())
    s = s.strip("._-")
    if not s:
        s = "step"
    return s[:max_len]


def _outputs_root(context) -> Path:
    out = getattr(context, "bee_out_dir", None)
    if out:
        return Path(out)
    out_dir = (os.environ.get("BEE_OUT_DIR") or "").strip()
    if out_dir:
        return Path(out_dir)
    proj = (os.environ.get("BEE_PROJECT_DIR") or "").strip()
    if proj:
        return Path(proj) / "outputs"
    return Path.cwd() / "outputs"


def _log(context, msg: str):
    logger = getattr(context, "bee_logger", None)
    if logger:
        logger.info(msg)
        return
    # fallback: append to log file if exists
    lp = (os.environ.get("BEE_LOG_PATH") or getattr(context, "bee_log_path", "") or "").strip()
    if lp:
        try:
            Path(lp).parent.mkdir(parents=True, exist_ok=True)
            with open(lp, "a", encoding="utf-8") as f:
                f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} [INFO] {msg}\n")
        except Exception:
            pass


def _recording_path() -> Path:
    p = (os.environ.get("BEE_RECORDING_PATH") or "").strip()
    if not p:
        raise RuntimeError("BEE_RECORDING_PATH no está definido (debe apuntar al recording_*.json).")
    path = Path(p)
    if not path.exists():
        raise RuntimeError(f"No existe el recording: {path}")
    return path


def _load_recording_steps() -> list:
    data = json.loads(_recording_path().read_text(encoding="utf-8"))

    steps = None

    # A) list of steps
    if isinstance(data, list):
        steps = data

    # B) dict with steps
    elif isinstance(data, dict) and isinstance(data.get("steps"), list):
        steps = data["steps"]

    # C) dict with iterations (list of list)
    elif isinstance(data, dict) and isinstance(data.get("iterations"), list):
        flat = []
        for it in data["iterations"]:
            if isinstance(it, list):
                flat.extend(it)
        steps = flat

    else:
        raise RuntimeError("Formato de recording JSON no soportado (se esperaba list, {'steps':[...]}, o {'iterations':[[...],...]})")

    # Optional: load editable XPath overrides generated during recording.
    # File: <project>/outputs/generated/recorded_xpaths.json
    try:
        rp = _recording_path()
        project_dir = None
        if rp.parent.name.lower() == "recordings":
            project_dir = rp.parent.parent
        else:
            for parent in rp.parents:
                if (parent / "outputs").exists():
                    project_dir = parent
                    break
        if project_dir is None:
            project_dir = rp.parent

        xf = project_dir / "outputs" / "generated" / "recorded_xpaths.json"
        if xf.exists():
            xdata = json.loads(xf.read_text(encoding="utf-8"))
            items = None
            if isinstance(xdata, dict) and isinstance(xdata.get("steps"), list):
                items = xdata["steps"]
            elif isinstance(xdata, list):
                items = xdata
            if items:
                overrides = {}
                for it in items:
                    try:
                        idx = int(it.get("idx", 0))
                    except Exception:
                        idx = 0
                    xp = (it.get("xpath") or "").strip()
                    if idx and xp:
                        overrides[idx] = xp

                if overrides:
                    for i, st in enumerate(steps, start=1):
                        xp = overrides.get(i)
                        if xp:
                            st["xpath_override"] = xp
    except Exception:
        pass

    return steps
def wait_dom_ready(driver, timeout=12, stable_ms: int = 600):
    """Wait until the page is stable enough to interact.

    We avoid unbounded waits (SPAs can keep loading in background forever).
    Conditions (bounded by `timeout`):
    - document.readyState in ('interactive', 'complete')
    - body exists
    - body scrollHeight stable for ~stable_ms
    """
    try:
        timeout = float(timeout)
    except Exception:
        timeout = 12.0
    try:
        stable_ms = int(stable_ms)
    except Exception:
        stable_ms = 600

    end = time.time() + max(0.1, timeout)
    last_h = None
    stable_for_ms = 0

    while time.time() < end:
        try:
            state = driver.execute_script("return document.readyState")
            if state not in ("interactive", "complete"):
                stable_for_ms = 0
                time.sleep(0.10)
                continue

            has_body = driver.execute_script("return !!document.body && document.body.children.length > 0")
            h = driver.execute_script("return document.body ? document.body.scrollHeight : 0")

            if has_body and (last_h == h):
                stable_for_ms += 100
                if stable_for_ms >= stable_ms:
                    return
            else:
                stable_for_ms = 0
                last_h = h

            time.sleep(0.10)
        except Exception:
            # During navigation, execute_script can fail briefly.
            stable_for_ms = 0
            time.sleep(0.10)

    raise TimeoutException(f"DOM not ready/stable after {timeout}s")


def _wait_ready(driver, timeout=15):
    # Backward compatible alias
    return wait_dom_ready(driver, timeout=timeout, stable_ms=int(os.getenv("BEE_DOM_STABLE_MS", "600")))


def _wait_overlays_gone(driver, max_wait: float = 4.0):
    try:
        driver.implicitly_wait(0)
    except Exception:
        pass
    """Best-effort: wait for common overlays/backdrops/spinners to disappear.

    This prevents the classic *ElementClickInterceptedException* where the target
    is present/visible but covered by a loading backdrop.
    """
    try:
        max_wait = float(max_wait)
    except Exception:
        max_wait = 4.0
    if max_wait <= 0:
        return

    overlay_css = [
        ".cdk-overlay-backdrop.cdk-overlay-backdrop-showing",
        ".cdk-overlay-container .cdk-overlay-backdrop",
        ".MuiBackdrop-root",
        ".MuiCircularProgress-root",
        "[aria-busy='true']",
        "[data-testid*='loading']",
        ".spinner",
        ".loading",
        ".overlay",
        ".backdrop",
    ]

    end = time.time() + max_wait
    while time.time() < end:
        try:
            any_visible = False
            for sel in overlay_css:
                for e in driver.find_elements(By.CSS_SELECTOR, sel):
                    try:
                        if e.is_displayed():
                            any_visible = True
                            break
                    except Exception:
                        continue
                if any_visible:
                    break
            if not any_visible:
                return
        except Exception:
            return
        time.sleep(0.2)


def _locators_from_json_step(st: dict):
    locs = []

    # If user edited recorded_xpaths.json, use that XPath first.
    xo = (st.get("xpath_override") or "").strip()
    if xo:
        locs.append((By.XPATH, xo))

    def add_sel(sel):
        if not sel:
            return
        kind = (sel.get("kind") or "").lower()
        val = sel.get("value")
        if not val:
            return
        if kind == "css":
            locs.append((By.CSS_SELECTOR, val))
        elif kind == "xpath":
            locs.append((By.XPATH, val))

    add_sel(st.get("primary"))
    for fb in (st.get("fallbacks") or []):
        add_sel(fb)

    # --- Checkbox-friendly locator expansions (fixes normalize-space(.) on <input/>) ---
    try:
        meta = st.get("meta") or {}
        tag_meta = (meta.get("tag") or "").strip().lower()
        nm0 = st.get("name") or ""
        nm = " ".join(str(nm0).split()).strip()

        def _xpath_lit(s: str) -> str:
            if s is None:
                return '""'
            s = str(s)
            if '"' not in s:
                return f'"{s}"'
            if "'" not in s:
                return f"'{s}'"
            parts = []
            for part in s.split('"'):
                if part:
                    parts.append(f'"{part}"')
                parts.append("'\"'")
            if parts and parts[-1] == "'\"'":
                parts = parts[:-1]
            return "concat(" + ", ".join(parts) + ")"

        def _strip_text_preds(xp: str) -> str:
            s = xp or ""
            # remove: ... and normalize-space(.)='text'
            s = re.sub(r"\s+and\s+normalize-space\(\.\)\s*=\s*(\"[^\"]*\"|'[^']*')", "", s)
            # remove: ... and contains(normalize-space(.), 'text')
            s = re.sub(r"\s+and\s+contains\(\s*normalize-space\(\.\)\s*,\s*(\"[^\"]*\"|'[^']*')\s*\)", "", s)
            # remove: normalize-space(.)='text' and ...
            s = re.sub(r"normalize-space\(\.\)\s*=\s*(\"[^\"]*\"|'[^']*')\s*and\s+", "", s)
            # remove: contains(normalize-space(.), 'text') and ...
            s = re.sub(r"contains\(\s*normalize-space\(\.\)\s*,\s*(\"[^\"]*\"|'[^']*')\s*\)\s*and\s+", "", s)
            return s.strip()

        def _ci_contains(expr: str, needle: str) -> str:
            n = " ".join(str(needle or "").split()).strip().lower()
            # basic ASCII case-insensitive contains (fast enough for small counts)
            return f"contains(translate({expr}, 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), {_xpath_lit(n)})"

        locs_snapshot = list(locs)
        for by, v in locs_snapshot:
            if by != By.XPATH or not v:
                continue
            low = (v or "").lower()
            looks_checkbox = ("checkbox" in low) or ("type='checkbox'" in low) or ('type="checkbox"' in low) or ("checkbox-input" in low)

            # Recorder bug: input/checkbox selectors should not include text predicates
            if ("normalize-space" in low) and (tag_meta == "input" or looks_checkbox):
                v2 = _strip_text_preds(v)
                if v2 and v2 != v:
                    locs.append((By.XPATH, v2))

            # data-testid -> add CSS equivalent
            m = re.search(r'@data-testid\s*=\s*["\']([^"\']+)["\']', v)
            if m:
                dt = (m.group(1) or "").strip()
                if dt:
                    locs.append((By.CSS_SELECTOR, f'[data-testid="{dt}"]'))

                    # Special: checkbox by data-testid + label text
                    if nm and (looks_checkbox or "checkbox" in dt):
                        lit = _xpath_lit(nm)
                        # try label/role targets (often the real clickable element)
                        locs.append((By.XPATH, f'//label[{_ci_contains("normalize-space(.)", nm)}]//input[@type="checkbox" or @data-testid={_xpath_lit(dt)}]'))
                        locs.append((By.XPATH, f'//label[{_ci_contains("normalize-space(.)", nm)}]//*[@data-testid={_xpath_lit(dt)}]'))
                        locs.append((By.XPATH, f'//*[@role="checkbox" and {_ci_contains("normalize-space(.)", nm)}]'))
                        locs.append((By.XPATH, f'//label[{_ci_contains("normalize-space(.)", nm)}]'))
                        # Extra: try id/name/value/aria-label using step name (common for terms/privacy checkboxes)
                        try:
                            nm_lit = _xpath_lit(nm)
                            dt_lit = _xpath_lit(dt)
                            locs.append((By.XPATH, f'//input[(@type="checkbox" or @type="radio") and (@id={nm_lit} or @name={nm_lit} or @value={nm_lit} or @aria-label={nm_lit})]'))
                            locs.append((By.XPATH, f'//*[@data-testid={dt_lit} and (@id={nm_lit} or @name={nm_lit} or @value={nm_lit} or @aria-label={nm_lit})]'))
                            locs.append((By.XPATH, f'//label[@for={nm_lit}]'))
                            locs.append((By.XPATH, f'//label[@for={nm_lit}]//*[@data-testid={dt_lit}]'))
                            locs.append((By.XPATH, f'//*[@data-testid={dt_lit}]/ancestor::label[1]'))
                            locs.append((By.XPATH, f'//*[@data-testid={dt_lit}]/ancestor::*[@role="checkbox"][1]'))
                            # CSS selectors only if nm is safe
                            if ('"' not in nm) and ("'" not in nm):
                                locs.append((By.CSS_SELECTOR, f'input[type="checkbox"][name="{nm}"]'))
                                locs.append((By.CSS_SELECTOR, f'input[type="checkbox"][id="{nm}"]'))
                                locs.append((By.CSS_SELECTOR, f'input[type="checkbox"][value="{nm}"]'))
                        except Exception:
                            pass

    except Exception:
        pass

    # Si ya hay locators explícitos (override/primary/fallbacks), NO agregues heurísticas.
    # Esto reduce drásticamente el tiempo de búsqueda por paso.
    if locs:
        seen = set()
        out = []
        for by, v in locs:
            k = (by, v)
            if k not in seen:
                seen.add(k)
                out.append(k)
        return out

    # Compatibilidad: si no hubo locator explícito, cae a heurística por texto/tag.
    raw_name = st.get("name") or ""
    name = str(raw_name)
    if "\n" in name or "\r" in name:
        parts = re.split(r"[\r\n]+", name)
        name = parts[-1] if parts else name
    name = " ".join(name.split()).strip()
    meta = st.get("meta") or {}
    tag = (meta.get("tag") or "").strip()
    if name:
        name_x = name.replace('\"', '\\\"')
        locs.append((By.XPATH, f'//*[normalize-space(.)="{name_x}"]/ancestor-or-self::*[self::button or self::a or @role="button" or @onclick or @tabindex][1]'))
        locs.append((By.XPATH, f'//*[contains(normalize-space(.), "{name_x}")]/ancestor-or-self::*[self::button or self::a or @role="button"][1]'))
        locs.append((By.XPATH, f'//input[((@type="button" or @type="submit")) and ((@value="{name_x}") or contains(@value, "{name_x}"))]'))
        if tag:
            locs.append((By.XPATH, f'//{tag}[contains(normalize-space(.), "{name_x}")]'))

    seen = set()
    out = []
    for by, v in locs:
        k = (by, v)
        if k not in seen:
            seen.add(k)
            out.append(k)
    return out


def _is_strong_locator(by, value: str) -> bool:
    """Heurística: locators con atributos estables suelen resolver rápido."""
    v = (value or "").lower()
    try:
        if by == By.CSS_SELECTOR:
            return v.startswith("#") or "[data-testid" in v or "[id=" in v
        if by == By.XPATH:
            return "@data-testid" in v or "//*[@data-testid" in v or "@id=" in v or "//*[@id=" in v
    except Exception:
        return False
    return False


def _find_clickable(driver, locators, timeout=25):
    """Busca un elemento clickeable con *presupuesto total*.

    Antes usábamos `timeout` por-locator, lo cual hacía que un click se pudiera
    tardar varios minutos si había muchos locators (y aparentara que el replay "se
    queda colgado"). Ahora consumimos un único presupuesto total.
    """
    try:
        timeout = float(timeout)
    except Exception:
        timeout = 25.0

    t_end = time.time() + max(0.1, timeout)
    last = None

    for idx, (by, value) in enumerate(locators):
        remaining = t_end - time.time()
        if remaining <= 0:
            break

        strong = _is_strong_locator(by, value)
        base = 10.0 if idx == 0 else (3.0 if strong else 1.25)
        vlow = (value or "").lower()
        if (by == By.XPATH) and ("contains(" in vlow) and (not strong):
            base = min(base, 1.0)
        per_try = min(base, remaining)

        try:
            def _cond(drv):
                els = drv.find_elements(by, value)
                best = None
                best_area = -1
                for el in els:
                    try:
                        if not el.is_displayed():
                            continue
                        if hasattr(el, "is_enabled") and (not el.is_enabled()):
                            continue

                        dis = (el.get_attribute("disabled") or "").strip()
                        aria_dis = (el.get_attribute("aria-disabled") or "").strip().lower()
                        if dis != "" or aria_dis in ("true", "1"):
                            continue

                        cls = (el.get_attribute("class") or "").lower()
                        if "disabled" in cls or "mui-disabled" in cls or "is-disabled" in cls:
                            continue

                        try:
                            pe = (el.value_of_css_property("pointer-events") or "").strip().lower()
                            if pe == "none":
                                continue
                        except Exception:
                            pass

                        r = el.rect or {}
                        w = (r.get("width", 0) or 0)
                        h = (r.get("height", 0) or 0)
                        if w < 2 or h < 2:
                            continue
                        area = w * h
                        if area > best_area:
                            best_area = area
                            best = el
                    except Exception:
                        continue
                return best or False

            el = WebDriverWait(driver, per_try, poll_frequency=0.2).until(_cond)
            return el
        except Exception as e:
            last = e

    raise TimeoutException(
        f"No encontré elemento clickable. total_timeout={timeout}s, tries={len(locators)}, último error: {last}"
    )


def _find_present(driver, locators, timeout=25):
    """Busca un elemento presente/visible con *presupuesto total*."""
    try:
        timeout = float(timeout)
    except Exception:
        timeout = 25.0

    t_end = time.time() + max(0.1, timeout)
    last = None

    for idx, (by, value) in enumerate(locators):
        remaining = t_end - time.time()
        if remaining <= 0:
            break

        strong = _is_strong_locator(by, value)
        base = 4.0 if idx == 0 else (2.5 if strong else 1.0)
        per_try = min(base, remaining)

        try:
            def _cond(drv):
                els = drv.find_elements(by, value)
                best = None
                best_area = -1
                for el in els:
                    try:
                        if hasattr(el, "is_displayed") and (not el.is_displayed()):
                            continue
                        r = el.rect or {}
                        w = (r.get("width", 0) or 0)
                        h = (r.get("height", 0) or 0)
                        if w < 2 or h < 2:
                            continue
                        area = w * h
                        if area > best_area:
                            best_area = area
                            best = el
                    except Exception:
                        continue
                return best or False

            el = WebDriverWait(driver, per_try, poll_frequency=0.2).until(_cond)
            return el
        except Exception as e:
            last = e

    raise TimeoutException(
        f"No encontré elemento visible/presente. total_timeout={timeout}s, tries={len(locators)}, último error: {last}"
    )


def _find_any(driver, locators, timeout=25):
    """Busca un elemento presente en DOM (aunque esté oculto) con *presupuesto total*.

    Útil para checkbox/radio estilizados donde el <input> real puede ser hidden y no cumple `is_displayed()`.
    """
    try:
        timeout = float(timeout)
    except Exception:
        timeout = 25.0

    t_end = time.time() + max(0.1, timeout)
    last = None

    for idx, (by, value) in enumerate(locators):
        remaining = t_end - time.time()
        if remaining <= 0:
            break

        strong = _is_strong_locator(by, value)
        base = 3.5 if idx == 0 else (2.0 if strong else 1.0)
        per_try = min(base, remaining)

        try:
            def _cond(drv):
                els = drv.find_elements(by, value)
                if not els:
                    return False
                return els[0]

            el = WebDriverWait(driver, per_try, poll_frequency=0.2).until(_cond)
            return el
        except Exception as e:
            last = e

    raise TimeoutException(
        f"No encontré elemento presente en DOM. total_timeout={timeout}s, tries={len(locators)}, último error: {last}"
    )

def _ensure_window(driver) -> bool:
    """Ensure driver is focused on a valid window/tab (if any).

    Returns True if a valid window is available and selected.
    """
    try:
        _ = driver.current_window_handle
        return True
    except Exception:
        pass
    try:
        handles = driver.window_handles
        if handles:
            driver.switch_to.window(handles[-1])
            return True
    except Exception:
        return False
    return False


def _post_click_window_guard(driver, handles_before=None):
    """After a click, recover if the click closed the current tab or opened a new one."""
    try:
        handles_after = driver.window_handles
    except Exception:
        handles_after = []

    if not handles_after:
        return

    # If current handle is not valid anymore, switch to last
    try:
        cur = driver.current_window_handle
    except Exception:
        cur = None

    if (cur is None) or (cur not in handles_after):
        try:
            driver.switch_to.window(handles_after[-1])
        except Exception:
            return

    # If a new window/tab was opened, prefer the newest handle
    if handles_before:
        try:
            before = list(handles_before)
            # If there is a handle not in before, switch to last
            if any(h not in before for h in handles_after):
                driver.switch_to.window(handles_after[-1])
        except Exception:
            pass


def _click_robust(driver, el):
    """Click robusto para UIs modernas (overlay, listeners custom, etc.)"""
    try:
        driver.execute_script("arguments[0].scrollIntoView({block:'center', inline:'center'});", el)
    except Exception:
        pass

    # 1) Native click
    try:
        el.click()
        return
    except Exception:
        pass

    # 2) ActionChains
    try:
        ActionChains(driver).move_to_element(el).pause(0.05).click(el).perform()
        return
    except Exception:
        pass

    # 3) JS click
    try:
        driver.execute_script("arguments[0].click();", el)
        return
    except Exception:
        pass

    # 4) Dispatch mouse events (frameworks que ignoran click simple)
    driver.execute_script("""
        const el = arguments[0];
        const r = el.getBoundingClientRect();
        const x = r.left + r.width/2;
        const y = r.top + r.height/2;
        const opts = {bubbles:true, cancelable:true, clientX:x, clientY:y};
        el.dispatchEvent(new MouseEvent('mousemove', opts));
        el.dispatchEvent(new MouseEvent('mouseover', opts));
        el.dispatchEvent(new MouseEvent('mousedown', opts));
        el.dispatchEvent(new MouseEvent('mouseup', opts));
        el.dispatchEvent(new MouseEvent('click', opts));
    """, el)


def _is_checkbox_input(el) -> bool:
    try:
        tag = (el.tag_name or "").lower()
        if tag != "input":
            return False
        typ = (el.get_attribute("type") or "").lower()
        return typ in ("checkbox", "radio")
    except Exception:
        return False



def _looks_checkbox_step(st: dict, locs=None) -> bool:
    """Heurística: el step apunta a checkbox/radio (incluye componentes custom)."""
    try:
        meta = st.get("meta") or {}
        tag_meta = (meta.get("tag") or "").strip().lower()
        name = (st.get("name") or "").strip().lower()
        primary = st.get("primary") or {}
        s = " ".join([
            str(primary.get("kind") or ""),
            str(primary.get("value") or ""),
        ]).lower()

        if locs:
            try:
                s = s + " " + " ".join((v or "").lower() for _, v in locs)
            except Exception:
                pass

        if ("checkbox" in s) or ("checkbox-input" in s) or ("type='checkbox'" in s) or ('type="checkbox"' in s):
            return True
        if ("role='checkbox'" in s) or ('role="checkbox"' in s) or ("aria-checked" in s):
            return True

        if tag_meta == "input" and name in ("conditions", "privacy", "terms", "policy"):
            return True

        # Fallback amplio: un click sobre <input> suele ser checkbox/radio estilizado
        # donde el <input> real puede estar oculto (rect 0x0) y por eso falla _find_present().
        # Preferimos intentar _find_any() en esos casos.
        action = (st.get("action") or "").strip().lower()
        if tag_meta == "input" and action == "click":
            return True

        return False
    except Exception:
        return False


def _dismiss_active_modal(driver) -> None:
    """Intenta cerrar un modal/dialogo visible que pueda bloquear clicks en el fondo.

    Caso típico: abrir Términos y Condiciones -> backdrop bloquea el formulario.
    """
    try:
        dialogs = driver.find_elements(By.CSS_SELECTOR, "[role='dialog'][aria-modal='true'], .modal, .MuiDialog-root")
        dlg = None
        for d in dialogs:
            try:
                if d.is_displayed():
                    dlg = d
                    break
            except Exception:
                continue
        if dlg is None:
            return

        # Botones/links de cierre comunes
        close_selectors = [
            (By.XPATH, "//a[normalize-space(.)='Cerrar']"),
            (By.XPATH, "//button[normalize-space(.)='Cerrar']"),
            (By.XPATH, "//button[contains(@aria-label,'Cerrar') or contains(@title,'Cerrar') or contains(@aria-label,'Close') or contains(@title,'Close')]") ,
            (By.CSS_SELECTOR, "button[aria-label='Close'], button[aria-label='Cerrar']"),
        ]
        for by, sel in close_selectors:
            try:
                els = driver.find_elements(by, sel)
                for e in els:
                    try:
                        if e.is_displayed() and e.is_enabled():
                            _click_robust(driver, e)
                            time.sleep(0.2)
                            return
                    except Exception:
                        continue
            except Exception:
                continue

        # Fallback: ESC
        try:
            ActionChains(driver).send_keys(Keys.ESCAPE).perform()
            time.sleep(0.2)
        except Exception:
            pass
    except Exception:
        return

def _click_checkbox_smart(driver, el) -> bool:
    """Click robusto para checkbox/radio estilizados (input oculto, label clickable, etc.)"""
    # 1) label[for=id]
    cid = ""
    try:
        cid = (el.get_attribute("id") or "").strip()
    except Exception:
        cid = ""

    if cid:
        try:
            lab = driver.find_element(By.CSS_SELECTOR, f"label[for='{cid}']")
            _click_robust(driver, lab)
            return True
        except Exception:
            pass

    # 2) closest label ancestor
    try:
        lab = driver.execute_script("return arguments[0].closest('label');", el)
        if lab:
            _click_robust(driver, lab)
            return True
    except Exception:
        pass

    # 3) try a nearby clickable parent (role=checkbox/button)
    try:
        parent = driver.execute_script(
            """
            let n = arguments[0];
            for (let i = 0; i < 5 && n; i++) {
              n = n.parentElement;
              if (!n) break;
              const role = (n.getAttribute('role') || '').toLowerCase();
              const tn = (n.tagName || '').toLowerCase();
              if (role === 'checkbox' || role === 'button' || tn === 'label') return n;
            }
            return null;
            """,
            el,
        )
        if parent:
            _click_robust(driver, parent)
            return True
    except Exception:
        pass

    # 4) last resort: JS toggle + dispatch change
    try:
        driver.execute_script(
            """
            const el = arguments[0];
            el.checked = !el.checked;
            el.dispatchEvent(new Event('input', {bubbles:true}));
            el.dispatchEvent(new Event('change', {bubbles:true}));
            """,
            el,
        )
        return True
    except Exception:
        return False


def _capture_evidence(context, idx: int, action: str, name: str, status: str) -> str:
    out_root = _outputs_root(context)
    out_dir = Path(getattr(context, "bee_evid_dir", out_root / "evidences"))
    out_dir.mkdir(parents=True, exist_ok=True)

    fn = f"{idx:03d}_{_safe_fs(action)}_{_safe_fs(name)}_{status}.png"
    path = out_dir / fn
    try:
        # Evita crasheos cuando el click cerró la pestaña o el webview ya no existe
        if not _ensure_window(context.driver):
            _log(context, "[evidence] skip screenshot: no hay ventana activa")
            return ""
        context.driver.save_screenshot(str(path))
    except (NoSuchWindowException, InvalidSessionIdException, WebDriverException) as e:
        _log(context, f"[evidence] no se pudo guardar screenshot: {e}")
        return ""
    except Exception as e:
        _log(context, f"[evidence] no se pudo guardar screenshot: {e}")
        return ""

    # Return relative to outputs root (para links del reporte)
    try:
        rel = path.relative_to(out_root)
        # Normaliza separadores para que Behave/HTML funcione igual en Windows/Linux
        return str(rel).replace("\\", "/")
    except Exception:
        return str(path)


def _do_one(context, st: dict):
    driver = context.driver
    action = (st.get("action") or "").lower()
    name = (st.get("name") or "").strip()
    url = (st.get("url") or "").strip()
    value = st.get("value")

    # Pre-step stabilization: reduces "not clickable yet" errors and keeps replay natural/fast.
    if action != "navigate":
        try:
            wait_dom_ready(driver, timeout=float(os.getenv("BEE_PRESTEP_DOM_TIMEOUT", "4")))
            _wait_overlays_gone(driver, max_wait=float(os.getenv("BEE_OVERLAY_WAIT", "2")))
        except Exception:
            pass

    if action == "navigate":
        if not url:
            raise AssertionError("Paso navigate sin url")
        driver.get(url)
        wait_dom_ready(driver, timeout=float(os.getenv("BEE_NAV_DOM_TIMEOUT", "20")))
        try:
            _wait_overlays_gone(driver, max_wait=float(os.getenv("BEE_OVERLAY_WAIT", "2")))
        except Exception:
            pass
        return

    locs = _locators_from_json_step(st)

    # Para clicks: prioriza selectores por texto/rol antes de selectores genéricos (ej. data-testid compartido)    # Para clicks: mejora performance y precisión
    # - Si primary trae data-testid, intenta primero "button[data-testid=...] NOT disabled" (rápido y evita waits largos).
    # - Solo genera XPaths por texto cuando el nombre es un label humano (evita heurísticas costosas para íconos).
    if action == "click" and (not locs):
        primary = st.get("primary") or {}
        pval = (primary.get("value") or "")
        dt = None
        m = re.search(r"@data-testid\s*=\s*'([^']+)'", pval)
        if m:
            dt = m.group(1)

        # Fast path: botón con data-testid y NO deshabilitado
        if dt:
            fast = [
                (By.CSS_SELECTOR, f'button[data-testid="{dt}"]:not([disabled])'),
                (By.XPATH, f'//button[@data-testid="{dt}" and not(@disabled) and (not(@aria-disabled) or @aria-disabled!="true")]'),
            ]
            # Prepend + dedup
            locs = fast + locs

        # Text/role heuristics SOLO si el nombre parece un label (no icono)
        nm_raw = st.get("name")
        nm = (nm_raw or "")
        # Si viene como "chevron_right\nNext", intenta quedarte con el último renglón (Next/Previous)
        if isinstance(nm, str) and ("\n" in nm or "\r" in nm):
            parts = re.split(r"[\r\n]+", nm)
            nm = parts[-1].strip() if parts else nm
        nm_flat = " ".join(str(nm).split())

        def _looks_like_label(s: str) -> bool:
            if not s:
                return False
            if len(s) > 40:
                return False
            low = s.lower()
            if "chevron" in low or "arrow" in low or "icon" in low:
                return False
            if "_" in s:
                return False
            return True

        if _looks_like_label(nm_flat):
            nm_x = nm_flat.replace('"', '\\"')
            smart = [
                (By.XPATH, f'//button[normalize-space(.)="{nm_x}"]'),
                (By.XPATH, f'//button[.//span[normalize-space(.)="{nm_x}"]]'),  # p.ej. Next/Previous en visually-hidden
                (By.XPATH, f'//*[@role="button" and (normalize-space(.)="{nm_x}" or .//span[normalize-space(.)="{nm_x}"])]'),
                (By.XPATH, f'//*[normalize-space(.)="{nm_x}"]/ancestor-or-self::*[self::button or self::a or @role="button" or @tabindex][1]'),
                (By.XPATH, f'//*[contains(normalize-space(.), "{nm_x}")]/ancestor-or-self::*[self::button or self::a or @role="button" or @tabindex][1]'),
            ]
            # Si hay data-testid, combina con texto (pero sin forzar esperas largas)
            if dt:
                smart = [
                    (By.CSS_SELECTOR, f'button[data-testid="{dt}"]'),
                    (By.XPATH, f'//*[@data-testid="{dt}" and contains(normalize-space(.), "{nm_x}")]'),
                ] + smart

            locs = smart + locs

        # dedup final
        seen = set()
        dedup = []
        for by, v in locs:
            k = (by, v)
            if k not in seen:
                seen.add(k)
                dedup.append((by, v))
        locs = dedup

    if action == "click":
        # Algunos flujos abren un modal (p.ej. "Términos y condiciones") que bloquea el formulario.
        # Si el siguiente step es un checkbox del formulario, cerramos el modal antes de intentar click.
        try:
            meta0 = st.get("meta") or {}
            tag0 = (meta0.get("tag") or "").strip().lower()
            nm0 = (name or "").strip().lower()
            if (tag0 == "input") and (nm0 in ("conditions", "privacy", "terms", "policy")):
                _dismiss_active_modal(driver)
        except Exception:
            pass
        # Opcionalidad: si el botón no existe (p.ej. popups intermitentes), puedes omitirlo.
        optional = False
        try:
            optional = bool(((st.get("meta") or {}) if isinstance(st.get("meta"), dict) else {}).get("optional"))
        except Exception:
            optional = False

        # Permite configurar por nombre: BEE_OPTIONAL_CLICK_TEXTS="No,Cancelar,Cerrar"
        if not optional:
            try:
                opt_list = [x.strip().lower() for x in (os.environ.get("BEE_OPTIONAL_CLICK_TEXTS") or "").split(",") if x.strip()]
                if name and name.strip().lower() in opt_list:
                    optional = True
            except Exception:
                pass

        # Timeouts configurables
        try:
            click_timeout = float(os.environ.get("BEE_CLICK_TIMEOUT", "12"))
        except Exception:
            click_timeout = 25.0

        # Guarda handles para recuperación si el click cierra/abre pestañas
        handles_before = None
        try:
            handles_before = list(driver.window_handles)
        except Exception:
            handles_before = None

        try:
            try:
                el = _find_clickable(driver, locs, timeout=click_timeout)
            except TimeoutException:
                # A veces el elemento existe pero `clickable` no se cumple (overlay/animación),
                # o el <input type=checkbox> real está oculto.
                try:
                    el = _find_present(driver, locs, timeout=click_timeout)
                except TimeoutException:
                    if _looks_checkbox_step(st, locs):
                        el = _find_any(driver, locs, timeout=click_timeout)
                    else:
                        raise

            try:
                driver.execute_script("arguments[0].scrollIntoView({block:'center', inline:'center'});", el)
            except Exception:
                pass

            # Evita clicks interceptados por backdrops/spinners
            try:
                _wait_overlays_gone(driver, max_wait=4.0)
            except Exception:
                pass

            try:
                if _is_checkbox_input(el):
                    ok = _click_checkbox_smart(driver, el)
                    if not ok:
                        _click_robust(driver, el)
                else:
                    _click_robust(driver, el)
            except Exception as e:
                # Fallback: re-buscar y reintentar (maneja StaleElementReference / intercepts)
                last = e
                try:
                    max_retries = int(os.environ.get("BEE_CLICK_RETRIES", "3"))
                except Exception:
                    max_retries = 3

                for _ in range(max_retries):
                    try:
                        # Para inputs (checkbox/radio estilizados) el elemento real puede ser hidden.
                        # En esos casos preferimos DOM-presence para luego clickear label/wrapper.
                        if _looks_checkbox_step(st, locs) or ((st.get("meta") or {}).get("tag") or "").strip().lower() == "input":
                            el2 = _find_any(driver, locs, timeout=min(8.0, click_timeout))
                        else:
                            el2 = _find_present(driver, locs, timeout=min(8.0, click_timeout))
                        try:
                            _wait_overlays_gone(driver, max_wait=3.0)
                        except Exception:
                            pass
                        if _is_checkbox_input(el2):
                            ok = _click_checkbox_smart(driver, el2)
                            if not ok:
                                _click_robust(driver, el2)
                        else:
                            _click_robust(driver, el2)
                        last = None
                        break
                    except StaleElementReferenceException as ee:
                        last = ee
                        time.sleep(0.2)
                        continue
                    except ElementClickInterceptedException as ee:
                        last = ee
                        try:
                            _dismiss_active_modal(driver)
                        except Exception:
                            pass
                        try:
                            _wait_overlays_gone(driver, max_wait=2.0)
                        except Exception:
                            pass
                        time.sleep(0.2)
                        continue
                    except Exception as ee:
                        last = ee
                        time.sleep(0.2)
                        continue

                if last is not None:
                    raise last

            # Estabiliza un poco por SPA/transiciones
            try:
                wait_dom_ready(driver, timeout=float(os.getenv('BEE_POSTCLICK_DOM_TIMEOUT','4')))
            except Exception:
                pass
            time.sleep(float(os.getenv('BEE_STEP_PAUSE','0.12')))

            # Recupera ventana/tab si el click cambió el contexto
            try:
                _post_click_window_guard(driver, handles_before)
            except Exception:
                pass
            return

        except Exception as e:
            if optional:
                _log(context, f"[REPLAY] optional click skipped | {name} | reason={e}")
                return
            raise

    if action == "fill":
        val = "" if value is None else str(value)
        try:
            el = _find_present(driver, locs, timeout=float(os.environ.get("BEE_FIND_TIMEOUT","12")))
        except TimeoutException:
            if _looks_checkbox_step(st, locs):
                el = _find_any(driver, locs, timeout=float(os.environ.get("BEE_FIND_TIMEOUT","12")))
            else:
                raise

        # Checkbox/radio: recorded JSON often includes a bogus "fill" step after a click.
        # Make this idempotent: ensure it is checked, but DO NOT toggle blindly.
        if _is_checkbox_input(el):
            try:
                if hasattr(el, "is_selected") and (not el.is_selected()):
                    _click_checkbox_smart(driver, el)
            except Exception:
                pass
            time.sleep(0.15)
            return

        # Checkbox-like wrappers (custom components): role=checkbox or label containing an input.
        try:
            tag0 = (el.tag_name or "").lower()
            role0 = (el.get_attribute("role") or "").lower()
            aria_chk = (el.get_attribute("aria-checked") or "").strip().lower()
            if role0 in ("checkbox", "radio") or aria_chk in ("true", "false", "mixed") or tag0 == "label":
                try:
                    kid = el.find_element(By.XPATH, ".//input[@type='checkbox' or @type='radio']")
                    if hasattr(kid, "is_selected") and (not kid.is_selected()):
                        _click_checkbox_smart(driver, kid)
                except Exception:
                    # If it's a role=checkbox element, use aria-checked
                    try:
                        if aria_chk and aria_chk != "true":
                            _click_robust(driver, el)
                    except Exception:
                        pass
                time.sleep(0.15)
                return
        except Exception:
            pass

        try:
            el.clear()
        except Exception:
            pass
        el.send_keys(val)
        time.sleep(0.15)
        return

    if action == "select":
        val = "" if value is None else str(value)
        try:
            el = _find_present(driver, locs, timeout=float(os.environ.get("BEE_FIND_TIMEOUT","12")))
        except TimeoutException:
            if _looks_checkbox_step(st, locs):
                el = _find_any(driver, locs, timeout=float(os.environ.get("BEE_FIND_TIMEOUT","12")))
            else:
                raise
        Select(el).select_by_value(val)
        time.sleep(0.2)
        return

    if action == "wait":
        # value may be seconds
        try:
            secs = float(value) if value is not None else 1.0
        except Exception:
            secs = 1.0
        time.sleep(max(0.0, secs))
        return

    raise AssertionError(f"Acción no soportada: {action} | step={st}")


@when("I replay the recording")
def replay_recording(context):
    steps = _load_recording_steps()
    actions = getattr(context, "bee_actions", [])
    if actions is None:
        actions = []
        context.bee_actions = actions

    _log(context, f"Replaying {len(steps)} steps from {str(_recording_path())}")
    for idx, st in enumerate(steps, start=1):
        action = (st.get("action") or "").lower()
        name = (st.get("name") or "").strip()
        _log(context, f"[REPLAY] {idx}/{len(steps)} -> {action} | {name}")
        rec = {"idx": idx, "action": action, "name": name, "status": "started", "screenshot": "", "error": ""}
        actions.append(rec)

        try:
            _do_one(context, st)
            shot = _capture_evidence(context, idx, action, name, "passed")
            rec["status"] = "passed"
            rec["screenshot"] = shot
        except Exception as e:
            shot = _capture_evidence(context, idx, action, name, "failed")
            rec["status"] = "failed"
            rec["screenshot"] = shot
            rec["error"] = str(e)
            _log(context, f"FAILED step {idx}: {e}")
            setattr(context, "bee_failed", True)
            # Optional: continue replay even if a step fails
            if os.getenv("BEE_CONTINUE_ON_ERROR", "0") == "1":
                continue
            raise
'''


            # Escribimos/actualizamos scaffold siempre para mantenerlo consistente en MVP
            env_py.write_text(env_code, encoding="utf-8")
            steps_py.write_text(steps_code, encoding="utf-8")
        except Exception:
            # No queremos romper la ejecución por un fallo al preparar scaffold
            pass


    def _ensure_replay_feature(self, base_dir: Path) -> Path:
        """Crea/actualiza un feature mínimo que re-reproduce el recording JSON.

        Esto evita depender del parsing del `recorded.feature` generado (que a veces incluye líneas inválidas
        como 'Next ...').
        """
        features_dir = base_dir / "features"
        try:
            features_dir.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass

        replay = features_dir / "replay.feature"
        content = (
            "Feature: Replay recording\n\n"
            "  Scenario: Replay recorded interactions\n"
            "    When I replay the recording\n"
        )
        try:
            replay.write_text(content, encoding="utf-8")
        except Exception:
            # fallback sin encoding explícito
            replay.write_text(content)
        return replay

    def _start_feature_run(self, project_dir: Path, feature: Path, selector_map: Optional[Path] = None, recording_path: Optional[Path] = None):
        """Ejecuta el .feature generado (BDD) usando `behave` (si está instalado)."""
        py = sys.executable

        # Determina el working dir para que behave encuentre la carpeta `features/`
        base_dir = None
        try:
            if feature.parent.name.lower() == "features":
                base_dir = feature.parent.parent
            else:
                # Busca un ancestro que contenga carpeta 'features'
                for parent in feature.parents:
                    if (parent / "features").exists():
                        base_dir = parent
                        break
        except Exception:
            base_dir = None

        if not base_dir:
            base_dir = feature.parent  # último recurso

        try:
            rel_feature = feature.relative_to(base_dir)
        except Exception:
            rel_feature = feature
        # Ensure behave has step-definitions
        self._ensure_behave_scaffold(Path(base_dir))


        args = ["-m", "behave", str(rel_feature)]

        self._run_out = ""
        self._run_err = ""
        self._run_project_dir = project_dir

        self.run_proc = QProcess(self)
        env = QProcessEnvironment.systemEnvironment()

        # Python diagnostics
        env.insert("PYTHONFAULTHANDLER", "1")
        env.insert("PYTHONUNBUFFERED", "1")

        # Hace importable el paquete `bee` (para steps/utilidades si aplica)
        root = str(_tool_root())
        sep = ";" if os.name == "nt" else ":"
        current_pp = env.value("PYTHONPATH", "")
        parts = [p for p in current_pp.split(sep) if p]
        if root not in parts:
            env.insert("PYTHONPATH", root + (sep + current_pp if current_pp else ""))

        env.insert("BEE_PROJECT_DIR", str(project_dir))
        env.insert("BEE_OUT_DIR", str(project_dir / "outputs"))
        # Force artifacts into project outputs
        run_id = time.strftime("%Y%m%d_%H%M%S")
        log_path = (project_dir / "outputs" / "logs" / f"run_{run_id}.log")
        try:
            (project_dir / "outputs" / "logs").mkdir(parents=True, exist_ok=True)
            (project_dir / "outputs" / "evidences").mkdir(parents=True, exist_ok=True)
            (project_dir / "outputs" / "report").mkdir(parents=True, exist_ok=True)
            (project_dir / "outputs" / "report" / "archive").mkdir(parents=True, exist_ok=True)
        except Exception:
            pass
        env.insert("BEE_RUN_ID", run_id)
        env.insert("BEE_LOG_PATH", str(log_path))

        env.insert("BEE_EVID_OUTDIR", str(project_dir / "outputs" / "evidences"))
        env.insert("BEE_REPORT_DIR", str(project_dir / "outputs" / "report"))
        env.insert("BEE_REPORT_ARCHIVE_DIR", str(project_dir / "outputs" / "report" / "archive"))

        env.insert("BEE_GENERATED_DIR", str(base_dir))
        env.insert("BEE_DETACH", "0")
        env.insert("BEE_KEEP_BROWSER_OPEN", "0")
        env.insert("BEE_AUTO_QUIT", "1")
        # Browser selected for project (default chrome)
        env.insert("BEE_BROWSER", (getattr(self, "state", None).browser if getattr(self, "state", None) else "chrome"))

        if selector_map and selector_map.exists():
            env.insert("BEE_SELECTORS_PATH", str(selector_map))

        if recording_path and recording_path.exists():
            env.insert("BEE_RECORDING_PATH", str(recording_path))

        self.run_proc.setProcessEnvironment(env)
        self.run_proc.setWorkingDirectory(str(base_dir))
        self.run_proc.readyReadStandardOutput.connect(self._on_run_out)
        self.run_proc.readyReadStandardError.connect(self._on_run_err)
        self.run_proc.finished.connect(self._on_run_finished)
        self.run_proc.errorOccurred.connect(self._on_run_proc_error)

        if hasattr(self, "projects_status") and isValid(self.projects_status):
            self.projects_status.setText(f"Ejecutando feature de '{project_dir.name}'…")

        self.run_proc.start(py, args)

    def _run_project(self, project_dir: Path):
        """Ejecuta la prueba del proyecto.

        - Si existe un .py generado (en generated/scripts/tests/outputs), lo ejecuta.
        - Si NO existe, primero corre: python -m bee.cli generate --project <dir>
          y luego intenta ejecutar el .py generado.
        """
        if self.run_proc and self.run_proc.state() != QProcess.NotRunning:
            QMessageBox.information(self, "En ejecución", "Ya hay una prueba ejecutándose. Espera a que termine.")
            return
        if self.gen_proc and self.gen_proc.state() != QProcess.NotRunning:
            QMessageBox.information(self, "Generando", "El proyecto se está generando. Espera a que termine.")
            return

        script = self._find_runnable_script(project_dir)
        if not script:
            self._generate_then_run(project_dir)
            return

        # Si hay una grabación más reciente que el script, regeneramos para ejecutar lo grabado.
        try:
            rec = self._latest_recording(project_dir)
            if rec and rec.exists():
                if rec.stat().st_mtime > script.stat().st_mtime:
                    self._generate_then_run(project_dir)
                    return
        except Exception:
            pass

        self._start_script_run(project_dir, script)

    def _start_script_run(self, project_dir: Path, script: Path):
        py = sys.executable
        cwd = str(project_dir)
        args = [str(script)]
        display = script.name

        self._run_out = ""
        self._run_err = ""
        self._run_project_dir = project_dir

        self.run_proc = QProcess(self)
        # Asegura que el paquete 'bee' sea importable aunque el script esté dentro del proyecto.
        env = QProcessEnvironment.systemEnvironment()
        env.insert("PYTHONFAULTHANDLER", "1")
        env.insert("PYTHONUNBUFFERED", "1")
        root = str(_tool_root())
        sep = ";" if os.name == "nt" else ":"
        current_pp = env.value("PYTHONPATH", "")
        parts = [p for p in current_pp.split(sep) if p]
        if root not in parts:
            new_pp = root + (sep + current_pp if current_pp else "")
            env.insert("PYTHONPATH", new_pp)
        env.insert("BEE_PROJECT_DIR", str(project_dir))
        env.insert("BEE_OUT_DIR", str(project_dir / "outputs"))
        self.run_proc.setProcessEnvironment(env)
        self.run_proc.setWorkingDirectory(cwd)
        self.run_proc.readyReadStandardOutput.connect(self._on_run_out)
        self.run_proc.readyReadStandardError.connect(self._on_run_err)
        self.run_proc.finished.connect(self._on_run_finished)
        self.run_proc.errorOccurred.connect(self._on_run_proc_error)

        if hasattr(self, "projects_status") and isValid(self.projects_status):
            self.projects_status.setText(f"Ejecutando '{project_dir.name}' ({display})…")

        self.run_proc.start(py, args)

    def _generate_then_run(self, project_dir: Path):
        """Genera el script del proyecto usando `bee generate` y luego lo ejecuta."""
        py = sys.executable
        cwd = str(_tool_root())

        # Tu CLI expone: {create, record, generate, report}.
        # 'generate' REQUIERE --recording <json>.
        rec = self._latest_recording(project_dir)
        if not rec or not rec.exists():
            # Permite seleccionar manualmente una grabación (.json) cuando el proyecto
            # existe pero aún no tiene carpeta/archivo en recordings (o fue movido).
            msg = QMessageBox(self)
            msg.setIcon(QMessageBox.Warning)
            msg.setWindowTitle("Sin grabación")
            msg.setText(
                f"""No se encontró un archivo de grabación (.json) para '{project_dir.name}'.

Graba primero o verifica la carpeta 'recordings'.

También puedes seleccionar manualmente un archivo de grabación."""
            )
            btn_pick = msg.addButton("Seleccionar .json…", QMessageBox.AcceptRole)
            msg.addButton(QMessageBox.Cancel)
            msg.exec()

            if msg.clickedButton() != btn_pick:
                return

            start_dir = str(project_dir)
            picked, _ = QFileDialog.getOpenFileName(
                self,
                "Selecciona una grabación (.json)",
                start_dir,
                "JSON (*.json)",
            )
            if not picked:
                return

            src = Path(picked)
            if not src.exists():
                QMessageBox.warning(self, "Archivo no encontrado", f"No existe:\n{src}")
                return

            dest_dir = project_dir / "recordings"
            try:
                dest_dir.mkdir(parents=True, exist_ok=True)
            except Exception:
                pass

            dest = dest_dir / src.name
            if dest.exists():
                stamp = time.strftime("%Y%m%d_%H%M%S")
                dest = dest_dir / f"{src.stem}_{stamp}{src.suffix}"
            try:
                shutil.copy2(src, dest)
            except Exception:
                # Si no se puede copiar (permisos), usa el archivo original como fuente
                dest = src

            rec = dest

        # Persist the recording path used for generation so replay can use it even if
        # the file is outside the project directory (e.g., user selected a .json from elsewhere).
        self._replay_recording_path = rec

        out_dir = (project_dir / "outputs" / "generated")
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
        except Exception:
            out_dir = (project_dir / "generated")
            out_dir.mkdir(parents=True, exist_ok=True)

        self._gen_out_dir = out_dir

        args = [
            "-m",
            "bee.cli",
            "generate",
            "--recording",
            str(rec),
            "--feature-name",
            project_dir.name,
            "--out-dir",
            str(out_dir),
        ]

        self._gen_out = ""
        self._gen_err = ""
        self._gen_project_dir = project_dir

        self.gen_proc = QProcess(self)
        env = QProcessEnvironment.systemEnvironment()
        root = str(_tool_root())
        sep = ";" if os.name == "nt" else ":"
        current_pp = env.value("PYTHONPATH", "")
        parts = [p for p in current_pp.split(sep) if p]
        if root not in parts:
            new_pp = root + (sep + current_pp if current_pp else "")
            env.insert("PYTHONPATH", new_pp)
        env.insert("BEE_PROJECT_DIR", str(project_dir))
        env.insert("BEE_OUT_DIR", str(project_dir / "outputs"))
        self.gen_proc.setProcessEnvironment(env)
        self.gen_proc.setWorkingDirectory(cwd)
        self.gen_proc.readyReadStandardOutput.connect(self._on_gen_out)
        self.gen_proc.readyReadStandardError.connect(self._on_gen_err)
        self.gen_proc.finished.connect(self._on_gen_finished)
        self.gen_proc.errorOccurred.connect(self._on_gen_proc_error)

        if hasattr(self, "projects_status") and isValid(self.projects_status):
            self.projects_status.setText(f"Generando script para '{project_dir.name}'…")

        self.gen_proc.start(py, args)

    def _on_gen_out(self):
        if not self.gen_proc:
            return
        data = bytes(self.gen_proc.readAllStandardOutput()).decode("utf-8", errors="replace")
        if data:
            self._gen_out += data
            if hasattr(self, "projects_status") and isValid(self.projects_status):
                self.projects_status.setText(data.strip()[-200:])

    def _on_gen_err(self):
        if not self.gen_proc:
            return
        data = bytes(self.gen_proc.readAllStandardError()).decode("utf-8", errors="replace")
        if data:
            self._gen_err += data
            if hasattr(self, "projects_status") and isValid(self.projects_status):
                self.projects_status.setText(data.strip()[-200:])

    def _on_gen_finished(self, exit_code: int, exit_status: QProcess.ExitStatus):
        tail = (self._gen_err.strip() or self._gen_out.strip())
        tail = tail[-1500:] if tail else ""
        proj_dir = self._gen_project_dir
        proj = proj_dir.name if proj_dir else "proyecto"

        if hasattr(self, "projects_status") and isValid(self.projects_status):
            self.projects_status.setText("")

        try:
            if self.gen_proc:
                self.gen_proc.deleteLater()
        except Exception:
            pass
        self.gen_proc = None

        if exit_code != 0:
            msg = f"No se pudo generar el script para '{proj}'. Exit code: {exit_code} (status={exit_status})"
            if tail:
                msg += "\n\nDetalles:\n" + tail
            QMessageBox.critical(self, "Error al generar", msg)
            self._gen_project_dir = None
            self._gen_out_dir = None
            return

        if not proj_dir:
            QMessageBox.warning(self, "Generación finalizada", "Generación finalizada, pero no se ubicó el proyecto.")
            self._gen_project_dir = None
            self._gen_out_dir = None
            return

        script = self._find_runnable_script(proj_dir)
        if script:
            self._gen_project_dir = None
            self._gen_out_dir = None
            self._start_script_run(proj_dir, script)
            return

        # Si `generate` no produce un .py, típicamente produce un .feature (BDD) + bee_selectors.json.
        full_text = (self._gen_out or "") + "\n" + (self._gen_err or "")
        feature_path, selector_map = self._parse_generate_output(full_text)

        if not feature_path:
            feature_path = self._find_generated_feature(proj_dir, hint_dir=self._gen_out_dir)
        if not selector_map:
            selector_map = self._find_selector_map(proj_dir, hint_dir=self._gen_out_dir)

        if feature_path:
            # Ejecuta en modo REPLAY (lee el recording JSON) para evitar fallas de parsing del recorded.feature.
            try:
                if feature_path.parent.name.lower() == "features":
                    base_dir = feature_path.parent.parent
                else:
                    base_dir = (self._gen_out_dir or feature_path.parent)
            except Exception:
                base_dir = (self._gen_out_dir or feature_path.parent)

            replay_feature = self._ensure_replay_feature(Path(base_dir))
            rec2 = self._latest_recording(proj_dir) if proj_dir else None
            # If the latest recording isn't inside the project, fall back to the recording
            # path that was used for generation (e.g., when user picked a .json from elsewhere).
            if not rec2:
                rec2 = getattr(self, "_replay_recording_path", None)
                try:
                    if rec2 and not isinstance(rec2, Path):
                        rec2 = Path(str(rec2))
                except Exception:
                    pass


            self._gen_project_dir = None
            self._gen_out_dir = None
            self._start_feature_run(proj_dir, replay_feature, selector_map, recording_path=rec2)
            try:
                self._replay_recording_path = None
            except Exception:
                pass
            return

        msg = f"Se generó el proyecto '{proj}', pero no se encontró un script .py ni un .feature ejecutable."
        if tail:
            msg += "\n\nSalida de generate:\n" + tail
        QMessageBox.warning(self, "Sin script para ejecutar", msg)
        self._gen_project_dir = None
        self._gen_out_dir = None
        return
    def _on_run_out(self):
        if not self.run_proc:
            return
        data = bytes(self.run_proc.readAllStandardOutput()).decode("utf-8", errors="replace")
        if data:
            self._run_out += data
            if hasattr(self, "projects_status") and isValid(self.projects_status):
                self.projects_status.setText(data.strip()[-200:])

    def _on_run_err(self):
        if not self.run_proc:
            return
        data = bytes(self.run_proc.readAllStandardError()).decode("utf-8", errors="replace")
        if data:
            self._run_err += data
            if hasattr(self, "projects_status") and isValid(self.projects_status):
                self.projects_status.setText(data.strip()[-200:])

    def _on_run_finished(self, exit_code: int, exit_status: QProcess.ExitStatus):
        tail = (self._run_err.strip() or self._run_out.strip())
        tail = tail[-1500:] if tail else ""
        proj = self._run_project_dir.name if self._run_project_dir else "proyecto"

        if hasattr(self, "projects_status") and isValid(self.projects_status):
            self.projects_status.setText("")

        if exit_code == 0:
            QMessageBox.information(self, "Ejecución finalizada", f"Prueba finalizada para '{proj}'.")
        else:
            msg = f"La prueba falló para '{proj}'. Exit code: {exit_code} (status={exit_status})"
            if tail:
                msg += "\n\nDetalles:\n" + tail
            # Ayudas comunes
            if "No module named behave" in tail or "No module named 'behave'" in tail:
                msg += "\n\nSugerencia: instala Behave con: pip install behave"
            QMessageBox.critical(self, "Error al ejecutar", msg)

        try:
            if self.run_proc:
                self.run_proc.deleteLater()
        except Exception:
            pass
        self.run_proc = None
        self._run_project_dir = None


    def _on_run_proc_error(self, err):
        # QProcess error occurred (failed to start, crashed, etc.)
        try:
            if hasattr(self, "projects_status") and isValid(self.projects_status):
                self.projects_status.setText("")
        except Exception:
            pass

        tail = (self._run_err.strip() or self._run_out.strip())
        tail = tail[-1500:] if tail else ""

        msg = f"No se pudo iniciar/continuar la ejecución del replay. (QProcess error={err})"
        if tail:
            msg += "\n\nDetalles:\n" + tail
        # Ayudas comunes
        msg += "\n\nVerifica también:"
        msg += "\n- Que Behave esté instalado: pip install behave"
        msg += "\n- Que Selenium y el driver/navegador estén correctos (Chrome/Edge)."

        QMessageBox.critical(self, "Error de ejecución", msg)

        try:
            if self.run_proc:
                self.run_proc.deleteLater()
        except Exception:
            pass
        self.run_proc = None
        self._run_project_dir = None

    def _on_gen_proc_error(self, err):
        try:
            if hasattr(self, "projects_status") and isValid(self.projects_status):
                self.projects_status.setText("")
        except Exception:
            pass

        tail = (self._gen_err.strip() or self._gen_out.strip())
        tail = tail[-1500:] if tail else ""

        msg = f"No se pudo iniciar/continuar la generación. (QProcess error={err})"
        if tail:
            msg += "\n\nDetalles:\n" + tail

        QMessageBox.critical(self, "Error al generar", msg)

        try:
            if self.gen_proc:
                self.gen_proc.deleteLater()
        except Exception:
            pass
        self.gen_proc = None
        self._gen_project_dir = None
        self._gen_out_dir = None

    # ---------------- Actions ----------------
    def go_to_url_page(self):
        name = self.project_name_edit.text().strip()
        if not name:
            QMessageBox.warning(self, "Falta información", "Ingresa el nombre del proyecto.")
            return

        platform = "web" if self.rb_web.isChecked() else ("mobile" if self.rb_mobile.isChecked() else "desktop")

        self.state.project_name = _sanitize_project(name)
        self.state.platform = platform

        # update header on page 3
        # header3 is a frame; its first child is QLabel
        lab = self.header3.findChild(QLabel)
        if lab:
            lab.setText(f"Nuevo Proyecto: {self.state.project_name}")

        self.stack.setCurrentIndex(2)

    def open_project(self):
        root = _tool_root()
        projects_dir = self._projects_base_dir()
        projects_dir.mkdir(parents=True, exist_ok=True)

        folder = QFileDialog.getExistingDirectory(self, "Selecciona la carpeta del proyecto", str(projects_dir))
        if not folder:
            return

        project_dir = Path(folder).resolve()
        ensure_project_dirs(project_dir)

        # auto-open latest recording if exists
        recordings = project_dir / "recordings"
        rec_file = None
        if recordings.exists():
            candidates = sorted(recordings.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
            if candidates:
                rec_file = candidates[0]

        self._open_editor(project_dir=project_dir, recording=rec_file)

    def start_recording(self):
        url = self.url_edit.text().strip()
        if not url:
            QMessageBox.warning(self, "Falta información", "Ingresa la URL.")
            return

        browser = "chrome" if self.rb_chrome.isChecked() else ("edge" if self.rb_edge.isChecked() else "firefox")

        self.state.url = url
        self.state.browser = browser

        root = _tool_root()
        projects_dir = self._projects_base_dir()
        projects_dir.mkdir(parents=True, exist_ok=True)

        project_dir = (projects_dir / self.state.project_name).resolve()
        scaffold(project_dir, name=self.state.project_name, platform=self.state.platform, engine="selenium")

        ts = time.strftime("%Y%m%d_%H%M%S")
        recording = project_dir / "recordings" / f"recording_{ts}.json"
        self._last_recording = recording

        self._proc_out = ""
        self._proc_err = ""
        if hasattr(self, "status") and isValid(self.status):
            self.status.setText("Abriendo navegador y comenzando grabación… (cierra el navegador para terminar)")
        if hasattr(self, "btn_start") and isValid(self.btn_start):
            self.btn_start.setEnabled(False)

        # Run recorder in a subprocess to avoid blocking UI.
        self.proc = QProcess(self)
        self.proc.setWorkingDirectory(str(root))
        py = sys.executable

        args = [
            "-m",
            "bee.cli",
            "record",
            "--url",
            url,
            "--out",
            str(recording),
            "--browser",
            browser,
        ]
        self._record_project_dir = project_dir
        self._recording_path = recording

        # Conexiones correctas (estos métodos EXISTEN en la clase).
        self.proc.finished.connect(self._on_record_finished)
        self.proc.readyReadStandardOutput.connect(self._on_proc_out)
        self.proc.readyReadStandardError.connect(self._on_proc_err)
        self.proc.errorOccurred.connect(self._on_proc_error)

        self.proc.start(py, args)

    # ---------------- QProcess slots ----------------
    def _on_proc_out(self):
        if not self.proc:
            return
        data = bytes(self.proc.readAllStandardOutput()).decode("utf-8", errors="replace")
        if data:
            self._proc_out += data
            txt = data.strip()
            if txt and hasattr(self, "status") and isValid(self.status):
                self.status.setText(txt[-200:])

    def _on_proc_err(self):
        if not self.proc:
            return
        data = bytes(self.proc.readAllStandardError()).decode("utf-8", errors="replace")
        if data:
            self._proc_err += data
            txt = data.strip()
            if txt and hasattr(self, "status") and isValid(self.status):
                self.status.setText(txt[-200:])

    def _on_proc_error(self, *args):
        # No necesariamente fatal; sirve para diagnóstico rápido.
        try:
            if hasattr(self, "status") and isValid(self.status):
                self.status.setText(f"Error del proceso: {args}")
        except Exception:
            pass

    def _cleanup_proc(self):
        try:
            if self.proc:
                self.proc.deleteLater()
        except Exception:
            pass
        self.proc = None

    def _on_record_finished(self, exit_code: int, exit_status: QProcess.ExitStatus):
        """
        Slot de QProcess.finished(exitCode:int, exitStatus:QProcess.ExitStatus)
        """
        if getattr(self, "_closing", False):
            self._cleanup_proc()
            return

        try:
            if hasattr(self, "btn_start") and isValid(self.btn_start):
                self.btn_start.setEnabled(True)
        except Exception:
            pass

        project_dir = self._record_project_dir
        recording = self._recording_path

        ok = (exit_code == 0) and recording and Path(recording).exists()

        if not ok:
            log_tail = ""
            log_path = ""
            try:
                if project_dir:
                    logs_dir = Path(project_dir) / "outputs" / "logs"
                    candidates = list(logs_dir.glob("record_error_*.txt"))
                    if candidates:
                        latest = max(candidates, key=lambda p: p.stat().st_mtime)
                        log_path = str(latest)
                        lns = latest.read_text(encoding="utf-8", errors="ignore").splitlines()
                        log_tail = "\n".join(lns[-80:])
            except Exception:
                pass

            tail = (self._proc_err.strip() or self._proc_out.strip())
            tail = tail[-1500:] if tail else ""

            msg_parts = [f"No se pudo grabar. Exit code: {exit_code} (status={exit_status})"]
            if tail:
                msg_parts.append("\nDetalles (stdout/stderr):\n" + tail)
            if log_path:
                msg_parts.append("\nLog: " + log_path + "\n\n" + log_tail)

            QMessageBox.critical(self, "Error", "\n\n".join(msg_parts))

            try:
                if hasattr(self, "status") and isValid(self.status):
                    self.status.setText("")
            except Exception:
                pass

            self._cleanup_proc()
            return

        try:
            if hasattr(self, "status") and isValid(self.status):
                self.status.setText("Grabación lista. Abriendo Mi proyectos…")
        except Exception:
            pass

        # Limpieza del proceso y navegación al dashboard de proyectos
        self._cleanup_proc()
        focus = project_dir.name if project_dir else None
        self.show_projects_page(focus_project=focus)
        return

    # ---------------- Editor open ----------------
    def _open_editor(self, *, project_dir: Path, recording: Optional[Path]):
        """Abre el editor de pasos de forma tolerante a distintas firmas."""
        # Cierra editor previo si existe
        try:
            if self._editor and isValid(self._editor):
                self._editor.close()
        except Exception:
            pass

        editor = None
        # Intentos de firma más comunes
        try:
            editor = StepEditorWindow(project_dir=project_dir, recording=recording)
        except TypeError:
            try:
                editor = StepEditorWindow(project_dir, recording)
            except TypeError:
                try:
                    editor = StepEditorWindow(project_dir=project_dir)
                    if recording and hasattr(editor, "load_recording"):
                        editor.load_recording(recording)
                except TypeError:
                    editor = StepEditorWindow()

                    # Best-effort: invocar métodos si existen
                    if hasattr(editor, "load_project"):
                        try:
                            editor.load_project(project_dir)
                        except Exception:
                            pass
                    if recording and hasattr(editor, "load_recording"):
                        try:
                            editor.load_recording(recording)
                        except Exception:
                            pass
                    if recording and hasattr(editor, "open_recording"):
                        try:
                            editor.open_recording(recording)
                        except Exception:
                            pass

        self._editor = editor
        try:
            self._editor.show()
            self._editor.raise_()
            self._editor.activateWindow()
        except Exception:
            pass

    # ---------------- Window lifecycle ----------------
    def closeEvent(self, event):
        self._closing = True

        def _stop(p: Optional[QProcess]):
            try:
                if p and p.state() != QProcess.NotRunning:
                    p.terminate()
                    p.waitForFinished(1200)
                    if p.state() != QProcess.NotRunning:
                        p.kill()
            except Exception:
                pass

        _stop(self.proc)
        _stop(self.gen_proc)
        _stop(self.run_proc)

        self._cleanup_proc()
        super().closeEvent(event)
def main():
    app = QApplication(sys.argv)
    try:
        app.setFont(QFont("Verdana", 10))
    except Exception:
        pass
    w = Wizard()
    w.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()