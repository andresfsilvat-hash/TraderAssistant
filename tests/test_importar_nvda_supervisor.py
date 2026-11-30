"""Tests del importador de NVDA sin acceso a mercado ni credenciales."""
import json
import tempfile
import unittest
from pathlib import Path

from supervisor.importar_nvda import importar


class ImportacionNVDA(unittest.TestCase):
    def test_idempotente_y_cambios_en_resultado(self):
        with tempfile.TemporaryDirectory() as carpeta:
            raiz = Path(carpeta)
            origen, db = raiz / "historial.json", raiz / "registros.sqlite3"
            dato = {
                "id": "prueba-1", "direccion": "SUBE",
                "resultado": "PENDIENTE", "duracion_segundos": 45,
                "entrada_programada_utc": "2026-11-30T15:00:00Z",
                "vencimiento_utc": "2026-11-30T15:00:45Z",
            }
            origen.write_text(json.dumps({"schema": 1, "entries": [dato]}))
            self.assertEqual(1, importar(origen, db)["informe"]["total"])
            self.assertEqual(1, importar(origen, db)["informe"]["total"])
            dato["resultado"] = "ACIERTO"
            origen.write_text(json.dumps({"schema": 1, "entries": [dato]}))
            reporte = importar(origen, db)["informe"]
            self.assertEqual(1, reporte["general"]["aciertos"])
            self.assertEqual(100.0, reporte["general"]["tasa_acierto_pct"])

    def test_rechaza_fechas_sin_zona(self):
        with tempfile.TemporaryDirectory() as carpeta:
            raiz = Path(carpeta)
            origen, db = raiz / "historial.json", raiz / "registros.sqlite3"
            origen.write_text(json.dumps({"schema": 1, "entries": [{
                "id": "x", "direccion": "BAJA", "resultado": "FALLO",
                "duracion_segundos": 60,
                "entrada_programada_utc": "2026-11-30T15:00:00",
                "vencimiento_utc": "2026-11-30T15:01:00",
            }]}))
            self.assertEqual(1, importar(origen, db)["ignorados"])
            self.assertEqual(0, importar(origen, db)["informe"]["total"])


if __name__ == "__main__":
    unittest.main()
