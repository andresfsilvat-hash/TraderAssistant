"""Importador del historial NVDA V5 a SQLite. No transmite órdenes ni lee claves."""
import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3

DURACIONES = {30, 45, 60, 120, 180, 300, 600}
RESULTADOS = {"PENDIENTE", "ACIERTO", "FALLO", "EMPATE", "NO_EVALUABLE"}

def importar(origen: Path, destino: Path) -> dict:
    datos = json.loads(origen.read_text(encoding="utf-8"))
    if datos.get("schema") != 1 or not isinstance(datos.get("entries"), list):
        raise ValueError("Formato de registro NVDA desconocido")
    destino.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(destino)
    try:
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("""CREATE TABLE IF NOT EXISTS historial_nvda (
            id TEXT PRIMARY KEY, entrada_utc TEXT NOT NULL,
            vencimiento_utc TEXT NOT NULL, direccion TEXT NOT NULL,
            duracion_segundos INTEGER NOT NULL, resultado TEXT NOT NULL,
            motivo TEXT, precio_entrada REAL, precio_salida REAL,
            registro_json TEXT NOT NULL, actualizado_utc TEXT NOT NULL)""")
        aceptados = 0
        rechazados = 0
        with con:
            for e in datos["entries"]:
                if not isinstance(e, dict):
                    rechazados += 1
                    continue
                ident, lado = e.get("id"), e.get("direccion")
                resultado, duracion = e.get("resultado"), e.get("duracion_segundos")
                inicio, fin = e.get("entrada_programada_utc"), e.get("vencimiento_utc")
                if not (isinstance(ident, str) and ident and lado in ("SUBE", "BAJA")
                        and resultado in RESULTADOS and type(duracion) is int
                        and duracion in DURACIONES and isinstance(inicio, str)
                        and isinstance(fin, str)):
                    rechazados += 1
                    continue
                try:
                    a = datetime.fromisoformat(inicio.replace("Z", "+00:00"))
                    b = datetime.fromisoformat(fin.replace("Z", "+00:00"))
                    if a.utcoffset() is None or b.utcoffset() is None or b <= a:
                        raise ValueError("Fechas invalidas")
                except ValueError:
                    rechazados += 1
                    continue
                con.execute("""INSERT INTO historial_nvda VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                  ON CONFLICT(id) DO UPDATE SET
                  resultado=excluded.resultado, motivo=excluded.motivo,
                  precio_entrada=excluded.precio_entrada,
                  precio_salida=excluded.precio_salida,
                  registro_json=excluded.registro_json,
                  actualizado_utc=excluded.actualizado_utc""",
                  (ident, inicio, fin, lado, duracion, resultado,
                   e.get("motivo_resultado"), e.get("precio_entrada"),
                   e.get("precio_salida"), json.dumps(e, ensure_ascii=False, sort_keys=True),
                   datetime.now(timezone.utc).isoformat()))
                aceptados += 1
        return {"recibidos": len(datos["entries"]), "procesados": aceptados,
                "ignorados": rechazados, "informe": informe(con)}
    finally:
        con.close()

def informe(con: sqlite3.Connection) -> dict:
    filas = con.execute("""SELECT duracion_segundos, resultado, COUNT(*)
                           FROM historial_nvda GROUP BY 1,2""").fetchall()
    grupos = defaultdict(Counter)
    total = Counter()
    for duracion, resultado, cantidad in filas:
        grupos[str(duracion)][resultado] += cantidad
        total[resultado] += cantidad
    def resumen(c):
        n = c["ACIERTO"] + c["FALLO"]
        return {"aciertos": c["ACIERTO"], "fallos": c["FALLO"],
                "empates": c["EMPATE"], "no_evaluables": c["NO_EVALUABLE"],
                "pendientes": c["PENDIENTE"],
                "tasa_acierto_pct": round(100*c["ACIERTO"]/n, 2) if n else None}
    return {"fuente": "ALPACA_IEX", "tipo": "SIMULACION_NVDA",
            "total": sum(total.values()), "general": resumen(total),
            "por_duracion_segundos": {k:resumen(v) for k,v in
                 sorted(grupos.items(),key=lambda p:int(p[0]))},
            "nota": "No son ejecuciones reales ni resultados de IQ Option."}

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--origen", type=Path, required=True)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--informe", type=Path)
    args = parser.parse_args()
    resultado = importar(args.origen, args.db)
    texto = json.dumps(resultado, ensure_ascii=False, indent=2)
    if args.informe:
        args.informe.parent.mkdir(parents=True, exist_ok=True)
        args.informe.write_text(texto + "\n", encoding="utf-8")
    print(texto)

if __name__ == "__main__":
    main()
