# Supervisor NVDA — fase piloto (Alpaca IEX)

## Estado y alcance

Código experimental para observación, **no instalado automáticamente** por añadirlo a GitHub.
Solo NVDA, solo datos Alpaca IEX, sin credenciales del broker ni órdenes,
sin IQ Option y sin modificación de la estrategia de TraderAssistant V5.
No interpreta aciertos IEX como ganancias reales.

El programa `supervisor/daemon_nvda.py` consulta en la red privada los endpoints
`/api/alpaca/live` y `/api/v5/demo`. Cuando aparece una hipótesis NVDA
con identificador y entrada programada, crea **cinco evaluaciones de la misma
hipótesis**: 30, 45, 60, 120 y 300 segundos. Utiliza el punto medio bid/ask
IEX con hora del proveedor y recepción fresca, con tolerancia máxima de
6 segundos después de cada momento objetivo; de faltar precio, marca
`NO_EVALUABLE`. Todos los tiempos se guardan en UTC.

La señal original sigue respetando el vencimiento escogido manualmente
en el panel. Los cinco horizontes de este supervisor son **observaciones
estadísticas paralelas**, no cinco operaciones ni recomendaciones.
Las métricas por horizonte comparten hipótesis originales y no deben
tratarse como ensayos independientes.

## Archivos

- `supervisor/daemon_nvda.py`: adquisición, evaluación y almacenamiento SQLite
- `supervisor/importar_nvda.py`: importación idempotente del historial JSON previo
- `supervisor/registro.py`: registro experimental de señales para futuras extensiones
- `tests/test_supervisor_daemon_nvda.py`: pruebas de cinco horizontes
- `tests/test_importar_nvda_supervisor.py`: pruebas de importación

## Pruebas antes de activar

En la raíz del repositorio:

```bash
python -m unittest discover -s tests -p 'test_*supervisor*.py' -v
```

Este comando debe ejecutarse y aprobarse en la misma revisión que se desplegará.
Verificar también el calendario bursátil y la versión real de la imagen del NAS.
No activar en producción si no se ha comprobado que los endpoints devuelven
NVDA, `feed=IEX`, cotizaciones bid/ask y reloj `source=alpaca`.

## Ejecución piloto en red privada

Primero **crear un dataset hijo exclusivo**, por ejemplo
`/mnt/data_pool/TraderAssistant/registros/supervisor`, y configurar en TrueNAS
una **cuota de 20 GB** (no una reserva). Validar propietario, grupo, acceso
de escritura del UID/GID efectivo del contenedor y espacio libre del pool.
Evitar aplicar la cuota al dataset `registros` compartido con otros registros.
Configurar alertas de uso aproximadamente al 70% y 90% y snapshots/backups
probados. La cuota no sustituye las copias de seguridad.

En un entorno que tenga este código y alcance la API de la aplicación:

```bash
python -m supervisor.daemon_nvda \
  --base http://traderassistant:5174 \
  --db /data/supervisor_nvda.sqlite3 \
  --reporte /data/informe_nvda.json \
  --intervalo 1
```

`traderassistant` es **solo un nombre de servicio de ejemplo**: usar el
hostname comprobado en la red interna Docker de TrueNAS. Montar el dataset
exclusivo como `/data` con escritura y ejecutar el proceso con permisos
mínimos. No publicar la API ni el puerto de supervisor a Internet.
Es preferible un contenedor/servicio independiente con reinicio automático
a iniciar procesos desde el navegador.

La herramienta genera un resumen JSON en el primer ciclo de cada día UTC.
La base SQLite es la fuente completa para consultas posteriores. Consultar
`reporte(db)` para generar resúmenes adicionales. El proceso registra
errores sin claves, pero es imprescindible configurar seguimiento de salud.

**Importante:** las hipótesis actuales se emiten mediante el endpoint demo;
hay que comprobar que el servicio origine hipótesis aunque nadie abra
el navegador. El supervisor consulta ese endpoint continuamente y prueba
esta ruta, pero debe comprobarse durante una sesión de mercado real.

## Riesgos/criterios de aceptación

- Validar reloj bursátil oficial de Alpaca y cierres tempranos, sin datos
  obsoletos, para cada sesión; no forzar horarios fijos en Ecuador.
- Demostrar 5 horizontes por hipótesis y conteos que no dupliquen operaciones.
- Verificar calidad de marcas temporales y tratamiento `NO_EVALUABLE`.
- Confirmar persistencia de SQLite y del informe ante reinicios.
- Verificar que el proceso nuevo no bloquee ni ralentice la app existente.
- Probar importación anterior y rotación/archivo para evitar pérdida por
  límite de 1000 entradas en el JSON de la aplicación existente.
- Establecer copias de seguridad consistentes con SQLite en modo WAL.
- No habilitar órdenes reales ni modificar el motor predictivo.

**No declarar el sistema 24/7 operativo hasta realizar estas verificaciones
en TrueNAS.**
