"""Pruebas sin broker ni red para el supervisor multivencimiento."""
from datetime import datetime, timedelta, timezone
import tempfile
from pathlib import Path
import unittest

from supervisor.daemon_nvda import (
    DURACIONES, evaluar, iniciar_db, observar_evento, reporte,
)


def iso(dt):
    return dt.isoformat()


def mercado(dt, precio=100, *, abierto=True):
    return {
        "symbol": "NVDA", "feed": "IEX",
        "market_clock": {"source": "alpaca", "is_open": abierto},
        "last_quote": {"bid": precio-0.01, "ask": precio+0.01,
                       "timestamp": iso(dt)},
        "last_quote_received_at": iso(dt),
    }


class SupervisorNVDA(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = iniciar_db(Path(self.tmp.name) / "db.sqlite3")
        self.addCleanup(self.db.close)
        self.start = datetime(2026, 12, 1, 15, 0, tzinfo=timezone.utc)
        self.demo = {
            "modo": "SIMULACION_IEX",
            "hipotesis_activa": {
                "id": "hipotesis-1",
                "simbolo": "NVDA", "direccion": "SUBE",
                "entrada_programada_utc": iso(self.start),
            },
        }

    def test_cinco_vencimientos_y_duplicados(self):
        self.assertTrue(observar_evento(self.db, self.demo, self.start))
        self.assertFalse(observar_evento(self.db, self.demo, self.start))
        self.assertEqual(5, self.db.execute("SELECT COUNT(*) FROM horizontes").fetchone()[0])
        self.assertEqual(tuple(sorted(DURACIONES)), tuple(sorted(
            x[0] for x in self.db.execute("SELECT duracion FROM horizontes"))))
        evaluar(self.db, mercado(self.start), self.start)
        for d in DURACIONES:
            instante = self.start + timedelta(seconds=d)
            evaluar(self.db, mercado(instante, 101), instante)
        datos = reporte(self.db)
        self.assertEqual(1, datos["eventos_originales"])
        for d in DURACIONES:
            self.assertEqual(1, datos["duraciones_segundos"][str(d)]["ACIERTO"])

    def test_sin_precios_no_fabrica_resultado(self):
        observar_evento(self.db, self.demo, self.start)
        evaluar(self.db, mercado(self.start, abierto=False), self.start+timedelta(seconds=7))
        datos = reporte(self.db)
        self.assertEqual(5, sum(v["NO_EVALUABLE"] for v in
                         datos["duraciones_segundos"].values()))

    def test_solo_nvda_y_un_evento_reciente(self):
        otro = {"modo":"SIMULACION_IEX", "hipotesis_activa":dict(
            self.demo["hipotesis_activa"], simbolo="AAPL")}
        self.assertFalse(observar_evento(self.db, otro, self.start))
        self.assertFalse(observar_evento(self.db, self.demo,
                         self.start+timedelta(seconds=200)))


if __name__ == "__main__":
    unittest.main()
