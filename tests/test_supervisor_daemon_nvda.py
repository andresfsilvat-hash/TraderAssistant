"""Pruebas sin broker ni red para el supervisor multivencimiento."""
from datetime import datetime, timedelta, timezone
import tempfile
from pathlib import Path
import unittest

from supervisor.daemon_nvda import (
    DURACIONES, evaluar, iniciar_db, observar_evento, observar_candidato_autonomo, reporte,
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


    def test_autonomo_sin_selector_manual(self):
        demo = {
            "modo": "SIMULACION_IEX", "operativa_autorizada": False,
            "vencimiento_seleccionado_segundos": None,
            "candidato_supervisor": {
                "disponible": True, "direccion": "BAJA",
                "vela_id": int(self.start.timestamp()) - 60,
                "evidencias": [], "puntaje_concordancia": 55,
            },
            "hipotesis_activa": None,
        }
        market = mercado(self.start)
        self.assertTrue(observar_candidato_autonomo(self.db, demo, market, self.start))
        self.assertFalse(observar_candidato_autonomo(
            self.db, demo, market, self.start + timedelta(seconds=1)))
        evento = self.db.execute(
            "SELECT direccion,entrada_utc,evidencia_json FROM eventos").fetchone()
        self.assertEqual("BAJA", evento[0])
        self.assertEqual(self.start + timedelta(seconds=10),
                         datetime.fromisoformat(evento[1]))
        self.assertIn("sin_selector_manual", evento[2])
        self.assertEqual(5, self.db.execute(
            "SELECT COUNT(*) FROM horizontes").fetchone()[0])

    def test_autonomo_api_anterior_sin_selector_manual(self):
        demo = {
            "modo": "SIMULACION_IEX", "operativa_autorizada": False,
            "vencimiento_seleccionado_segundos": None,
            "candidato_actual": {
                "disponible": False,
                "motivo": "Selecciona primero el vencimiento en el panel NVIDIA.",
                "direccion": "BAJA",
                "vela_id": int(self.start.timestamp())-60,
            },
        }
        self.assertTrue(observar_candidato_autonomo(
            self.db, demo, mercado(self.start), self.start))
        self.assertEqual(5, self.db.execute(
            "SELECT COUNT(*) FROM horizontes").fetchone()[0])
        self.assertFalse(observar_candidato_autonomo(
            self.db, demo, mercado(self.start), self.start))

    def test_autonomo_api_anterior_rechaza_otro_bloqueo(self):
        demo = {
            "modo": "SIMULACION_IEX", "operativa_autorizada": False,
            "vencimiento_seleccionado_segundos": None,
            "candidato_actual": {
                "disponible": False,
                "motivo": "Mercado cerrado",
                "direccion": "BAJA",
                "vela_id": int(self.start.timestamp())-60,
            },
        }
        self.assertFalse(observar_candidato_autonomo(
            self.db, demo, mercado(self.start), self.start))

    def test_autonomo_rechaza_mercado_cerrado_y_candidato_invalido(self):
        demo = {
            "modo": "SIMULACION_IEX", "operativa_autorizada": False,
            "candidato_supervisor": {"disponible": True, "direccion": "SUBE",
                "vela_id": int(self.start.timestamp()) - 60},
        }
        self.assertFalse(observar_candidato_autonomo(
            self.db, demo, mercado(self.start, abierto=False), self.start))
        demo["candidato_supervisor"]["disponible"] = False
        self.assertFalse(observar_candidato_autonomo(
            self.db, demo, mercado(self.start), self.start))
        demo["candidato_supervisor"]["disponible"] = True
        demo["operativa_autorizada"] = True
        self.assertFalse(observar_candidato_autonomo(
            self.db, demo, mercado(self.start), self.start))
        self.assertEqual(0, self.db.execute("SELECT COUNT(*) FROM eventos").fetchone()[0])


if __name__ == "__main__":
    unittest.main()
