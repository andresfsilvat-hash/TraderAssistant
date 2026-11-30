# Auditoría predictiva NVDA V5 — fase experimental

## Alcance y seguridad

Este trabajo no reemplaza ni modifica el motor `nvda_demo_v5.py`, su
interfaz ni el supervisor que funciona en TrueNAS. Se ejecuta **por separado**,
sin broker, sin credenciales, sin operaciones ni integración con IQ Option.

- `engine/nvda_filtro_experimental.py`: función pura
  `evaluar_candidato(candidato)`; permite `ESPERAR` si la concordancia de
  indicadores es insuficiente, faltan confirmaciones esenciales o existen
  discrepancias. Los umbrales son hipótesis de diseño, **no parámetros
  calibrados**. No transforma 80 o 100 puntos en probabilidades.
- `supervisor/auditoria_predictiva.py`: consulta solo lectura de SQLite
  `eventos` + `horizontes`. Reporta aciertos y fallos por duración,
  dirección, origen, pendientes vencidos y cantidad de candidatos únicos.
  Las cinco duraciones de una señal NO son cinco observaciones independientes.
- `tests/test_filtro_supervisor_experimental.py`: pruebas unitarias sin
  acceso al NAS.

## Ejecución segura, fuera del contenedor de producción

En una copia del repositorio y con permiso de lectura del archivo original:

```bash
python -m unittest discover -s tests -p 'test_*supervisor*.py' -v
python -m supervisor.auditoria_predictiva /ruta/supervisor_nvda.sqlite3
```

Si se accede mediante TrueNAS Work, usar un mecanismo de lectura autorizado y
no modificar permisos, bases de datos, contenedores ni rutas. La conexión usa
SQLite `mode=ro`, no crea registros. Para auditoría del histórico en un sistema
activo considerar un snapshot ZFS consistente o lectura con WAL presente.

## Criterio de comparación prospectiva

1. Obtener distribución histórica *de la estrategia existente*, incluyendo
   denominadores y señales independientes. **No cambiar la muestra histórica
   después de ver resultados.**
2. Para nuevos candidatos, guardar lado a lado la decisión original y
   `evaluar_candidato`. Guardar también los `ESPERAR`.
3. Evaluar precisión, cobertura, pérdida simulada y calibración por duración,
   dirección y horario. Separar entrenamiento y validación temporal; medir
   intervalos de confianza por eventos agrupados, no por cinco duraciones
   contadas como independientes.
4. Comparar en fechas futuras la variante con la línea base. No considerarla
   mejor solo porque produce menos señales o acierta en muestras pequeñas.
5. Nvidia Blitz de IQ Option es un instrumento distinto de NVDA IEX; sin
   precios de entrada/salida sincronizados, el resultado en IQ Option es
   **desconocido**, nunca una ganancia inferida de IEX.

No hay umbral de precisión aprobado para operaciones reales. No hay ejecución
automática en IQ Option ni habilitación para operar.
