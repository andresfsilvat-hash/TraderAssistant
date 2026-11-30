"""Pruebas del registro de supervisión, sin credenciales ni red."""
import tempfile
import unittest
from pathlib import Path
from supervisor.registro import conectar, registrar, resolver, informe


class RegistroTests(unittest.TestCase):
    def test_resultados_y_fuentes_aisladas(self):
        with tempfile.TemporaryDirectory() as tmp:
            con = conectar(Path(tmp) / "observaciones.sqlite3")
            registrar(con, identificador="a1", activo="NVDA",
                     fuente="ALPACA_IEX", clase="HIPOTESIS",
                     direccion="SUBE", duracion_segundos=60,
                     entrada_utc="2026-11-29T15:00:00Z")
            with self.assertRaises(ValueError):
                resolver(con, "a1", precio_entrada=100, precio_salida=101,
                         fuente="IQ_OPTION")
            self.assertEqual("ACIERTO", resolver(
                con, "a1", precio_entrada=100, precio_salida=101,
                fuente="ALPACA_IEX"))
            self.assertEqual(1.0, informe(con)["grupos"][
                "ALPACA_IEX/HIPOTESIS/60s"]["tasa_acierto_evaluable"])
            with self.assertRaises(ValueError):
                resolver(con, "a1", precio_entrada=100, precio_salida=101,
                         fuente="ALPACA_IEX")
            con.close()

    def test_empate_no_evaluable_y_pendiente(self):
        with tempfile.TemporaryDirectory() as tmp:
            con = conectar(Path(tmp) / "data.sqlite3")
            for identificador in ("a", "b", "c"):
                registrar(con, identificador=identificador, activo="NVDA",
                         fuente="SIMULACION", clase="SENAL",
                         direccion="BAJA", duracion_segundos=30,
                         entrada_utc="2026-11-29T15:00:00+00:00")
            self.assertEqual("EMPATE", resolver(
                con, "a", precio_entrada=100, precio_salida=100,
                fuente="SIMULACION"))
            self.assertEqual("NO_EVALUABLE", resolver(
                con, "b", precio_entrada=None, precio_salida=100,
                fuente="SIMULACION"))
            result = informe(con)["grupos"]["SIMULACION/SENAL/30s"]
            self.assertEqual(1, result["PENDIENTE"])
            self.assertIsNone(result["tasa_acierto_evaluable"])
            con.close()


if __name__ == "__main__":
    unittest.main()
