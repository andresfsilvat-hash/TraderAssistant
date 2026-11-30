"""Filtro experimental NVDA: NO se integra en la API ni produce órdenes.

Opera sobre candidatos ya calculados por el motor V5. No es modelo predictivo
validado ni una probabilidad calibrada. Debe evaluarse prospectivamente en
paralelo antes de habilitar su uso en cualquier interfaz.
"""
from __future__ import annotations

VERSION = "nvda-filtro-experimental-v1"
MIN_CONFLUENCIA = 80
MAX_PESO_CONTRA = 2
REQUIRED = ("MACD histograma", "Precio / SMA20", "Retorno 3min")


def evaluar_candidato(candidato):
    """Devuelve SUBE/BAJA solo si pasa filtros conservadores; en otro caso ESPERAR.

    Importante: estos indicadores están correlacionados. Un umbral alto no
    demuestra ventaja estadística y no reemplaza validación fuera de muestra.
    """
    base = {"version": VERSION, "estado": "ESPERAR", "direccion": None,
            "motivos": [], "operativa_autorizada": False}
    if not isinstance(candidato, dict) or candidato.get("disponible") is not True:
        return dict(base, motivos=["Candidato original no disponible"])
    direccion = candidato.get("direccion")
    if direccion not in ("SUBE", "BAJA"):
        return dict(base, motivos=["Dirección no válida"])
    pruebas = candidato.get("evidencias")
    if not isinstance(pruebas, list) or not pruebas:
        return dict(base, motivos=["Sin evidencias verificables"])
    votos = {}
    for item in pruebas:
        if not isinstance(item, dict):
            return dict(base, motivos=["Evidencia mal formada"])
        etiqueta = item.get("indicador")
        voto = item.get("voto")
        peso = item.get("peso")
        if (not isinstance(etiqueta, str) or etiqueta in votos
                or voto not in ("SUBE", "BAJA")
                or type(peso) is not int or peso <= 0):
            return dict(base, motivos=["Votos o pesos inválidos/duplicados"])
        votos[etiqueta] = (voto, peso)
    favor = sum(peso for voto, peso in votos.values() if voto == direccion)
    contra = sum(peso for voto, peso in votos.values() if voto != direccion)
    concordancia = round(100 * favor / (favor + contra))
    if candidato.get("puntaje_concordancia") != concordancia:
        return dict(base, motivos=["Confluencia declarada incoherente con evidencias"])
    motivos = []
    if concordancia < MIN_CONFLUENCIA:
        motivos.append("Concordancia insuficiente")
    if contra > MAX_PESO_CONTRA:
        motivos.append("Demasiado peso contradictorio")
    for nombre in REQUIRED:
        if nombre not in votos or votos[nombre][0] != direccion:
            motivos.append(f"{nombre} no confirma la dirección")
    # Nunca forzar dirección ni abrir una operación en caso de empate/discrepancia.
    if motivos:
        return dict(base, motivos=motivos, confluencia=concordancia,
                    peso_contra=contra)
    return dict(base, estado="CANDIDATO_EXPERIMENTAL", direccion=direccion,
                motivos=["Superó filtros estáticos; NO validado para operar"],
                confluencia=concordancia, peso_contra=contra)
