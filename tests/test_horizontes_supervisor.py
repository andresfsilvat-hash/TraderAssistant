"""Regresión de cinco direcciones independientes, solapamiento y SQLite histórico."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
import sqlite3
import tempfile
import unittest

from supervisor.daemon_nvda import (
    DURACIONES, evaluar, iniciar_db, observar_horizontes_independientes,
    registrar_salud_feed, reporte
)
from supervisor.predicciones_horizonte import predecir_horizontes


def mercado(t, precio=100, puntos=None, abierto=True):
    return {
        "symbol": "NVDA", "feed": "IEX",
        "market_clock": {"source": "alpaca", "is_open": abierto},
        "last_quote": {"bid": precio-0.01, "ask": precio+0.01,
                       "timestamp": t.isoformat()},
        "last_quote_received_at": t.isoformat(),
        "quote_points": puntos or [],
    }


class CincoHorizontesSupervisor(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "supervisor.sqlite3"
        self.db = iniciar_db(self.path)
        self.addCleanup(self.db.close)
        self.t = datetime(2026, 11, 30, 17, 44, tzinfo=timezone.utc)

    def _predicciones(self):
        dirs = {30: "SUBE", 45: "BAJA", 60: "BAJA",
                120: "BAJA", 300: "SUBE"}
        return {str(d): {"direccion": direc, "motivo": "test",
                         "evidencia": {"patron": "test-" + str(d)}}
                for d, direc in dirs.items()}

    def test_cinco_direcciones_y_resultados_independientes(self):
        with patch("supervisor.daemon_nvda.predecir_horizontes",
                   return_value=self._predicciones()):
            self.assertTrue(observar_horizontes_independientes(
                self.db, mercado(self.t), self.t))
            self.assertFalse(observar_horizontes_independientes(
                self.db, mercado(self.t), self.t+timedelta(seconds=1)))
        rows = self.db.execute(
            "SELECT duracion,direccion_predicha FROM horizontes ORDER BY duracion"
        ).fetchall()
        self.assertEqual([(30, "SUBE"), (45, "BAJA"), (60, "BAJA"),
                          (120, "BAJA"), (300, "SUBE")], rows)
        entry = self.t+timedelta(seconds=10)
        evaluar(self.db, mercado(entry, 135.98), entry)
        prices = {30:136.34,45:134.65,60:134.00,120:133.88,300:137.00}
        for d, price in prices.items():
            close = entry+timedelta(seconds=d)
            evaluar(self.db, mercado(close, price), close)
        results = self.db.execute(
            "SELECT duracion,resultado FROM horizontes ORDER BY duracion"
        ).fetchall()
        self.assertEqual([(d, "ACIERTO") for d in DURACIONES],results)

    def test_colas_solapadas_sin_bloqueo_5min(self):
        with patch("supervisor.daemon_nvda.predecir_horizontes",
                   return_value=self._predicciones()):
            self.assertTrue(observar_horizontes_independientes(
                self.db, mercado(self.t), self.t))
            second = self.t+timedelta(seconds=31)
            self.assertTrue(observar_horizontes_independientes(
                self.db, mercado(second), second))
        self.assertEqual(2, self.db.execute(
            "SELECT COUNT(*) FROM eventos WHERE origen='ALPACA_IEX_5H'"
        ).fetchone()[0])
        self.assertEqual(10,self.db.execute(
            "SELECT COUNT(*) FROM horizontes"
        ).fetchone()[0])
        self.assertEqual(10, sum(x["PENDIENTE"] for x in
            reporte(self.db)["duraciones_segundos"].values()))

    def test_salud_feed_no_duplica_y_registra_retraso(self):
        self.assertEqual(1, registrar_salud_feed(
            self.db, mercado(self.t), self.t))
        self.assertEqual(1, registrar_salud_feed(
            self.db, mercado(self.t), self.t+timedelta(seconds=1)))
        self.assertEqual(1, self.db.execute(
            "SELECT COUNT(*) FROM salud_feed").fetchone()[0])
        r=self.db.execute(
            "SELECT antiguedad_proveedor_ms, valido FROM salud_feed"
        ).fetchone()
        self.assertEqual((0,1),r)
        self.assertEqual(0, registrar_salud_feed(
            self.db, mercado(self.t, abierto=False),
            self.t+timedelta(seconds=31)))
        self.assertEqual(2,self.db.execute(
            "SELECT COUNT(*) FROM salud_feed").fetchone()[0])

    def test_fallo_por_horizonte_no_reescribe_otros(self):
        with patch("supervisor.daemon_nvda.predecir_horizontes",
                   return_value=self._predicciones()):
            observar_horizontes_independientes(
                self.db, mercado(self.t), self.t)
        entry=self.t+timedelta(seconds=10)
        evaluar(self.db, mercado(entry, 100), entry)
        for d, precio in ((30, 99), (45, 99), (60, 101),
                          (120, 99), (300, 101)):
            close=entry+timedelta(seconds=d)
            evaluar(self.db, mercado(close, precio), close)
        got=dict(self.db.execute(
            "SELECT duracion, resultado FROM horizontes"))
        self.assertEqual({30:"FALLO",45:"ACIERTO",60:"FALLO",
                          120:"ACIERTO",300:"ACIERTO"},got)

    def test_patrones_independientes_por_horizonte(self):
        from supervisor.patrones_nvda import analizar
        pred=self._predicciones()
        with patch("supervisor.daemon_nvda.predecir_horizontes",
                   return_value=pred):
            observar_horizontes_independientes(self.db, mercado(self.t), self.t)
            seguir=self.t+timedelta(seconds=31)
            observar_horizontes_independientes(self.db, mercado(seguir), seguir)
        out=analizar(self.db)
        independientes=out["patrones_independientes"]
        self.assertEqual(5,len(independientes))
        self.assertTrue(all(item["veces_detectado"]==2
                            for item in independientes.values()))
        self.assertTrue(all(item["intervalos_repeticion_segundos"]==[31.0]
                            for item in independientes.values()))

    def test_esperar_se_registra_pero_no_es_fallo(self):
        pred = self._predicciones()
        pred["45"]["direccion"]="ESPERAR"
        with patch("supervisor.daemon_nvda.predecir_horizontes",
                   return_value=pred):
            self.assertTrue(observar_horizontes_independientes(
                self.db, mercado(self.t), self.t))
        r = reporte(self.db)
        self.assertEqual(1, r["duraciones_segundos"]["45"]["ESPERAR"])
        self.assertEqual(0, r["duraciones_segundos"]["45"]["FALLO"])
        self.assertIsNone(r["duraciones_segundos"]["45"]["tasa_acierto_pct"])

    def test_no_señal_sin_cotizacion_valida(self):
        self.assertFalse(observar_horizontes_independientes(
            self.db, mercado(self.t, abierto=False), self.t))
        self.assertEqual(0,self.db.execute("SELECT COUNT(*) FROM eventos").fetchone()[0])

    def test_migracion_aditiva_preserva_historico(self):
        # Base de datos antigua: sin columnas de decisión por horizonte.
        legacy=Path(self.path.parent) / "antigua.sqlite3"
        c=sqlite3.connect(legacy)
        c.executescript("""
          CREATE TABLE eventos(
              id TEXT PRIMARY KEY, simbolo TEXT, direccion TEXT, entrada_utc TEXT,
              origen TEXT, evidencia_json TEXT, creado_utc TEXT);
          CREATE TABLE horizontes(
              evento_id TEXT, duracion INTEGER, vencimiento_utc TEXT,
              entrada_precio REAL, entrada_cotizada_utc TEXT,
              salida_precio REAL, salida_cotizada_utc TEXT,
              resultado TEXT, motivo TEXT,
              PRIMARY KEY(evento_id,duracion));
          INSERT INTO eventos VALUES ('antiguo','NVDA','SUBE','x','ALPACA_IEX','{}','x');
          INSERT INTO horizontes VALUES ('antiguo',60,'x',100,'x',101,'x','ACIERTO','x');
        """)
        c.commit()
        c.close()
        nuevo=iniciar_db(legacy)
        self.addCleanup(nuevo.close)
        self.assertEqual("ACIERTO",nuevo.execute(
            "SELECT resultado FROM horizontes WHERE evento_id='antiguo'"
        ).fetchone()[0])
        self.assertIn("direccion_predicha", {
            r[1] for r in nuevo.execute("PRAGMA table_info(horizontes)")})
        self.assertEqual(1,reporte(nuevo)["duraciones_segundos"]["60"]["ACIERTO"])

    def test_feed_real_minusculas_no_bloquea_senales(self):
        puntos = []
        for k in range(-305, 1, 5):
            puntos.append({"time": int(self.t.timestamp())+k,
                           "value": 100 + 0.005*k})
        m = mercado(self.t, 100, puntos)
        m["feed"] = "iex"  # API real Alpaca usa minúsculas
        real = predecir_horizontes(m, self.t.timestamp())
        self.assertEqual(set(real), {str(d) for d in DURACIONES})
        self.assertTrue(any(p["direccion"] in ("SUBE", "BAJA")
                            for p in real.values()),
                        real)
        self.assertNotEqual("Datos no válidos", real["300"]["motivo"])
        self.assertTrue(observar_horizontes_independientes(self.db, m, self.t))
        self.assertEqual(5, self.db.execute(
            "SELECT COUNT(*) FROM horizontes WHERE direccion_predicha IS NOT NULL"
        ).fetchone()[0])
        self.assertEqual(1, self.db.execute(
            "SELECT COUNT(*) FROM eventos WHERE origen='ALPACA_IEX_5H'"
        ).fetchone()[0])
        upper = dict(m, feed="IEX")
        self.assertEqual(real, predecir_horizontes(upper, self.t.timestamp()))
        wrong = dict(m, feed="SIP")
        self.assertTrue(all(v["motivo"] == "Datos no válidos" for v in
                            predecir_horizontes(wrong, self.t.timestamp()).values()))

    def test_cada_horizonte_analiza_su_propia_ventana(self):
        now = self.t
        # Tendencia prolongada a la baja, rebote en los últimos 50s.
        puntos=[]
        for k in range(-300,1,5):
            price=100+(-k)*0.004 if k <= -50 else 100.2+(k+50)*0.004
            puntos.append({"time":int(now.timestamp())+k,"value":price})
        m=mercado(now,100.4,puntos)
        forecasts=predecir_horizontes(m,now.timestamp())
        self.assertEqual("SUBE",forecasts["30"]["direccion"])
        self.assertEqual("BAJA",forecasts["300"]["direccion"])


if __name__ == "__main__":
    unittest.main()
