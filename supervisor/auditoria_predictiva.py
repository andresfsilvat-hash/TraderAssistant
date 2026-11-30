"""Auditoría estadística de lectura exclusiva del SQLite del supervisor NVDA.

Ejemplo:
 python -m supervisor.auditoria_predictiva /data/supervisor_nvda.sqlite3

Sin escritura, sin credenciales ni conexión a broker. No mezclar resultados
Alpaca IEX con la ejecución, precios ni payouts de Nvidia Blitz/IQ Option.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3

VALIDOS = {"ACIERTO", "FALLO", "EMPATE", "PENDIENTE", "NO_EVALUABLE", "ESPERAR"}


def tasa(fila):
    aciertos, fallos = fila["ACIERTO"], fila["FALLO"]
    total = aciertos + fallos
    return round(100 * aciertos / total, 2) if total else None


def agrupar(filas, columna):
    grupos = {}
    for fila in filas:
        k = str(fila[columna])
        if k not in grupos:
            grupos[k] = {v: 0 for v in sorted(VALIDOS)}
        grupos[k][fila["resultado"]] += 1
    return {k: dict(v, tasa_acierto_pct=tasa(v),
                    evaluaciones_resueltas=v["ACIERTO"] + v["FALLO"])
            for k, v in sorted(grupos.items())}


def auditar(db, *, ahora=None):
    ahora = ahora or datetime.now(timezone.utc)
    db.row_factory = sqlite3.Row
    columnas = {r[1] for r in db.execute("PRAGMA table_info(horizontes)")}
    direccion = ("COALESCE(h.direccion_predicha,e.direccion)"
                 if "direccion_predicha" in columnas else "e.direccion")
    filas = [dict(r) for r in db.execute(f"""
        SELECT h.evento_id, {direccion} AS direccion, e.origen, e.entrada_utc,
               h.duracion, h.vencimiento_utc, h.resultado,
               h.entrada_precio, h.entrada_cotizada_utc,
               h.salida_precio, h.salida_cotizada_utc
        FROM horizontes h JOIN eventos e ON e.id=h.evento_id
        ORDER BY e.entrada_utc, h.duracion
    """)]
    if any(r["resultado"] not in VALIDOS for r in filas):
        raise ValueError("Estado desconocido en SQLite")
    # Auditoría de la duración observada, no solamente la duración programada.
    # IEX HTTP recibe una muestra con marca temporal del proveedor, que puede
    # llegar más tarde que el momento de entrada/vencimiento programado.
    desfases = []
    for r in filas:
        if not r["entrada_cotizada_utc"] or not r["salida_cotizada_utc"]:
            continue
        entrada_prog = datetime.fromisoformat(
            r["entrada_utc"].replace("Z", "+00:00"))
        salida_prog = datetime.fromisoformat(
            r["vencimiento_utc"].replace("Z", "+00:00"))
        entrada_obs = datetime.fromisoformat(
            r["entrada_cotizada_utc"].replace("Z", "+00:00"))
        salida_obs = datetime.fromisoformat(
            r["salida_cotizada_utc"].replace("Z", "+00:00"))
        if any(t.tzinfo is None for t in
               (entrada_prog, salida_prog, entrada_obs, salida_obs)):
            raise ValueError("Marca temporal sin zona")
        entrada_retraso = (entrada_obs - entrada_prog).total_seconds()
        salida_retraso = (salida_obs - salida_prog).total_seconds()
        intervalo_real = (salida_obs - entrada_obs).total_seconds()
        desfases.append({
            "evento_id": r["evento_id"],
            "duracion_programada_segundos": r["duracion"],
            "entrada_desfase_segundos": round(entrada_retraso, 3),
            "salida_desfase_segundos": round(salida_retraso, 3),
            "duracion_observada_segundos": round(intervalo_real, 3),
            "desvio_duracion_segundos": round(intervalo_real-r["duracion"], 3),
            "fuera_tolerancia": not (
                0 <= entrada_retraso <= 6 and 0 <= salida_retraso <= 6),
        })
    eventos = {r["evento_id"] for r in filas}
    totales = Counter(r["resultado"] for r in filas)
    resumen = {k: totales[k] for k in sorted(VALIDOS)}
    p = {key: sum(r["resultado"] == key for r in filas) for key in VALIDOS}
    # Cinco horizontes del mismo candidato no son muestras independientes.
    tardios = []
    for r in filas:
        if r["resultado"] != "PENDIENTE":
            continue
        vencimiento = datetime.fromisoformat(r["vencimiento_utc"].replace("Z", "+00:00"))
        if vencimiento.tzinfo is None:
            raise ValueError("Marca temporal sin zona")
        if (ahora - vencimiento.astimezone(timezone.utc)).total_seconds() > 6:
            tardios.append({"evento_id": r["evento_id"],
                            "duracion": r["duracion"],
                            "vencimiento_utc": r["vencimiento_utc"]})
    return {
        "fuente": "ALPACA_IEX_SIMULACION",
        "advertencia": "Sin equivalencia demostrada con Nvidia Blitz/IQ Option",
        "fecha_corte_utc": ahora.astimezone(timezone.utc).isoformat(),
        "candidatos_unicos": len(eventos),
        "evaluaciones": len(filas),
        "resultados": resumen,
        "tasa_global_evaluaciones_pct": tasa(p),
        "por_duracion_segundos": agrupar(filas, "duracion"),
        "por_direccion": agrupar(filas, "direccion"),
        "por_duracion_y_direccion": agrupar(
            [dict(r, duracion_direccion=f"{r['duracion']}/{r['direccion']}")
             for r in filas], "duracion_direccion"),
        "por_origen": agrupar(filas, "origen"),
        "pendientes_fuera_de_plazo": tardios,
        "auditoria_tiempos_cotizaciones": desfases,
        "nota_muestra": "Los horizontes de un mismo candidato están correlacionados; no contarlos como señales independientes.",
    }


def leer_solo_lectura(path):
    ruta = Path(path).expanduser().resolve(strict=True)
    # El parámetro mode=ro evita escritura; NO usar PRAGMA WAL checkpoint.
    conexion = sqlite3.connect(ruta.as_uri() + "?mode=ro", uri=True, timeout=10)
    try:
        return auditar(conexion)
    finally:
        conexion.close()


def main():
    parser = argparse.ArgumentParser(description="Auditar supervisor NVDA en lectura")
    parser.add_argument("sqlite", help="Ruta al supervisor_nvda.sqlite3")
    args = parser.parse_args()
    print(json.dumps(leer_solo_lectura(args.sqlite), indent=2,
                     ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
