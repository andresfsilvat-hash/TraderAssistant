"""Pruebas de patrones recurrentes sobre eventos IEX, sin broker ni NAS."""
from datetime import datetime, timedelta, timezone
import json
import sqlite3
import unittest
from supervisor.patrones_nvda import analizar


class PatronesNVDA(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.executescript("""
        CREATE TABLE eventos (
          id TEXT PRIMARY KEY, simbolo TEXT, direccion TEXT, entrada_utc TEXT,
          origen TEXT, evidencia_json TEXT, creado_utc TEXT);
        CREATE TABLE horizontes (
          evento_id TEXT, duracion INTEGER, vencimiento_utc TEXT,
          entrada_precio REAL, entrada_cotizada_utc TEXT, salida_precio REAL,
          salida_cotizada_utc TEXT, resultado TEXT, motivo TEXT);
        """)
        self.t=datetime(2026,11,30,15,0,tzinfo=timezone.utc)

    def insertar(self, ident, dt, resultado, *, voto="SUBE", evidencia=True):
        d={"candidato":{"evidencias":[
            {"indicador":"MACD histograma","voto":voto,"peso":3},
            {"indicador":"Precio / SMA20","voto":voto,"peso":2}]}} if evidencia else {}
        self.db.execute("INSERT INTO eventos VALUES(?,?,?,?,?,?,?)",
                        (ident,"NVDA","SUBE",dt.isoformat(),"ALPACA_IEX",
                         json.dumps(d),dt.isoformat()))
        for duracion in (30,60,120):
            self.db.execute("INSERT INTO horizontes VALUES (?,?,?,?,?,?,?,?,?)",
                            (ident,duracion,dt.isoformat(),100,dt.isoformat(),
                             101,dt.isoformat(),resultado,None))

    def test_recurrencia_sin_inflar_ocurrencias(self):
        self.insertar("a",self.t,"ACIERTO")
        self.insertar("b",self.t+timedelta(minutes=4),"FALLO")
        self.insertar("c",self.t+timedelta(minutes=9),"ACIERTO")
        out=analizar(self.db)
        self.assertEqual(3,out["candidatos_total"])
        self.assertEqual(1,out["patrones_distintos"])
        patron=next(iter(out["patrones"].values()))
        self.assertEqual(3,patron["veces_detectado"])
        self.assertEqual([240.0,300.0],patron["intervalos_repeticion_segundos"])
        self.assertEqual(270.0,patron["mediana_repeticion_segundos"])
        self.assertEqual(66.67,patron["por_duracion"]["60"]["tasa_acierto_pct"])

    def test_votos_distintos_forman_patrones_distintos(self):
        self.insertar("a",self.t,"ACIERTO",voto="SUBE")
        self.insertar("b",self.t+timedelta(minutes=1),"FALLO",voto="BAJA")
        self.assertEqual(2,analizar(self.db)["patrones_distintos"])

    def test_no_inventar_firma_si_falta_evidencia(self):
        self.insertar("a",self.t,"ACIERTO",evidencia=False)
        r=analizar(self.db)
        self.assertEqual(1,r["candidatos_sin_evidencia_para_patron"])
        self.assertEqual(0,r["patrones_distintos"])


if __name__=="__main__":
    unittest.main()
