"""Pruebas del filtro experimental y auditoría estadística sin tocar el NAS."""
from datetime import datetime, timedelta, timezone
import sqlite3
import unittest

from engine.nvda_filtro_experimental import evaluar_candidato
from supervisor.auditoria_predictiva import auditar


def candidato():
    evidencias = [
        {"indicador": "MACD histograma", "voto": "BAJA", "peso": 3},
        {"indicador": "Precio / SMA20", "voto": "BAJA", "peso": 2},
        {"indicador": "Retorno 3min", "voto": "BAJA", "peso": 2},
        {"indicador": "RSI14", "voto": "BAJA", "peso": 1},
        {"indicador": "Última vela cerrada", "voto": "BAJA", "peso": 1},
        {"indicador": "Contexto 1h", "voto": "BAJA", "peso": 1},
    ]
    return {"disponible": True, "direccion": "BAJA",
            "puntaje_concordancia": 100, "evidencias": evidencias}


class FiltroSupervisorExperimental(unittest.TestCase):
    def test_confirma_solo_candidato_experimental(self):
        x = evaluar_candidato(candidato())
        self.assertEqual("CANDIDATO_EXPERIMENTAL", x["estado"])
        self.assertEqual("BAJA", x["direccion"])
        self.assertFalse(x["operativa_autorizada"])

    def test_rechaza_contradiccion_incluso_con_confluencia_alta(self):
        c = candidato()
        c["evidencias"][0]["voto"] = "SUBE"
        c["puntaje_concordancia"] = 70
        x = evaluar_candidato(c)
        self.assertEqual("ESPERAR", x["estado"])
        self.assertIsNone(x["direccion"])
        self.assertTrue(any("MACD" in m for m in x["motivos"]))

    def test_rechaza_desacuerdo_precio_sma_con_80_pct(self):
        c = candidato()
        c["evidencias"][1]["voto"] = "SUBE"
        c["puntaje_concordancia"] = 80
        x = evaluar_candidato(c)
        self.assertEqual("ESPERAR", x["estado"])

    def test_rechaza_puntuacion_incoherente_o_evidencia_duplicada(self):
        c = candidato()
        c["puntaje_concordancia"] = 99
        self.assertEqual("ESPERAR", evaluar_candidato(c)["estado"])
        c = candidato()
        c["evidencias"].append(dict(c["evidencias"][0]))
        self.assertEqual("ESPERAR", evaluar_candidato(c)["estado"])

    def test_esperar_cuando_candidato_no_disponible(self):
        c = candidato()
        c["disponible"] = False
        self.assertEqual("ESPERAR", evaluar_candidato(c)["estado"])

    def test_auditoria_agrupa_por_evento_sin_inflar_senales(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.executescript("""
        CREATE TABLE eventos(id TEXT, direccion TEXT, origen TEXT, entrada_utc TEXT);
        CREATE TABLE horizontes(
            evento_id TEXT, duracion INTEGER, vencimiento_utc TEXT,
            resultado TEXT, entrada_precio REAL, entrada_cotizada_utc TEXT, salida_precio REAL, salida_cotizada_utc TEXT);
        """)
        now = datetime(2026, 11, 30, 18, 0, tzinfo=timezone.utc)
        due = (now - timedelta(minutes=1)).isoformat()
        for event, direction in [("e1", "SUBE"), ("e2", "BAJA")]:
            db.execute("INSERT INTO eventos VALUES(?,?,?,?)",
                       (event, direction, "ALPACA_IEX", due))
            for duracion in (30, 45, 60, 120, 300):
                resultado = "ACIERTO" if event == "e1" else "FALLO"
                if duracion == 300:
                    resultado = "PENDIENTE"
                db.execute("INSERT INTO horizontes VALUES(?,?,?,?,?,?,?,?)",
                           (event, duracion, due, resultado, 100, due, None, due))
        report = auditar(db, ahora=now)
        self.assertEqual(2, report["candidatos_unicos"])
        self.assertEqual(10, report["evaluaciones"])
        self.assertEqual(50, report["tasa_global_evaluaciones_pct"])
        self.assertEqual(2, report["resultados"]["PENDIENTE"])
        self.assertEqual(2, len(report["pendientes_fuera_de_plazo"]))
        self.assertEqual(50, report["por_duracion_segundos"]["30"]["tasa_acierto_pct"])
        self.assertIn("correlacionados", report["nota_muestra"])

    def test_duracion_observada_usa_timestamps_alpaca(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.executescript("""
        CREATE TABLE eventos(id TEXT, direccion TEXT, origen TEXT, entrada_utc TEXT);
        CREATE TABLE horizontes(
            evento_id TEXT, duracion INTEGER, vencimiento_utc TEXT,
            resultado TEXT, entrada_precio REAL, entrada_cotizada_utc TEXT,
            salida_precio REAL, salida_cotizada_utc TEXT);
        """)
        t = datetime(2026, 11, 30, 18, 0, tzinfo=timezone.utc)
        def iso(d): return d.isoformat()
        db.execute("INSERT INTO eventos VALUES (?,?,?,?)",
                   ("e1", "SUBE", "ALPACA_IEX", iso(t)))
        db.execute("INSERT INTO horizontes VALUES (?,?,?,?,?,?,?,?)",
                   ("e1", 60, iso(t+timedelta(seconds=60)),
                    "ACIERTO", 100, iso(t+timedelta(seconds=4)),
                    101, iso(t+timedelta(seconds=62))))
        r = auditar(db, ahora=t+timedelta(seconds=70))
        x = r["auditoria_tiempos_cotizaciones"][0]
        self.assertEqual(58, x["duracion_observada_segundos"])
        self.assertEqual(-2, x["desvio_duracion_segundos"])
        self.assertEqual(4, x["entrada_desfase_segundos"])
        self.assertEqual(2, x["salida_desfase_segundos"])
        self.assertFalse(x["fuera_tolerancia"])

    def test_sin_resueltas_porcentaje_nulo(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.executescript("""
        CREATE TABLE eventos(id TEXT, direccion TEXT, origen TEXT, entrada_utc TEXT);
        CREATE TABLE horizontes(
            evento_id TEXT, duracion INTEGER, vencimiento_utc TEXT,
            resultado TEXT, entrada_precio REAL, entrada_cotizada_utc TEXT, salida_precio REAL, salida_cotizada_utc TEXT);
        """)
        report = auditar(db, ahora=datetime(2026, 11, 30, tzinfo=timezone.utc))
        self.assertIsNone(report["tasa_global_evaluaciones_pct"])
        self.assertEqual(0, report["candidatos_unicos"])


if __name__ == "__main__":
    unittest.main()
