"""Supervisor autónomo NVDA/IEX en simulación; cero órdenes y cero credenciales.

Consulta las API de TraderAssistant sobre red privada. Usa cotizaciones bid/ask
recibidas desde Alpaca, no velas reconstruidas ni resultados IQ Option.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import json
import logging
import math
import os
from pathlib import Path
import sqlite3
import time
from urllib.request import Request, urlopen

from supervisor.predicciones_horizonte import predecir_horizontes, VERSION as VERSION_5H

DURACIONES = (30, 45, 60, 120, 300)
GRACIA = 6.0
LOGGER = logging.getLogger("supervisor_nvda")


def utc(texto):
    dt = datetime.fromisoformat(texto.replace("Z", "+00:00"))
    if dt.utcoffset() is None:
        raise ValueError("Fecha sin zona horaria")
    return dt.astimezone(timezone.utc)


def iso(dt):
    return dt.astimezone(timezone.utc).isoformat()


def iniciar_db(ruta):
    ruta = Path(ruta)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(str(ruta), timeout=30)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA busy_timeout=30000")
    db.executescript("""CREATE TABLE IF NOT EXISTS eventos (
        id TEXT PRIMARY KEY, simbolo TEXT NOT NULL, direccion TEXT NOT NULL,
        entrada_utc TEXT NOT NULL, origen TEXT NOT NULL, evidencia_json TEXT NOT NULL,
        creado_utc TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS horizontes (
        evento_id TEXT NOT NULL, duracion INTEGER NOT NULL,
        vencimiento_utc TEXT NOT NULL,
        entrada_precio REAL, entrada_cotizada_utc TEXT,
        salida_precio REAL, salida_cotizada_utc TEXT,
        resultado TEXT NOT NULL DEFAULT 'PENDIENTE',
        motivo TEXT,
        PRIMARY KEY(evento_id, duracion),
        FOREIGN KEY(evento_id) REFERENCES eventos(id)
    );
    CREATE TABLE IF NOT EXISTS salud_feed (
        slot_utc INTEGER PRIMARY KEY, muestreado_utc TEXT NOT NULL,
        origen TEXT NOT NULL, antiguedad_proveedor_ms INTEGER,
        antiguedad_recepcion_ms INTEGER, contador_quotes INTEGER,
        reconexiones INTEGER, valido INTEGER NOT NULL
    );""")
    # Migración aditiva: mantiene íntegro el histórico y sus resultados.
    columnas = {r[1] for r in db.execute("PRAGMA table_info(horizontes)")}
    if "direccion_predicha" not in columnas:
        db.execute("ALTER TABLE horizontes ADD COLUMN direccion_predicha TEXT")
    if "evidencia_horizonte_json" not in columnas:
        db.execute("ALTER TABLE horizontes ADD COLUMN evidencia_horizonte_json TEXT")
    db.commit()
    return db


def observar_evento(db, demo, ahora):
    """Registra una sola vez la hipótesis original y sus cinco estudios."""
    if not isinstance(demo, dict) or demo.get("modo") != "SIMULACION_IEX":
        return False
    evento = demo.get("hipotesis_activa") or demo.get("ultima_hipotesis")
    if not isinstance(evento, dict):
        return False
    ident = evento.get("id")
    if (not isinstance(ident, str) or not ident
            or evento.get("simbolo") != "NVDA"
            or evento.get("direccion") not in ("SUBE", "BAJA")):
        return False
    try:
        inicio = utc(evento["entrada_programada_utc"])
    except (KeyError, TypeError, ValueError):
        return False
    # No fingir que vimos una entrada si el supervisor empezó tarde.
    if abs((ahora - inicio).total_seconds()) > GRACIA + 10:
        return False
    with db:
        cursor = db.execute("""INSERT OR IGNORE INTO eventos VALUES (?,?,?,?,?,?,?)""",
            (ident, "NVDA", evento["direccion"], iso(inicio), "ALPACA_IEX",
             json.dumps(evento, ensure_ascii=False, sort_keys=True),
             iso(ahora)))
        if cursor.rowcount != 1:
            return False
        for segundos in DURACIONES:
            db.execute("""INSERT INTO horizontes
                (evento_id, duracion, vencimiento_utc) VALUES (?,?,?)""",
                (ident, segundos, iso(inicio+timedelta(seconds=segundos))))
    return True



def observar_candidato_autonomo(db, demo, mercado, ahora):
    """Observación por vela: no depende del selector manual ni del navegador.

    La estrategia existente propone la dirección en candidato_actual. Un mismo
    candidato da cinco estudios estadísticos; nunca se generan cinco órdenes.
    """
    if not isinstance(demo, dict) or demo.get("modo") != "SIMULACION_IEX":
        return False
    if demo.get("operativa_autorizada") is not False:
        return False
    # API nueva: candidato original independiente del selector manual.
    # API anterior en NAS: candidato_actual solo pierde disponible por
    # seleccionar vencimiento; conservar la evaluación original ya validada.
    candidato = demo.get("candidato_supervisor")
    if candidato is None:
        candidato = demo.get("candidato_actual")
        if (isinstance(candidato, dict)
                and candidato.get("disponible") is False
                and candidato.get("motivo") == "Selecciona primero el vencimiento en el panel NVIDIA."
                and demo.get("vencimiento_seleccionado_segundos") is None):
            candidato = dict(candidato, disponible=True)
    if not isinstance(candidato, dict) or candidato.get("disponible") is not True:
        return False
    if candidato.get("direccion") not in ("SUBE", "BAJA"):
        return False
    vela_id = candidato.get("vela_id")
    if type(vela_id) is not int or vela_id <= 0:
        return False
    if not isinstance(mercado, dict) or mercado.get("symbol") != "NVDA":
        return False
    # Solo tomar una vela oficial recientemente cerrada, y una cotización
    # contemporánea de IEX en horario confirmado por Alpaca.
    edad = ahora.timestamp() - (vela_id + 60)
    if not 0 <= edad <= 150 or cotizacion_valida(mercado, ahora) is None:
        return False
    ident = f"NVDA-AUTO-1M-{vela_id}"
    entrada = ahora + timedelta(seconds=10)
    evidencia = {"origen": "CANDIDATO_AUTONOMO", "vela_id": vela_id,
                 "candidato": candidato, "observada_utc": iso(ahora),
                 "sin_selector_manual": True}
    with db:
        cursor = db.execute("""INSERT OR IGNORE INTO eventos VALUES (?,?,?,?,?,?,?)""",
            (ident, "NVDA", candidato["direccion"], iso(entrada),
             "ALPACA_IEX", json.dumps(evidencia, ensure_ascii=False, sort_keys=True),
             iso(ahora)))
        if cursor.rowcount != 1:
            return False
        for segundos in DURACIONES:
            db.execute("""INSERT INTO horizontes
                (evento_id, duracion, vencimiento_utc) VALUES (?,?,?)""",
                (ident, segundos, iso(entrada + timedelta(seconds=segundos))))
    return True


def registrar_salud_feed(db, mercado, ahora):
    """Una muestra de calidad cada 30s. No exige ni guarda credenciales."""
    slot = int(ahora.timestamp()) // 30 * 30
    try:
        proveedor = utc(mercado["last_quote"]["timestamp"])
        recibido = utc(mercado["last_quote_received_at"])
        proveedor_ms = round((ahora-proveedor).total_seconds()*1000)
        recibido_ms = round((ahora-recibido).total_seconds()*1000)
    except (KeyError, TypeError, ValueError, AttributeError):
        proveedor_ms = recibido_ms = None
    valido = int(cotizacion_valida(mercado, ahora) is not None)
    with db:
        db.execute("""INSERT OR IGNORE INTO salud_feed
            (slot_utc, muestreado_utc, origen, antiguedad_proveedor_ms,
             antiguedad_recepcion_ms, contador_quotes, reconexiones, valido)
            VALUES (?,?,?,?,?,?,?,?)""",
            (slot, iso(ahora), "ALPACA_IEX", proveedor_ms, recibido_ms,
             mercado.get("quote_count"), mercado.get("reconnect_count"), valido))
    return valido


def observar_horizontes_independientes(db, mercado, ahora):
    """Una decisión por 30s y cinco pronósticos por horizonte; nunca bloquea
    ventanas anteriores. Datos y direcciones se congelan antes de la entrada.

    Si un horizonte dice ESPERAR se conserva en el histórico, sin contarlo como
    acierto o fallo. No depende del selector visual ni de IQ Option.
    """
    if cotizacion_valida(mercado, ahora) is None:
        return False
    # Máximo un evento nuevo cada 30s; nunca reprocesar el mismo slot.
    slot = int(ahora.timestamp()) // 30
    ident = f"NVDA-5H-SLOT-{slot}"
    if db.execute("SELECT 1 FROM eventos WHERE id=?", (ident,)).fetchone():
        return False
    predicciones = predecir_horizontes(mercado, ahora.timestamp())
    if not any(p["direccion"] in ("SUBE", "BAJA") for p in predicciones.values()):
        return False
    entrada = ahora + timedelta(seconds=10)
    evidencia = {"version": VERSION_5H, "creado_utc": iso(ahora),
                 "origen": "MODELO_INDEPENDIENTE_5H_IEX", "predicciones": predicciones,
                 "sin_ordenes": True}
    with db:
        cursor = db.execute("""INSERT OR IGNORE INTO eventos VALUES (?,?,?,?,?,?,?)""",
            (ident, "NVDA", "MIXTA", iso(entrada), "ALPACA_IEX_5H",
             json.dumps(evidencia, ensure_ascii=False, sort_keys=True), iso(ahora)))
        if cursor.rowcount != 1:
            return False
        for duracion in DURACIONES:
            p = predicciones[str(duracion)]
            direccion = p["direccion"]
            db.execute("""INSERT INTO horizontes
                (evento_id, duracion, vencimiento_utc, resultado,
                 direccion_predicha, evidencia_horizonte_json)
                VALUES (?, ?, ?, ?, ?, ?)""",
                (ident, duracion, iso(entrada+timedelta(seconds=duracion)),
                 "PENDIENTE" if direccion in ("SUBE", "BAJA") else "ESPERAR",
                 direccion,
                 json.dumps(p, ensure_ascii=False, sort_keys=True)))
    return True


def cotizacion_valida(mercado, ahora):
    """MID IEX recibido recientemente, con marca temporal del proveedor."""
    if not isinstance(mercado, dict) or mercado.get("symbol") != "NVDA":
        return None
    if str(mercado.get("feed", "")).upper() != "IEX":
        return None
    reloj = mercado.get("market_clock") or {}
    if reloj.get("source") != "alpaca" or reloj.get("is_open") is not True:
        return None
    q = mercado.get("last_quote")
    if not isinstance(q, dict):
        return None
    try:
        bid, ask = float(q["bid"]), float(q["ask"])
        marca = utc(q["timestamp"])
        recibido = utc(mercado["last_quote_received_at"])
        if not (math.isfinite(bid) and math.isfinite(ask) and 0 < bid <= ask):
            return None
        if not (-0.5 <= (ahora-recibido).total_seconds() <= 4):
            return None
        if not (-0.5 <= (ahora-marca).total_seconds() <= 4):
            return None
        return ((bid+ask)/2, marca)
    except (KeyError, TypeError, ValueError, OverflowError):
        return None


def evaluar(db, mercado, ahora):
    """Resuelve cada horizonte solo con precios puntuales observados.

    Si no llega cotización hasta 6 s después del punto objetivo, NO_EVALUABLE.
    La comparación es prospectiva, pero el muestreo HTTP puede perder ticks.
    """
    rows = db.execute("""SELECT h.evento_id,h.duracion,
                COALESCE(h.direccion_predicha,e.direccion),
                e.entrada_utc,h.vencimiento_utc,h.entrada_precio
                FROM horizontes h JOIN eventos e ON e.id=h.evento_id
                WHERE h.resultado='PENDIENTE'""").fetchall()
    q = cotizacion_valida(mercado, ahora)
    modificados = 0
    with db:
        for ident, duracion, direccion, entrada_txt, cierre_txt, precio_ini in rows:
            inicio, cierre = utc(entrada_txt), utc(cierre_txt)
            if precio_ini is None:
                if q and inicio <= q[1] <= inicio+timedelta(seconds=GRACIA):
                    db.execute("""UPDATE horizontes SET entrada_precio=?,
                        entrada_cotizada_utc=? WHERE evento_id=? AND duracion=?""",
                        (q[0], iso(q[1]), ident, duracion))
                    precio_ini = q[0]
                elif ahora > inicio+timedelta(seconds=GRACIA):
                    db.execute("""UPDATE horizontes SET resultado='NO_EVALUABLE',
                        motivo='Sin precio IEX puntual en entrada'
                        WHERE evento_id=? AND duracion=?""", (ident, duracion))
                    modificados += 1
                    continue
            if precio_ini is None or ahora < cierre:
                continue
            if q and cierre <= q[1] <= cierre+timedelta(seconds=GRACIA):
                precio_fin = q[0]
                resultado = ("EMPATE" if precio_fin == precio_ini else
                             "ACIERTO" if (precio_fin > precio_ini) == (direccion == "SUBE")
                             else "FALLO")
                db.execute("""UPDATE horizontes SET salida_precio=?,
                    salida_cotizada_utc=?, resultado=?, motivo=?
                    WHERE evento_id=? AND duracion=?""",
                    (precio_fin, iso(q[1]), resultado, "MID bid/ask IEX simulado",
                     ident, duracion))
                modificados += 1
            elif ahora > cierre+timedelta(seconds=GRACIA):
                db.execute("""UPDATE horizontes SET resultado='NO_EVALUABLE',
                    motivo='Sin precio IEX puntual en vencimiento'
                    WHERE evento_id=? AND duracion=?""", (ident, duracion))
                modificados += 1
    return modificados


def reporte(db):
    filas = db.execute("""SELECT duracion, resultado, COUNT(*) FROM horizontes
                          GROUP BY duracion, resultado ORDER BY duracion""").fetchall()
    datos = {str(d): {"ACIERTO": 0, "FALLO": 0, "EMPATE": 0,
                       "NO_EVALUABLE": 0, "PENDIENTE": 0, "ESPERAR": 0} for d in DURACIONES}
    for duracion, resultado, n in filas:
        datos[str(duracion)][resultado] = n
    for item in datos.values():
        denominador = item["ACIERTO"] + item["FALLO"]
        item["tasa_acierto_pct"] = (round(100*item["ACIERTO"]/denominador, 2)
                                    if denominador else None)
    cola = db.execute("""SELECT h.evento_id,h.duracion,
                COALESCE(h.direccion_predicha,e.direccion),h.vencimiento_utc,
                h.entrada_precio,e.entrada_utc
                FROM horizontes h JOIN eventos e ON e.id=h.evento_id
                WHERE h.resultado='PENDIENTE'
                ORDER BY h.vencimiento_utc LIMIT 100""").fetchall()
    ultimos = db.execute("""SELECT h.evento_id,h.duracion,
                COALESCE(h.direccion_predicha,e.direccion),h.resultado,
                h.entrada_precio,h.salida_precio
                FROM horizontes h JOIN eventos e ON e.id=h.evento_id
                WHERE h.resultado<>'PENDIENTE'
                ORDER BY e.entrada_utc DESC LIMIT 15""").fetchall()
    salud = db.execute("""SELECT antiguedad_proveedor_ms,
                antiguedad_recepcion_ms,valido,reconexiones,muestreado_utc
                FROM salud_feed ORDER BY slot_utc DESC LIMIT 30""").fetchall()
    calidad = {"muestras_recientes": len(salud),
               "invalidas": sum(x[2] == 0 for x in salud),
               "ultimo_retraso_proveedor_ms": salud[0][0] if salud else None,
               "ultimo_retraso_recepcion_ms": salud[0][1] if salud else None,
               "reconexiones_ultima_lectura": salud[0][3] if salud else None,
               "ultima_muestra_utc": salud[0][4] if salud else None}
    return {"fuente": "ALPACA_IEX", "activo": "NVDA", "modo": "SIMULACION",
            "version_motor": VERSION_5H,
            "eventos_originales": db.execute("SELECT COUNT(*) FROM eventos").fetchone()[0],
            "duraciones_segundos": datos, "no_son_operaciones_reales": True,
            "calidad_feed": calidad,
            "cola_pendiente_total": db.execute(
                "SELECT COUNT(*) FROM horizontes WHERE resultado='PENDIENTE'"
            ).fetchone()[0],
            "cola_pendiente_hasta_100": [
                {"evento": a, "segundos": d, "direccion": side,
                 "vence_utc": exp, "entrada_precio": p, "entrada_utc": ent}
                for a,d,side,exp,p,ent in cola],
            "ultimas_evaluaciones": [
                {"evento": a, "segundos": d, "direccion": side,
                 "resultado": result, "entrada_precio": pi, "salida_precio": po}
                for a,d,side,result,pi,po in ultimos]}


def obtener(base, ruta):
    req = Request(base.rstrip("/") + ruta, headers={"Accept": "application/json"})
    with urlopen(req, timeout=4) as respuesta:
        if respuesta.status != 200:
            raise RuntimeError("HTTP no satisfactorio")
        return json.load(respuesta)


def ejecutar(base, dbpath, reportpath, intervalo=1.0):
    db = iniciar_db(dbpath)
    anterior = None
    try:
        while True:
            ahora = datetime.now(timezone.utc)
            try:
                mercado = obtener(base, "/api/alpaca/live")
                if mercado.get("symbol") != "NVDA":
                    LOGGER.warning("Se requiere NVDA; símbolo distinto: no se registra")
                else:
                    registrar_salud_feed(db, mercado, ahora)
                    observar_horizontes_independientes(db, mercado, ahora)
                evaluar(db, mercado, datetime.now(timezone.utc))
                ciclo = int(ahora.timestamp()) // 30
                if ciclo != anterior:
                    reportpath.parent.mkdir(parents=True, exist_ok=True)
                    temporal = reportpath.with_suffix(".tmp")
                    temporal.write_text(json.dumps(reporte(db), ensure_ascii=False, indent=2),
                                        encoding="utf-8")
                    os.replace(temporal, reportpath)
                    anterior = ciclo
            except (OSError, ValueError, KeyError, sqlite3.Error) as exc:
                LOGGER.warning("Ciclo sin datos válidos: %s", type(exc).__name__)
            time.sleep(intervalo)
    finally:
        db.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:5174")
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--reporte", type=Path, required=True)
    parser.add_argument("--intervalo", type=float, default=1.0)
    args = parser.parse_args()
    if not 0.2 <= args.intervalo <= 10:
        parser.error("Intervalo entre 0.2 y 10 segundos")
    logging.basicConfig(level=logging.INFO)
    ejecutar(args.base, args.db, args.reporte, args.intervalo)


if __name__ == "__main__":
    main()
