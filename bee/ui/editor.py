from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QFileDialog, QMessageBox,
    QListWidget, QListWidgetItem, QPushButton, QVBoxLayout, QHBoxLayout,
    QLabel, QLineEdit, QComboBox, QFormLayout, QGroupBox,
    QSplitter, QInputDialog, QPlainTextEdit
)

ACTIONS = ["navigate", "click", "fill", "select", "check", "uncheck"]
LOCATOR_KINDS = ["css", "xpath"]

def _pretty_step(s: Dict[str, Any], idx: int) -> str:
    a = s.get("action", "step")
    name = s.get("name", "")
    if a == "navigate":
        return f"{idx:02d}. {a}: {s.get('url','')}"
    if s.get("value") and a in ("fill","select"):
        return f"{idx:02d}. {a}: {name} = {s.get('value')}"
    return f"{idx:02d}. {a}: {name}"

def _ensure_dict(x) -> Dict[str, Any]:
    return x if isinstance(x, dict) else {}

class StepEditor(QWidget):
    def __init__(self):
        super().__init__()

        self.current_index: Optional[int] = None
        self.steps: List[Dict[str, Any]] = []

        self.action_cb = QComboBox()
        self.action_cb.addItems(ACTIONS)

        self.name_le = QLineEdit()
        self.url_le = QLineEdit()
        self.value_le = QLineEdit()

        self.primary_kind_cb = QComboBox()
        self.primary_kind_cb.addItems(LOCATOR_KINDS)
        self.primary_value_le = QLineEdit()

        self.fallbacks_te = QPlainTextEdit()
        self.fallbacks_te.setPlaceholderText(
            "One fallback per line, format: kind|value\n"
            "Example: css|[aria-label=\"Search\"]\n"
            "Example: xpath|//*[@id=\"q\"]"
        )

        self.candidates_te = QPlainTextEdit()
        self.candidates_te.setReadOnly(True)

        form = QFormLayout()
        form.addRow("Action", self.action_cb)
        form.addRow("Name", self.name_le)
        form.addRow("URL (navigate)", self.url_le)
        form.addRow("Value (fill/select)", self.value_le)

        loc_box = QGroupBox("Primary locator")
        loc_form = QFormLayout()
        loc_form.addRow("Kind", self.primary_kind_cb)
        loc_form.addRow("Value", self.primary_value_le)
        loc_box.setLayout(loc_form)

        fb_box = QGroupBox("Fallback locators")
        fb_layout = QVBoxLayout()
        fb_layout.addWidget(self.fallbacks_te)
        fb_box.setLayout(fb_layout)

        cand_box = QGroupBox("All candidates (read-only)")
        cand_layout = QVBoxLayout()
        cand_layout.addWidget(self.candidates_te)
        cand_box.setLayout(cand_layout)

        self.apply_btn = QPushButton("Apply changes to step")
        self.apply_btn.clicked.connect(self.apply_changes)

        layout = QVBoxLayout()
        layout.addLayout(form)
        layout.addWidget(loc_box)
        layout.addWidget(fb_box)
        layout.addWidget(cand_box)
        layout.addWidget(self.apply_btn)
        self.setLayout(layout)

    def bind(self, steps: List[Dict[str, Any]]):
        self.steps = steps
        self.current_index = None
        self.clear()

    def clear(self):
        self.action_cb.setCurrentIndex(0)
        self.name_le.setText("")
        self.url_le.setText("")
        self.value_le.setText("")
        self.primary_kind_cb.setCurrentIndex(0)
        self.primary_value_le.setText("")
        self.fallbacks_te.setPlainText("")
        self.candidates_te.setPlainText("")
        self.current_index = None

    def load_step(self, idx: int):
        if idx < 0 or idx >= len(self.steps):
            self.clear()
            return
        self.current_index = idx
        s = self.steps[idx]

        action = s.get("action", "click")
        self.action_cb.setCurrentText(action if action in ACTIONS else "click")
        self.name_le.setText(s.get("name", "") or "")
        self.url_le.setText(s.get("url", "") or "")
        self.value_le.setText("" if s.get("value") is None else str(s.get("value")))

        primary = _ensure_dict(s.get("primary"))
        pk = primary.get("kind", "css")
        self.primary_kind_cb.setCurrentText(pk if pk in LOCATOR_KINDS else "css")
        self.primary_value_le.setText(primary.get("value","") or "")

        fallbacks = s.get("fallbacks") or []
        lines = []
        for fb in fallbacks:
            fb = _ensure_dict(fb)
            k = fb.get("kind","")
            v = fb.get("value","")
            if k and v:
                lines.append(f"{k}|{v}")
        self.fallbacks_te.setPlainText("\n".join(lines))

        candidates = s.get("candidates") or []
        self.candidates_te.setPlainText(json.dumps(candidates, indent=2, ensure_ascii=False))

    def apply_changes(self):
        if self.current_index is None:
            return
        idx = self.current_index
        s = self.steps[idx]

        s["action"] = self.action_cb.currentText()
        s["name"] = self.name_le.text().strip()
        url = self.url_le.text().strip()
        val = self.value_le.text()

        if s["action"] == "navigate":
            s["url"] = url
        else:
            s["url"] = s.get("url")

        if s["action"] in ("fill","select"):
            s["value"] = val
        else:
            if s["action"] in ("click","check","uncheck"):
                s["value"] = None

        primary = s.get("primary") or {}
        primary["kind"] = self.primary_kind_cb.currentText()
        primary["value"] = self.primary_value_le.text().strip()
        s["primary"] = primary

        parsed = []
        raw = self.fallbacks_te.toPlainText().strip()
        if raw:
            for line in raw.splitlines():
                line = line.strip()
                if not line or "|" not in line:
                    continue
                k, v = line.split("|", 1)
                k = k.strip()
                v = v.strip()
                if k in LOCATOR_KINDS and v:
                    parsed.append({"kind": k, "value": v, "score": 999, "meta": {"source": "manual"}})
        s["fallbacks"] = parsed

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("BEE Step Editor (MVP)")
        self.resize(1150, 760)

        self.recording_path: Optional[Path] = None
        self.steps: List[Dict[str, Any]] = []

        self.list = QListWidget()
        self.list.currentRowChanged.connect(self.on_select)

        self.btn_up = QPushButton("Move up")
        self.btn_down = QPushButton("Move down")
        self.btn_add = QPushButton("Add step")
        self.btn_dup = QPushButton("Duplicate")
        self.btn_del = QPushButton("Delete")

        self.btn_up.clicked.connect(self.move_up)
        self.btn_down.clicked.connect(self.move_down)
        self.btn_add.clicked.connect(self.add_step)
        self.btn_dup.clicked.connect(self.duplicate_step)
        self.btn_del.clicked.connect(self.delete_step)

        left_controls = QHBoxLayout()
        for b in (self.btn_up, self.btn_down, self.btn_add, self.btn_dup, self.btn_del):
            left_controls.addWidget(b)

        left = QWidget()
        left_layout = QVBoxLayout()
        left_layout.addWidget(QLabel("Steps"))
        left_layout.addWidget(self.list)
        left_layout.addLayout(left_controls)
        left.setLayout(left_layout)

        self.editor = StepEditor()
        self.editor.bind(self.steps)

        splitter = QSplitter()
        splitter.addWidget(left)
        splitter.addWidget(self.editor)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 2)

        root = QWidget()
        root_layout = QVBoxLayout()
        root_layout.addWidget(splitter)
        root.setLayout(root_layout)
        self.setCentralWidget(root)

        self._build_menu()

    def _build_menu(self):
        file_menu = self.menuBar().addMenu("&File")

        act_open = QAction("Open recording JSON…", self)
        act_open.triggered.connect(self.open_recording_dialog)
        file_menu.addAction(act_open)

        act_save = QAction("Save", self)
        act_save.triggered.connect(self.save_recording)
        file_menu.addAction(act_save)

        act_save_as = QAction("Save as…", self)
        act_save_as.triggered.connect(self.save_recording_as)
        file_menu.addAction(act_save_as)

        file_menu.addSeparator()

        act_export = QAction("Export: feature + selectors…", self)
        act_export.triggered.connect(self.export_artifacts)
        file_menu.addAction(act_export)

        file_menu.addSeparator()

        act_quit = QAction("Quit", self)
        act_quit.triggered.connect(self.close)
        file_menu.addAction(act_quit)

        help_menu = self.menuBar().addMenu("&Help")
        act_about = QAction("About", self)
        act_about.triggered.connect(self.about)
        help_menu.addAction(act_about)

    def about(self):
        QMessageBox.information(
            self,
            "About",
            "BEE Step Editor (MVP)\n\n"
            "- Open a recording JSON\n"
            "- Reorder steps (Move up/down)\n"
            "- Edit step fields and locators\n"
            "- Export Gherkin + selector map\n"
        )

    def refresh_list(self, select: Optional[int] = None):
        self.list.blockSignals(True)
        self.list.clear()
        for i, s in enumerate(self.steps):
            self.list.addItem(QListWidgetItem(_pretty_step(s, i)))
        self.list.blockSignals(False)
        if select is not None and 0 <= select < len(self.steps):
            self.list.setCurrentRow(select)
        elif self.steps:
            self.list.setCurrentRow(0)
        else:
            self.editor.clear()

    def on_select(self, row: int):
        if row < 0 or row >= len(self.steps):
            self.editor.clear()
            return
        self.editor.load_step(row)
        try:
            self.editor.apply_btn.clicked.disconnect()
        except Exception:
            pass
        self.editor.apply_btn.clicked.connect(self._apply_and_refresh)

    def _apply_and_refresh(self):
        row = self.list.currentRow()
        self.editor.apply_changes()
        self.refresh_list(select=row)

    # Public helper for launcher
    def load_recording_file(self, path: Path):
        p = Path(path)
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            if not isinstance(data, list):
                raise ValueError("Recording JSON must be a list of steps.")
        except Exception as e:
            QMessageBox.critical(self, "Error", f"Failed to open recording:\n{e}")
            return
        self.recording_path = p
        self.steps = data
        self.editor.bind(self.steps)
        self.refresh_list(select=0)
        self.statusBar().showMessage(f"Loaded: {p}", 5000)

    def open_recording_dialog(self):
        path, _ = QFileDialog.getOpenFileName(self, "Open recording JSON", "", "JSON files (*.json)")
        if not path:
            return
        self.load_recording_file(Path(path))

    def save_recording(self):
        if not self.recording_path:
            return self.save_recording_as()
        try:
            self.recording_path.write_text(json.dumps(self.steps, indent=2, ensure_ascii=False), encoding="utf-8")
            self.statusBar().showMessage(f"Saved: {self.recording_path}", 5000)
        except Exception as e:
            QMessageBox.critical(self, "Error", f"Failed to save:\n{e}")

    def save_recording_as(self):
        path, _ = QFileDialog.getSaveFileName(self, "Save recording JSON as", "", "JSON files (*.json)")
        if not path:
            return
        self.recording_path = Path(path)
        self.save_recording()

    def add_step(self):
        action, ok = QInputDialog.getItem(self, "New step", "Action", ACTIONS, 1, False)
        if not ok:
            return
        step = {"action": action, "name": "New step", "value": None, "url": None, "primary": None, "fallbacks": [], "candidates": [], "meta": {}}
        if action == "navigate":
            step["name"] = "Navigate"
            step["url"] = "https://"
        elif action in ("fill","select"):
            step["value"] = ""
        self.steps.append(step)
        self.refresh_list(select=len(self.steps)-1)

    def duplicate_step(self):
        row = self.list.currentRow()
        if row < 0 or row >= len(self.steps):
            return
        dup = json.loads(json.dumps(self.steps[row]))  # deep copy
        self.steps.insert(row+1, dup)
        self.refresh_list(select=row+1)

    def delete_step(self):
        row = self.list.currentRow()
        if row < 0 or row >= len(self.steps):
            return
        if QMessageBox.question(self, "Delete", "Delete selected step?") != QMessageBox.Yes:
            return
        self.steps.pop(row)
        self.refresh_list(select=max(0, row-1))

    def move_up(self):
        row = self.list.currentRow()
        if row <= 0:
            return
        self.steps[row-1], self.steps[row] = self.steps[row], self.steps[row-1]
        self.refresh_list(select=row-1)

    def move_down(self):
        row = self.list.currentRow()
        if row < 0 or row >= len(self.steps)-1:
            return
        self.steps[row+1], self.steps[row] = self.steps[row], self.steps[row+1]
        self.refresh_list(select=row+1)

    def export_artifacts(self):
        if not self.steps:
            QMessageBox.warning(self, "No steps", "Load a recording first.")
            return

        folder = QFileDialog.getExistingDirectory(self, "Select project folder (contains features/)")
        if not folder:
            return
        proj = Path(folder)

        feature_path, _ = QFileDialog.getSaveFileName(
            self,
            "Save feature file as",
            str(proj / "features" / "recorded.feature"),
            "Feature files (*.feature)"
        )
        if not feature_path:
            return

        feature_name, ok = QInputDialog.getText(self, "Feature name", "Feature name:", text="Recorded web flow")
        if not ok:
            return
        feature_name = feature_name.strip() or "Recorded web flow"

        selectors = {}
        for s in self.steps:
            if s.get("action") in ("click","fill","select","check","uncheck"):
                nm = s.get("name","element") or "element"
                selectors[nm] = {"primary": s.get("primary"), "fallbacks": s.get("fallbacks", [])}

        try:
            (proj / "bee_selectors.json").write_text(json.dumps(selectors, indent=2, ensure_ascii=False), encoding="utf-8")

            from ..generator.gherkin import steps_to_gherkin, write_feature
            content = steps_to_gherkin(self.steps, feature_name=feature_name)
            write_feature(Path(feature_path), content)

            QMessageBox.information(self, "Export complete", f"Wrote:\n- {feature_path}\n- {proj / 'bee_selectors.json'}")
        except Exception as e:
            QMessageBox.critical(self, "Export failed", str(e))


def main():
    app = QApplication([])
    w = MainWindow()
    w.show()
    app.exec()


if __name__ == "__main__":
    main()
