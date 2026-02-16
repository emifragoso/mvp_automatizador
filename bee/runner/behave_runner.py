from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Optional


def run(project_dir: Path, features: str = "features", log_path: Optional[Path] = None) -> int:
    """
    Ejecuta Behave y escribe el log EN VIVO (línea por línea).
    Esto te deja ver exactamente en qué step se cae antes de cerrar el navegador.
    """
    # Flags útiles para depurar (salida directa)
    cmd = ["behave", features, "--no-capture", "--no-capture-stderr", "-f", "plain"]

    # Permite pasar args extra sin cambiar la firma:
    #   set BEE_BEHAVE_ARGS=--tags @smoke --show-timings
    extra = os.environ.get("BEE_BEHAVE_ARGS", "").strip()
    if extra:
        cmd.extend(extra.split())

    env = os.environ.copy()
    env.setdefault("PYTHONUNBUFFERED", "1")  # flush en prints dentro de steps

    log_fh = None
    try:
        if log_path:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            log_fh = log_path.open("w", encoding="utf-8", errors="replace")

        proc = subprocess.Popen(
            cmd,
            cwd=str(project_dir),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,  # line-buffered
            env=env,
        )

        assert proc.stdout is not None
        for line in proc.stdout:
            if log_fh:
                log_fh.write(line)
                log_fh.flush()
            else:
                print(line, end="")

        rc = proc.wait()

        if log_fh:
            log_fh.write(f"\n[behave_runner] exit_code={rc}\n")
            log_fh.flush()

        return rc

    except FileNotFoundError as e:
        # Por si no encuentra "behave" en PATH
        msg = f"[behave_runner] ERROR: {e}\n"
        if log_fh:
            log_fh.write(msg)
            log_fh.flush()
        else:
            print(msg, end="")
        return 127

    finally:
        if log_fh:
            log_fh.close()
