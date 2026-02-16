from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

from .behave_steps import write_behave_files

DEFAULT_CONFIG = {
    "name": "BEE Project",
    "platform": "web",
    "engine": "selenium",
    "language": "python",
    "bdd": "behave",
    "evidence_dir": "outputs/evidences",
    "logs_dir": "outputs/logs",
    "report_dir": "outputs/report",
    "report_archive_dir": "outputs/report/archive",
    "recordings_dir": "recordings",
}


def _sanitize_name(name: str) -> str:
    name = (name or "").strip()
    if not name:
        return "Project"
    name = re.sub(r"[^a-zA-Z0-9_-]+", "_", name)
    return name[:60].strip("_") or "Project"


def ensure_project_dirs(project_dir: Path) -> None:
    (project_dir / "outputs" / "evidences").mkdir(parents=True, exist_ok=True)
    (project_dir / "outputs" / "logs").mkdir(parents=True, exist_ok=True)
    (project_dir / "outputs" / "report").mkdir(parents=True, exist_ok=True)
    (project_dir / "outputs" / "report" / "archive").mkdir(parents=True, exist_ok=True)
    (project_dir / "recordings").mkdir(parents=True, exist_ok=True)


def _write_local_bee_runtime(project_dir: Path) -> None:
    """
    Optional: make the generated project self-contained by copying the core runtime pieces.
    Creates project_dir/bee/ with minimal runtime + reporter.
    """
    src_bee = Path(__file__).resolve().parents[1]  # .../bee
    dst_bee = project_dir / "bee"
    (dst_bee / "runtime").mkdir(parents=True, exist_ok=True)
    (dst_bee / "reporter").mkdir(parents=True, exist_ok=True)

    (dst_bee / "__init__.py").write_text("", encoding="utf-8")
    (dst_bee / "runtime" / "__init__.py").write_text("", encoding="utf-8")
    (dst_bee / "reporter" / "__init__.py").write_text("from .genreport import GenReport\n", encoding="utf-8")

    # Copy files from the framework (keeps them consistent and avoids hardcoded templates)
    shutil.copy2(src_bee / "runtime" / "browser.py", dst_bee / "runtime" / "browser.py")
    shutil.copy2(src_bee / "runtime" / "actions.py", dst_bee / "runtime" / "actions.py")
    shutil.copy2(src_bee / "reporter" / "genreport.py", dst_bee / "reporter" / "genreport.py")


def scaffold(project_dir: Path, name: str, platform: str = "web", engine: str = "selenium") -> Path:
    project_dir.mkdir(parents=True, exist_ok=True)
    ensure_project_dirs(project_dir)

    features_dir = project_dir / "features"
    features_dir.mkdir(parents=True, exist_ok=True)
    write_behave_files(features_dir)

    # If you want standalone projects, keep this copy enabled.
    # If you prefer smaller projects, you can comment this out.
    _write_local_bee_runtime(project_dir)

    cfg = dict(DEFAULT_CONFIG)
    cfg["name"] = name
    cfg["platform"] = platform
    cfg["engine"] = engine
    (project_dir / "bee.json").write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")

    (project_dir / "README.md").write_text(
        f"""# {name}

Proyecto generado por **BEE (MVP)**.

## Estructura clave
- `outputs/evidences/` → evidencias (screenshots)
- `outputs/logs/` → logs
- `outputs/report/` → reporte estable (último)
- `outputs/report/archive/` → histórico de reportes
- `recordings/` → grabaciones JSON
- `features/` → BDD (Behave)

## Ejecución sugerida

1) Graba:
- `python -m bee.cli record --url "https://example.com" --out recordings/flow.json --browser chrome`

2) Genera feature + selectors:
- `python -m bee.cli generate --recording recordings/flow.json --feature features/recorded.feature`

3) Corre Behave:
- `behave -f pretty`

Al finalizar, se genera el reporte en:
- `outputs/report/index.html`
""",
        encoding="utf-8",
    )

    return project_dir
