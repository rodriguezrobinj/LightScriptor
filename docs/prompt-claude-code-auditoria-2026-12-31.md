# Prompt para Claude Code · LightScriptor

Copia desde la siguiente línea en Claude Code, abierto en la raíz de LightScriptor.

---

Actúa como responsable de ingeniería de LightScriptor para Windows. **Implementa y verifica las correcciones de la auditoría del 31 de diciembre de 2026.** Ejecuta el trabajo completo por fases, desde la reproducción hasta la entrega local del EXE. El plan ya está definido. Evita reescrituras generales y cambios ajenos a los hallazgos.

## Antes de editar

Lee desde la raíz original, en este orden, `CLAUDE.md`, `docs/auditoria-2026-12-31.md`, `docs/auditoria-2026-12-31.csv` y **`docs/plan-remediacion-auditoria-2026-12-31.md`**. Aplica todos los criterios de cierre del plan. Consulta las notas de `.claude/modulos/` de cada área y las instrucciones locales de pruebas y compilación. Estos documentos pueden estar sin seguimiento y no aparecer en el worktree. Conserva su ruta original para leerlos y déjalos intactos.

Comprueba estado, rama, sesiones activas y espacio disponible. Usa un worktree propio y una rama `fix/auditoria-2026-12-31` conforme a las reglas del proyecto. Preserva el trabajo previo. No hagas stash, descartes, commits, push, PR, merge ni publicación. Usa datos sintéticos, perfiles temporales y proveedores simulados. No envíes manuscritos, uses cuentas de pago ni solicites secretos por chat.

## Ejecución

1. **BASE.** Registra la revisión actual y reproduce la campaña rápida. Compara con la referencia de 262 aprobados, ocho fallidos y dos bloqueados. Conserva la salida original. Confirma en el código qué problemas siguen presentes.
2. **DIST, FIRMA, LIC, DEP y PRIV.** Corrige guías y avisos. Implementa firma y comprobación de identidad en distribución y actualización, inventario de licencias verificable en ambos paquetes, revisión de Pillow, transparencia de envíos y limpieza segura de temporales. Revisa `.github/workflows/`, `LightScriptor.spec`, `installer/setup.iss`, `lnc/util/updater.py` y `lnc/ventana/translation/plan_view.py`. Conserva DPAPI, SHA-256 y atestaciones. Si falta infraestructura de firma, deja la integración probada con simulaciones y documenta exactamente qué falta para activarla.
3. **TRAD.** Revisa `lnc/motor/translate/meaning.py`, `lnc/ventana/translation/rows.py` y `benchmarks/evaluation/translation.py`. Resuelve la pérdida de negación e incertidumbre en la revisión. Haz visibles las pistas desde la lista, sin pedir una nueva traducción. Mide los 26 pares alterados y los controles sanos por separado. No ajustes reglas con el conjunto de reserva.
4. **PAR, ORT, OCR e IMG.** Corrige los cortes por sangría francesa, las transposiciones omitidas y la conservación de ilustraciones. Muestra los idiomas OCR disponibles y las imágenes pendientes de revisión. Comprueba el archivo exportado y las opciones de recuperación.
5. **PERF y UX.** Toma las medidas iniciales antes de modificar cada flujo. Optimiza solo problemas reproducidos. Repite las mismas mediciones tras los cambios y prueba la interfaz real, incluidos teclado, escalado, progreso y cancelación.
6. **Validación.** Ejecuta la fase 5 del plan. Si un recurso externo impide una comprobación, avanza con las demás y registra el bloqueo preciso. No conviertas pruebas omitidas en aprobadas.

Mantén la separación entre motor, sesión e interfaz. Ejecuta PyMuPDF en el proceso de trabajo. Conserva proyectos existentes, deshacer y rehacer, guardado seguro y funcionamiento sin conexión. Usa español natural en la interfaz. Evita reglas específicas para frases del corpus. No rebajes umbrales, elimines casos, amplíes excepciones ni sustituyas las referencias históricas para obtener resultados favorables.

## Pruebas y compilación

Desde el worktree, usa PowerShell y las herramientas fijadas en `requirements-dev.txt`. Crea una carpeta distinta por campaña. Esta función sirve para la medición inicial y final.

```powershell
$py = (Resolve-Path '../../../.venv/Scripts/python.exe').Path
$out = Join-Path $env:TEMP ("lightscriptor-audit-" + [guid]::NewGuid())
New-Item -ItemType Directory -Path $out | Out-Null
function Invoke-LightScriptorCampaign([string]$Level, [string]$Name) {
    & $py -X utf8 -m benchmarks.runner run --engine all --level $Level --seed 42017 --workers 2 --out (Join-Path $out $Name)
    Write-Output "Resultado de $Name = $LASTEXITCODE"
}
Invoke-LightScriptorCampaign quick antes
```

Para cada corrección reproduce primero el defecto con la prueba mínima. Amplía pruebas existentes cuando corresponda. Para cambios de conversión usa PDF sintético conforme a `/nuevo-caso-pdf`. Respeta el orden de entrega local.

1. Ejecuta solo las pruebas nuevas o ampliadas con `& $py test_convert.py --solo NOMBRE_REAL`. Confirma que fallaban antes y pasan después.
2. Ejecuta `/build-exe` desde el worktree y confirma el arranque del EXE y Chromium. No lances la suite completa ni `--cambios` antes de compilar.
3. Por el alcance transversal ejecuta `& $py -X utf8 test_convert.py --si-hace-falta` después de compilar. Distingue pruebas ejecutadas de resultados reutilizados. Si corriges un fallo, repite la prueba específica, recompila y vuelve a validar.
4. Ejecuta estas comprobaciones sin solapar las mediciones de rendimiento con la suite. Registra cada código de salida y explica los fallos.

```powershell
$ruff = (Select-String -Path requirements-dev.txt -Pattern '^ruff==').Line
$audit = (Select-String -Path requirements-dev.txt -Pattern '^pip-audit==').Line
uvx --from $ruff ruff check .
& $py -m pip check
uvx --from $audit pip-audit -r requirements.txt --no-deps --disable-pip
Invoke-LightScriptorCampaign quick despues
Invoke-LightScriptorCampaign standard estandar
git diff --check
git status --short
```

Audita también las dependencias resueltas del entorno. Revisa las salidas de las campañas incluso si terminan con código 1. Distingue los casos fallidos de una campaña incompleta. No sustituyas la validación del EXE, instalador y ZIP por pruebas en Python.

## Entrega

Mantén un registro breve por ID en `docs/resultado-auditoria-2026-12-31.md` dentro del worktree, suficiente para retomar el trabajo tras un cambio de sesión. Incluye evidencia antes y después, pruebas conservadas y qué protegen, rendimiento, verificaciones de distribución, riesgos residuales y bloqueos externos. Entrega las rutas del EXE, informe y resultados, los archivos modificados y una recomendación fundamentada sobre la publicación. Deja los cambios sin confirmar y espera instrucciones.
