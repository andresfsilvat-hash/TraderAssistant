"""Pronósticos independientes por horizonte para el supervisor (solo simulación).

Lee únicamente la serie de mid bid/ask IEX recibida antes de emitir la señal.
No usa resultados futuros, no utiliza IQ Option ni envía órdenes. Los umbrales
son experimentales, NO calibrados. ESPERAR no cuenta como acierto o fallo.
"""
from __future__ import annotations

from math import isfinite, sqrt

DURACIONES = (30, 45, 60, 120, 300)
VERSION = "iex-5h-prospectivo-exp2"
MIN_PUNTOS = 5
# Necesitamos histórico real de cada escala; no extrapolar 30s como 5 min.
HISTORIAL_MINIMO = 0.70
MIN_MOVIMIENTO_RELATIVO = 0.00015


def _serie(mercado, marca_utc):
    puntos = mercado.get("quote_points") or []
    if not isinstance(puntos, list):
        return []
    datos = {}
    for p in puntos:
        if not isinstance(p, dict):
            continue
        try:
            t = int(p["time"])
            valor = float(p["value"])
        except (ValueError, TypeError, KeyError, OverflowError):
            continue
        if isfinite(valor) and valor > 0 and 0 <= marca_utc-t <= 600:
            datos[t] = valor
    return sorted(datos.items())


def _independiente(datos, duracion, spread_rel):
    ventana = [(t, p) for t, p in datos if t >= datos[-1][0] - duracion]
    if len(ventana) < MIN_PUNTOS:
        return {"direccion": "ESPERAR", "motivo": "Pocos puntos en el horizonte"}
    cobertura = ventana[-1][0]-ventana[0][0]
    if cobertura < HISTORIAL_MINIMO*duracion:
        return {"direccion": "ESPERAR", "motivo": "Histórico insuficiente para el horizonte"}
    t0 = ventana[0][0]
    xx = [(t-t0) for t, _ in ventana]
    yy = [p for _, p in ventana]
    mx, my = sum(xx)/len(xx), sum(yy)/len(yy)
    denom = sum((x-mx)**2 for x in xx)
    if denom == 0:
        return {"direccion": "ESPERAR", "motivo": "Sin variación temporal"}
    pendiente = sum((x-mx)*(y-my) for x, y in zip(xx, yy))/denom
    # Cada horizonte calcula su propia pendiente; la dirección NO se hereda.
    variacion = pendiente*duracion/yy[-1]
    mitad = yy[len(yy)//2]
    impulso = (yy[-1]-mitad)/yy[-1]
    estimado = 0.75*variacion+0.25*impulso
    cambios = [(b-a)/a for a, b in zip(yy, yy[1:])]
    ruido = sqrt(sum(z*z for z in cambios)/len(cambios)) if cambios else 0.0
    # El spread se usa como fricción de información, no como rendimiento.
    umbral = max(MIN_MOVIMIENTO_RELATIVO, spread_rel*1.5, ruido*0.45)
    categoria_ruido = "alto" if ruido > 0.001 else "medio" if ruido > 0.0003 else "bajo"
    categoria_senal = "fuerte" if abs(estimado) >= 2*umbral else "moderada"
    evidencia = {
        "horizonte_segundos": duracion, "ventana_observada_segundos": cobertura,
        "puntos": len(ventana),
        "pendiente_relativa": round(variacion, 8),
        "impulso_relativo": round(impulso, 8),
        "ruido_relativo": round(ruido, 8),
        "umbral_relativo": round(umbral, 8),
        "estimacion_relativa": round(estimado, 8),
        "patron": f"V1|{duracion}|{categoria_ruido}|{categoria_senal}|"
                  f"{'alcista' if variacion>0 else 'bajista' if variacion<0 else 'plana'}|"
                  f"{'alcista' if impulso>0 else 'bajista' if impulso<0 else 'plano'}",
    }
    if abs(estimado) < umbral:
        return {"direccion": "ESPERAR", "motivo": "Movimiento estimado bajo el umbral",
                "evidencia": evidencia}
    # No se presupone que una señal válida a 30s también lo sea a 300s.
    return {"direccion": "SUBE" if estimado > 0 else "BAJA",
            "motivo": "Hipótesis por horizonte NO validada", "evidencia": evidencia}


def predecir_horizontes(mercado, marca_utc):
    """Cinco decisiones independientes tomadas ANTES de observar resultados."""
    resultado = {str(d): {"direccion": "ESPERAR", "motivo": "Datos no válidos"}
                 for d in DURACIONES}
    if not isinstance(mercado, dict) or mercado.get("symbol") != "NVDA" or str(mercado.get("feed", "")).strip().upper() != "IEX":
        return resultado
    quote = mercado.get("last_quote") or {}
    try:
        bid, ask = float(quote["bid"]), float(quote["ask"])
        if not (isfinite(bid) and isfinite(ask) and 0 < bid <= ask):
            return resultado
    except (ValueError, TypeError, KeyError):
        return resultado
    datos = _serie(mercado, marca_utc)
    if not datos or marca_utc-datos[-1][0] > 10:
        return {str(d): {"direccion": "ESPERAR", "motivo": "Serie IEX desactualizada"}
                for d in DURACIONES}
    spread_rel = (ask-bid)/((ask+bid)/2)
    return {str(d): _independiente(datos, d, spread_rel) for d in DURACIONES}
