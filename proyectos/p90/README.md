# p90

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
