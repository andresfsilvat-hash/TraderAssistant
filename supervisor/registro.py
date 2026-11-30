"""Registro auditable de hipótesis y señales de TraderAssistant V5.

No conecta con brokers, no lee secretos y nunca envía órdenes.
SQLite usa una ruta persistente proporcionada por el despliegue.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

DURACIONES = {30, 60, 120, 300, 600}
DIRECCIONES = {"SUBE", "BAJA"}
FUENTES = {"ALPACA_IEX", "IQ_OPTION", "SIMULACION"}
CLASES = {"HIPOTESIS", "SENAL"}


def _instante(value: str) -> datetime:
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError("Las marcas de tiempo deben incluir zona horaria")
    return dt.astimezone(timezone.utc)


def conectar(ruta: str | Path) -> sqlite3.Connection:
    ruta = Path(ruta)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(ruta), timeout=30)
    con.execute("PRAGMA busy_timeout=30000")
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("""CREATE TABLE IF NOT EXISTS observaciones (
        id TEXT PRIMARY KEY,
        activo TEXT NOT NULL,
        fuente TEXT NOT NULL,
        clase TEXT NOT NULL,
        direccion TEXT NOT NULL,
        duracion_segundos INTEGER NOT NULL,
        entrada_utc TEXT NOT NULL,
        vencimiento_utc TEXT NOT NULL,
        precio_entrada REAL,
        precio_salida REAL,
        estado TEXT NOT NULL DEFAULT 'PENDIENTE',
        resultado TEXT,
        motivo TEXT,
        contexto_json TEXT NOT NULL DEFAULT '{}',
        creado_utc TEXT NOT NULL
    )""")
    con.commit()
    return con


def registrar(con: sqlite3.Connection, *, identificador: str, activo: str,
             fuente: str, clase: str, direccion: str, duracion_segundos: int,
             entrada_utc: str, contexto: dict | None = None) -> None:
    if not identificador or not activo:
        raise ValueError("ID y activo son obligatorios")
    if fuente not in FUENTES or clase not in CLASES or direccion not in DIRECCIONES:
        raise ValueError("Fuente, clase o dirección no admitida")
    if type(duracion_segundos) is not int or duracion_segundos not in DURACIONES:
        raise ValueError("Duración no admitida")
    entrada = _instante(entrada_utc)
    from datetime import timedelta
    vencimiento = entrada + timedelta(seconds=duracion_segundos)
    ahora = datetime.now(timezone.utc)
    con.execute("""INSERT INTO observaciones
        (id, activo, fuente, clase, direccion, duracion_segundos,
         entrada_utc, vencimiento_utc, contexto_json, creado_utc)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (identificador, activo, fuente, clase, direccion, duracion_segundos,
         entrada.isoformat(), vencimiento.isoformat(),
         json.dumps(contexto or {}, ensure_ascii=False, sort_keys=True),
         ahora.isoformat()))
    con.commit()


def resolver(con: sqlite3.Connection, identificador: str, *,
             precio_entrada: float | None, precio_salida: float | None,
             fuente: str, motivo: str | None = None) -> str:
    """Evalúa solo dos precios observados de la MISMA fuente e instrumento.

    La captura externa y el instante real de cada precio deben validarse antes
    de llamar esta función. Un precio faltante queda NO_EVALUABLE.
    """
    fila = con.execute(
        "SELECT fuente, direccion, estado FROM observaciones WHERE id=?",
        (identificador,)).fetchone()
    if fila is None:
        raise KeyError(identificador)
    original, direccion, estado = fila
    if estado != "PENDIENTE":
        raise ValueError("Observación ya resuelta")
    if fuente != original:
        raise ValueError("No se pueden cruzar fuentes de cotización")
    import math
    validos = all(type(x) in (float, int) and math.isfinite(x) and x > 0
                  for x in (precio_entrada, precio_salida))
    if not validos:
        resultado = "NO_EVALUABLE"
    elif precio_entrada == precio_salida:
        resultado = "EMPATE"
    else:
        subio = precio_salida > precio_entrada
        resultado = "ACIERTO" if (subio == (direccion == "SUBE")) else "FALLO"
    con.execute("""UPDATE observaciones SET precio_entrada=?, precio_salida=?,
                  estado='RESUELTO', resultado=?, motivo=? WHERE id=?""",
                (precio_entrada if validos else None,
                 precio_salida if validos else None, resultado, motivo, identificador))
    con.commit()
    return resultado


def informe(con: sqlite3.Connection) -> dict:
    """Conteos independientes por fuente/clase; jamás confunde hipótesis con operaciones."""
    filas = con.execute("""SELECT fuente, clase, duracion_segundos,
                          COALESCE(resultado, 'PENDIENTE'), COUNT(*)
                          FROM observaciones
                          GROUP BY fuente, clase, duracion_segundos, COALESCE(resultado, 'PENDIENTE')
                          ORDER BY fuente, clase, duracion_segundos""").fetchall()
    grupos: dict = {}
    for fuente, clase, duracion, resultado, cantidad in filas:
        clave = f"{fuente}/{clase}/{duracion}s"
        grupos.setdefault(clave, {})[resultado] = cantidad
    for valores in grupos.values():
        denominador = valores.get("ACIERTO", 0) + valores.get("FALLO", 0)
        valores["tasa_acierto_evaluable"] = (
            round(valores.get("ACIERTO", 0) / denominador, 4)
            if denominador else None
        )
    return {"version": 1, "grupos": grupos,
            "advertencia": "Resultados por fuente; no equivalen a ganancias reales."}
