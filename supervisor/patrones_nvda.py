"""Auditoría de patrones recurrentes del supervisor NVIDIA usando SQLite solo lectura.

No crea señales, no opera, no cambia la estrategia. Agrupa por combinación
EXACTA de votos/pesos de los indicadores guardados por el supervisor. Un patrón
frecuente NO equivale a una regla predictiva validada.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
from statistics import median


def _time(value):
    if not isinstance(value, str):
        raise ValueError("Fecha faltante")
    t = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if t.tzinfo is None:
        raise ValueError("Fecha sin zona horaria")
    return t.astimezone(timezone.utc)


def _firma(direccion, bruto):
    """Firma estable de la combinación de indicadores, no del precio."""
    try:
        payload = json.loads(bruto)
    except (ValueError, TypeError):
        return None
    candidate = payload.get("candidato") if isinstance(payload, dict) else None
    if not isinstance(candidate, dict):
        candidate = payload if isinstance(payload, dict) else {}
    evidencias = candidate.get("evidencias")
    if not isinstance(evidencias, list) or not evidencias:
        return None
    filas = []
    for item in evidencias:
        if not isinstance(item, dict):
            return None
        nom, voto, peso = item.get("indicador"), item.get("voto"), item.get("peso")
        if not isinstance(nom, str) or not nom or voto not in ("SUBE", "BAJA") or type(peso) is not int or peso < 1:
            return None
        filas.append((nom, voto, peso))
    if len({x[0] for x in filas}) != len(filas):
        return None
    firma = json.dumps({"direccion": direccion, "votos": sorted(filas)},
                       ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(firma.encode("utf-8")).hexdigest()[:16], sorted(filas)



def analizar_independientes(db):
    """Agrupa por (duración, dirección pronosticada, patrón), no por evento MIXTA."""
    columnas = {r[1] for r in db.execute("PRAGMA table_info(horizontes)")}
    if not {"direccion_predicha", "evidencia_horizonte_json"} <= columnas:
        return {}
    filas = db.execute("""
        SELECT h.duracion, h.direccion_predicha, h.evidencia_horizonte_json,
               h.resultado, e.entrada_utc
        FROM horizontes h JOIN eventos e ON e.id=h.evento_id
        WHERE e.origen='ALPACA_IEX_5H'
        ORDER BY e.entrada_utc
    """).fetchall()
    grupos = defaultdict(list)
    for duracion, direccion, texto, resultado, momento in filas:
        try:
            data = json.loads(texto or "{}")
        except (TypeError, ValueError):
            data = {}
        evidencia = data.get("evidencia") if isinstance(data, dict) else None
        patron = (evidencia or {}).get("patron") if isinstance(evidencia, dict) else None
        # ESPERAR puede carecer de evidencia; queda agrupado por motivo.
        if not isinstance(patron, str) or not patron:
            patron = "ESPERAR|" + str(data.get("motivo", "sin_evidencia"))
        grupos[(duracion, direccion, patron)].append((momento, resultado))
    salida = {}
    for (duracion, direccion, patron), casos in grupos.items():
        tiempos = sorted(_time(t) for t, _ in casos)
        separaciones = [round((b-a).total_seconds(), 3)
                        for a, b in zip(tiempos, tiempos[1:])]
        cuenta = Counter(estado for _, estado in casos)
        aciertos, fallos = cuenta["ACIERTO"], cuenta["FALLO"]
        firma = hashlib.sha256(
            f"{duracion}|{direccion}|{patron}".encode("utf-8")).hexdigest()[:16]
        salida[firma] = {
            "duracion_segundos": duracion, "prediccion": direccion,
            "patron": patron, "veces_detectado": len(casos),
            "intervalos_repeticion_segundos": separaciones,
            "mediana_repeticion_segundos": median(separaciones) if separaciones else None,
            "primera_aparicion_utc": tiempos[0].isoformat(),
            "ultima_aparicion_utc": tiempos[-1].isoformat(),
            "resultados": dict(cuenta),
            "tasa_acierto_pct": round(100*aciertos/(aciertos+fallos), 2)
                if (aciertos+fallos) else None,
        }
    return dict(sorted(salida.items(), key=lambda x: -x[1]["veces_detectado"]))


def analizar(db):
    """Una ocurrencia por evento original; horizontes son resultados correlacionados."""
    db.row_factory = sqlite3.Row
    events = [dict(r) for r in db.execute("""
        SELECT id, direccion, entrada_utc, evidencia_json FROM eventos
        WHERE simbolo='NVDA' ORDER BY entrada_utc, id
    """)]
    agrupados = defaultdict(list)
    sin_firma = 0
    for event in events:
        sig = _firma(event["direccion"], event["evidencia_json"])
        if sig is None:
            sin_firma += 1
            continue
        key, evidence = sig
        agrupados[key].append((event, evidence))
    results = {}
    for key, casos in agrupados.items():
        casos.sort(key=lambda x: _time(x[0]["entrada_utc"]))
        momentos = [_time(e["entrada_utc"]) for e, _ in casos]
        separaciones = [round((b-a).total_seconds(), 3)
                        for a, b in zip(momentos, momentos[1:])]
        ids = [event["id"] for event, _ in casos]
        query = ("SELECT duracion, resultado, COUNT(*) FROM horizontes "
                 "WHERE evento_id IN (" + ",".join("?" for _ in ids) +
                 ") GROUP BY duracion, resultado")
        por_duracion = defaultdict(Counter)
        for duracion, estado, n in db.execute(query, ids):
            por_duracion[str(duracion)][estado] = n
        rates = {}
        for duracion, counts in sorted(por_duracion.items(), key=lambda v: int(v[0])):
            a, f = counts["ACIERTO"], counts["FALLO"]
            rates[duracion] = {
                "aciertos": a, "fallos": f,
                "empates": counts["EMPATE"],
                "pendientes": counts["PENDIENTE"],
                "no_evaluables": counts["NO_EVALUABLE"],
                "tasa_acierto_pct": round(100*a/(a+f), 2) if a+f else None,
            }
        results[key] = {
            "direccion": casos[0][0]["direccion"],
            "indicadores": [{"nombre": n, "voto": v, "peso": w}
                            for n, v, w in casos[0][1]],
            "veces_detectado": len(casos),
            "primera_vez_utc": momentos[0].isoformat(),
            "ultima_vez_utc": momentos[-1].isoformat(),
            "intervalos_repeticion_segundos": separaciones,
            "mediana_repeticion_segundos": median(separaciones) if separaciones else None,
            "por_duracion": rates,
        }
    return {
        "fuente": "SUPERVISOR_ALPACA_IEX",
        "candidatos_total": len(events),
        "candidatos_sin_evidencia_para_patron": sin_firma,
        "patrones_distintos": len(results),
        "patrones_independientes": analizar_independientes(db),
        "patrones": dict(sorted(results.items(),
                              key=lambda pair: -pair[1]["veces_detectado"])),
        "advertencia": "La recurrencia es descriptiva, no prueba de capacidad predictiva.",
    }


def leer_sqlite_solo_lectura(path):
    ruta = Path(path).expanduser().resolve(strict=True)
    db = sqlite3.connect(ruta.as_uri() + "?mode=ro", uri=True, timeout=10)
    try:
        return analizar(db)
    finally:
        db.close()


def main():
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("sqlite")
    args = parser.parse_args()
    print(json.dumps(leer_sqlite_solo_lectura(args.sqlite),
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
