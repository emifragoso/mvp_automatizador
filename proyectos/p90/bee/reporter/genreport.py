from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import List, Optional


def _escape_html(s: str) -> str:
    return (
        (s or "")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


@dataclass
class GenReport:
    """
    Minimal report generator.

    Always generates HTML.
    Generates PDF if reportlab is installed.

    Outputs (per project):
      - outputs/report/index.html                 (stable latest)
      - outputs/report/archive/report_<ts>.html   (archive)
      - outputs/report/latest.pdf                 (stable latest) [optional]
      - outputs/report/archive/report_<ts>.pdf    (archive) [optional]
    """
    project_dir: Path

    def _evidences(self) -> Path:
        return self.project_dir / "outputs" / "evidences"

    def _logs(self) -> Path:
        return self.project_dir / "outputs" / "logs"

    def _report_latest_dir(self) -> Path:
        return self.project_dir / "outputs" / "report"

    def _report_archive_dir(self) -> Path:
        return self.project_dir / "outputs" / "report" / "archive"

    def ensure_dirs(self) -> None:
        self._evidences().mkdir(parents=True, exist_ok=True)
        self._logs().mkdir(parents=True, exist_ok=True)
        self._report_latest_dir().mkdir(parents=True, exist_ok=True)
        self._report_archive_dir().mkdir(parents=True, exist_ok=True)

    def _collect_images(self) -> List[Path]:
        ev = self._evidences()
        if not ev.exists():
            return []
        return sorted(
            list(ev.glob("*.png")) + list(ev.glob("*.jpg")) + list(ev.glob("*.jpeg")),
            key=lambda p: p.name,
        )

    def _collect_log_snippets(self, max_files: int = 5, max_lines: int = 60) -> str:
        logs_dir = self._logs()
        if not logs_dir.exists():
            return ""
        files = sorted(logs_dir.glob("*.txt"), key=lambda p: p.stat().st_mtime, reverse=True)[:max_files]
        out = []
        for f in files:
            try:
                lines = f.read_text(encoding="utf-8", errors="ignore").splitlines()[-max_lines:]
                out.append(f"--- {f.name} (last {min(max_lines, len(lines))} lines) ---\n" + "\n".join(lines))
            except Exception:
                continue
        return "\n\n".join(out)

    def generate(self, title: Optional[str] = None) -> dict:
        self.ensure_dirs()
        ts = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        title = title or f"BEE Report - {ts}"

        images = self._collect_images()
        log_text = self._collect_log_snippets()

        latest_dir = self._report_latest_dir()
        archive_dir = self._report_archive_dir()

        html_latest = latest_dir / "index.html"
        html_archive = archive_dir / f"report_{ts}.html"

        def render_html(rel_prefix: str) -> str:
            def img_block(p: Path) -> str:
                return f"""
                <div class=\"card\">
                  <div class=\"cap\">{_escape_html(p.name)}</div>
                  <a href=\"{rel_prefix}/{_escape_html(p.name)}\" target=\"_blank\">
                    <img src=\"{rel_prefix}/{_escape_html(p.name)}\" />
                  </a>
                </div>
                """

            imgs_html = "\n".join(img_block(p) for p in images) if images else "<p>No evidence images found.</p>"

            logs_html = ""
            if log_text.strip():
                logs_html = f"""
                <h2>Logs (snippets)</h2>
                <pre class=\"logs\">{_escape_html(log_text)}</pre>
                """

            return f"""<!doctype html>
<html lang=\"es\">
<head>
  <meta charset=\"utf-8\" />
  <title>{_escape_html(title)}</title>
  <style>
    body {{ font-family: Arial, sans-serif; margin: 24px; color: #111; }}
    h1 {{ margin: 0 0 8px 0; }}
    .meta {{ color: #555; margin-bottom: 18px; }}
    .grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(320px, 1fr)); gap: 14px; }}
    .card {{ border: 1px solid #ddd; border-radius: 8px; padding: 10px; }}
    .cap {{ font-size: 12px; color: #333; margin-bottom: 8px; word-break: break-all; }}
    img {{ max-width: 100%; height: auto; border-radius: 6px; }}
    .logs {{ background: #0f172a; color: #e2e8f0; padding: 12px; border-radius: 8px; overflow-x: auto; }}
    .small {{ font-size: 12px; }}
  </style>
</head>
<body>
  <h1>{_escape_html(title)}</h1>
  <div class=\"meta small\">Generado: {ts} | Evidencias: {len(images)}</div>

  <h2>Evidencias</h2>
  <div class=\"grid\">
    {imgs_html}
  </div>

  {logs_html}
</body>
</html>
"""

        # latest report lives in outputs/report/, so evidences is ../evidences
        html_latest.write_text(render_html("../evidences"), encoding="utf-8")

        # archive lives in outputs/report/archive/, so evidences is ../../evidences
        html_archive.write_text(render_html("../../evidences"), encoding="utf-8")

        out = {
            "html_latest": str(html_latest),
            "html_archive": str(html_archive),
            "pdf_latest": None,
            "pdf_archive": None,
        }

        # Optional PDF
        try:
            from reportlab.lib.pagesizes import A4, landscape
            from reportlab.pdfgen import canvas
            from reportlab.lib.utils import ImageReader
        except Exception:
            return out

        pdf_latest = latest_dir / "latest.pdf"
        pdf_archive = archive_dir / f"report_{ts}.pdf"

        def write_pdf(pdf_path: Path):
            c = canvas.Canvas(str(pdf_path), pagesize=landscape(A4))
            w, h = landscape(A4)
            c.setFont("Helvetica-Bold", 18)
            c.drawString(30, h - 40, title)
            c.setFont("Helvetica", 10)
            c.drawString(30, h - 58, f"Generado: {ts} | Evidencias: {len(images)}")

            for idx, img in enumerate(images, start=1):
                c.setFont("Helvetica-Bold", 12)
                c.drawString(30, h - 90, f"{idx:02d}. {img.name}")
                max_w = w - 60
                max_h = h - 140
                try:
                    ir = ImageReader(str(img))
                    iw, ih = ir.getSize()
                    scale = min(max_w / iw, max_h / ih)
                    dw, dh = iw * scale, ih * scale
                    c.drawImage(ir, 30, h - 120 - dh, width=dw, height=dh, preserveAspectRatio=True, mask="auto")
                except Exception:
                    c.setFont("Helvetica", 10)
                    c.drawString(30, h - 120, "No se pudo renderizar la imagen en PDF.")
                c.showPage()
                c.setFont("Helvetica-Bold", 18)
                c.drawString(30, h - 40, title)
                c.setFont("Helvetica", 10)
                c.drawString(30, h - 58, f"Generado: {ts} | Evidencias: {len(images)}")

            c.save()

        write_pdf(pdf_latest)
        write_pdf(pdf_archive)
        out["pdf_latest"] = str(pdf_latest)
        out["pdf_archive"] = str(pdf_archive)
        return out
