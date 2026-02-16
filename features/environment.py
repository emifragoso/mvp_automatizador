"""
Behave hooks (PATCH).
Integra este archivo en tu proyecto (o mergea los hooks en tu environment.py existente).

Flags:
  - BEE_KEEP_BROWSER_OPEN=1  -> no cierra el navegador al terminar el escenario (ideal para depurar)
  - BEE_PAUSE_AT_END=1       -> pausa al final del escenario (segundos definidos abajo)
"""
import os
import time


PAUSE_SECONDS = int(os.getenv("BEE_PAUSE_SECONDS", "12"))


def after_scenario(context, scenario):
    # Pausa opcional para ver la pantalla final aunque el escenario termine OK.
    if os.getenv("BEE_PAUSE_AT_END") == "1":
        time.sleep(PAUSE_SECONDS)

    # Mantener abierto el navegador para debug visual (no hacer quit).
    if os.getenv("BEE_KEEP_BROWSER_OPEN") == "1":
        return

    drv = getattr(context, "driver", None)
    if drv:
        try:
            drv.quit()
        except Exception:
            pass
