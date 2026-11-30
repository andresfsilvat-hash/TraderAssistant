# Supervisor NVIDIA V5 — cinco predicciones independientes

**Implementación experimental, sin órdenes, sin despliegue automático en TrueNAS.**

## Diseño

- Se usa UN contenedor supervisor y la API existente `/api/alpaca/live`.
- El supervisor reutiliza `quote_points` IEX (serie mid bid/ask en intervalos
  aproximados de 5 s) y el último bid/ask. No se abre otro WebSocket.
- Cada horizonte 30, 45, 60, 120, 300 s calcula su propia tendencia, impulso
  y umbral con su ventana histórica. Sus resultados pueden diferir.
- Si faltan puntos, hay latencia o señal insuficiente, el pronóstico es ESPERAR.
- Las decisiones se guardan antes de observar cualquier resultado. No se
  recalculan ni corrigen retrospectivamente.
- El supervisor puede iniciar UN nuevo grupo de decisiones por bloque de 30 s,
  aunque tenga vencimientos previos pendientes. NO reutiliza su dirección.
- La entrada simulada se programa 10 s después de cada grupo. Las cinco
  evaluaciones comparten la entrada, pero cada una tiene su dirección y fin.
- Se mide el mid bid/ask IEX hasta 6 s después de entrada y vencimiento;
  cuando falta precio válido, se marca NO_EVALUABLE. Es una limitación del
  muestreo HTTP, **no** una ejecución exactamente al segundo.
- La migración SQLite conserva la tabla y resultados existentes y agrega dos
  columnas opcionales por horizonte (`direccion_predicha`,
  `evidencia_horizonte_json`). Históricos anteriores siguen usando la
  dirección original de la tabla eventos.
- Se agrega `salud_feed` (una muestra de hasta 30s por bloque) para
  retraso de proveedor y recepción, reconexiones y disponibilidad.
- El informe JSON en dataset incluye la cola abierta (máximo 100 entradas
  visibles), últimos 15 resultados, resumen por vencimiento y muestras de
  calidad. Se refresca aproximadamente cada 30 s.
- `supervisor/patrones_nvda.py` permite clasificar recurrencia por duración,
  dirección y firma descriptiva del patrón, con intervalos de repetición.
- El motor original del panel `nvda_demo_v5.py` NO ha sido modificado.
  Las estadísticas del panel anterior **no** son los resultados del supervisor
  independiente. No existe conexión operativa con IQ Option.

## Qué significa y qué NO significa

Esto es un **prototipo medible**: la dirección de cada horizonte se calcula de
forma independiente antes del vencimiento. No existe aún prueba fuera de
muestra de que el método tenga ventaja predictiva. No es suficiente ejecutar
las pruebas unitarias para declarar una estrategia rentable. Los umbrales y
ponderaciones son hipótesis no entrenadas ni validadas; las tasas de acierto
solo pueden calcularse con observaciones reales posteriores al cambio.

Las cinco evaluaciones de un grupo están correlacionadas; no son cinco
observaciones independientes para inferencia estadística.

## Pruebas y despliegue

```bash
python -m unittest discover -s tests -p 'test_*supervisor*.py' -v
python -m supervisor.auditoria_predictiva /ruta/supervisor_nvda.sqlite3
python -m supervisor.patrones_nvda /ruta/supervisor_nvda.sqlite3
```

Ningún contenedor adicional, puerto público ni credencial nueva.
**No actualizar el supervisor TrueNAS hasta autorizar explícitamente un
despliegue controlado con respaldo o snapshot del SQLite y un plan de vuelta
atrás.**
