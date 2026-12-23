"""
Tests de las reglas de negocio protegidas en CLAUDE.md.
Si alguno falla después de un cambio, se rompió una regla acordada con RRHH.
"""
from datetime import date, time

import pandas as pd
import pytest

from config import HORA_FIN_TURNO, HORA_FIN_TURNO_BSAS
from services.permisos_service import (
    redondear_horas, minutos_entre, legajos_desconocidos, obtener_tope, excede_tope_por_permiso,
    horas_comprometidas_año, horas_fuera_tope_año, puede_compensar_por_politica,
    calcular_saldos, kpi_compensacion_acumulado, indicador_mensual,
    validar_permiso, obtener_hora_fin_turno, excepcion_horario_activa, generar_id,
    parse_dias_semana, hora_fin_normal, filtrar_permisos_rango,
    opciones_jornada, validar_jornada,
    motivos_para_planta, sugerir_motivo, estado_tope_persona, permiso_duplicado, ultimos_permisos,
)


# ── Redondeo ─────────────────────────────────────────────────
@pytest.mark.parametrize("minutos, esperado", [
    (None, 0), (0, 0), (29, 0), (29.9, 0), (30, 1), (60, 1), (89, 1),
    (90, 2), (149, 2), (150, 3), (209, 3), (270, 5), (300, 5),
])
def test_redondeo_regla_de_fabrica(minutos, esperado):
    assert redondear_horas(minutos) == esperado


def test_minutos_entre():
    assert minutos_entre(time(10, 0), time(11, 0)) == 60
    assert minutos_entre(time(10, 5), time(11, 0)) == 55


def test_minutos_entre_invertido_o_igual_es_cero():
    assert minutos_entre(time(16, 0), time(12, 10)) == 0
    assert minutos_entre(time(9, 0), time(9, 0)) == 0


def test_legajos_desconocidos():
    padron = {"2455", "2458", "9010"}
    assert legajos_desconocidos("2455,2458", padron) == []
    assert legajos_desconocidos("2455, 7777", padron) == ["7777"]
    assert legajos_desconocidos("24552458901090100000", padron) == ["24552458901090100000"]
    assert legajos_desconocidos("", padron) == []
    assert legajos_desconocidos(None, padron) == []


# ── Topes ────────────────────────────────────────────────────
def test_topes_por_planta():
    assert obtener_tope("NO") == 8
    assert obtener_tope("SI") == 16
    assert obtener_tope("NO", "Fábrica") == 8
    assert obtener_tope("SI", "Fábrica") == 16
    assert obtener_tope("NO", "Casa Central") == 10
    assert obtener_tope("SI", "Casa Central") == 10


def test_maximo_por_permiso_solo_bsas():
    assert excede_tope_por_permiso(5, "Casa Central")
    assert not excede_tope_por_permiso(4, "Casa Central")
    assert not excede_tope_por_permiso(8, "Fábrica")


def _permisos(filas):
    df = pd.DataFrame(filas, columns=["legajo", "nombre", "fecha", "motivo", "compensa", "horas_redondeadas"])
    df["fecha"] = pd.to_datetime(df["fecha"])
    return df


def test_consumido_año_excluye_fuera_de_tope_y_otros_años():
    p = _permisos([
        ("1", "A", "2026-03-01", "Banco / Cajero", "SI", 2),
        ("1", "A", "2026-04-01", "Renovación Carnet de Conducir", "SI", 3),
        ("1", "A", "2026-05-01", "Banco / Cajero", "NO", 4),
        ("1", "A", "2026-06-01", "Banco / Cajero", "ANULADO", 0),
        ("1", "A", "2025-12-01", "Banco / Cajero", "SI", 5),
        ("2", "B", "2026-03-01", "Banco / Cajero", "SI", 7),
    ])
    assert horas_comprometidas_año(p, "1", 2026) == 2
    assert horas_fuera_tope_año(p, "1", 2026) == 3
    assert horas_comprometidas_año(p, "1", 2025) == 5


def test_cupo_extra_solo_san_juan():
    p = _permisos([
        ("1", "A", "2026-04-01", "Renovación Carnet de Conducir", "SI", 3),
        ("2", "B", "2026-04-01", "Renovación Carnet de Conducir", "SI", 3),
    ])
    p["planta"] = ["Fábrica", "Casa Central"]
    assert horas_comprometidas_año(p, "1", 2026) == 0 and horas_fuera_tope_año(p, "1", 2026) == 3
    assert horas_comprometidas_año(p, "2", 2026) == 3 and horas_fuera_tope_año(p, "2", 2026) == 0


# ── Política de motivos ──────────────────────────────────────
def test_politica_motivos():
    assert puede_compensar_por_politica("Médico turno mañana", "Fábrica", False)
    assert not puede_compensar_por_politica("Médico propio", "Fábrica", False)
    assert puede_compensar_por_politica("Médico propio", "Fábrica", True)
    assert puede_compensar_por_politica("Médico propio", "Casa Central", False)
    assert puede_compensar_por_politica("Paro General", "Casa Central", False)
    assert not puede_compensar_por_politica("Paro General", "Fábrica", False)
    assert not puede_compensar_por_politica("ART", "Casa Central", False)
    assert puede_compensar_por_politica("ART", "Total", False)


# ── Saldos ───────────────────────────────────────────────────
def _comp(filas):
    df = pd.DataFrame(filas, columns=["legajo", "fecha_compensacion", "horas_compensadas"])
    df["fecha_compensacion"] = pd.to_datetime(df["fecha_compensacion"])
    return df


def test_saldo_acumulado_incluye_fuera_de_tope_y_oculta_no_positivos():
    p = _permisos([
        ("1", "A", "2026-02-01", "Banco / Cajero", "SI", 2),
        ("1", "A", "2026-05-01", "Promesa Bandera Primaria Hijo", "SI", 3),
        ("1", "A", "2026-05-02", "ART", "NO", 4),
        ("2", "B", "2026-02-01", "Banco / Cajero", "SI", 1),
    ])
    c = _comp([("1", "2026-06-01", 1), ("2", "2026-06-01", 2)])
    s = calcular_saldos(p, c)
    assert list(s["legajo"]) == ["1"]
    assert s.iloc[0]["debe"] == 5
    assert s.iloc[0]["saldo"] == 4


def test_saldo_hasta_fecha():
    p = _permisos([
        ("1", "A", "2026-02-01", "Banco / Cajero", "SI", 2),
        ("1", "A", "2026-07-01", "Banco / Cajero", "SI", 3),
    ])
    c = _comp([("1", "2026-08-01", 5)])
    s = calcular_saldos(p, c, hasta_fecha=date(2026, 3, 1))
    assert s.iloc[0]["saldo"] == 2


def test_kpi_y_mensual_con_tope_100():
    p = _permisos([("1", "A", "2026-02-01", "Banco / Cajero", "SI", 2)])
    c = _comp([("1", "2026-02-10", 5)])
    k = kpi_compensacion_acumulado(p, c)
    assert k["pct"] == 100 and k["hs_pendientes"] == 0
    m = indicador_mensual(p, c)
    assert m.iloc[0]["% Cumplimiento"] == 100


# ── Validaciones ─────────────────────────────────────────────
def test_validar_permiso():
    assert validar_permiso("X", "Guardia", False, time(9), time(10)) == []
    assert validar_permiso("", "", False, time(9), time(10))  # faltan datos
    assert validar_permiso("X", "G", False, time(10), time(9))  # entrada antes de salida
    assert validar_permiso("X", "G", True, time(15), time(15))  # S/R después del fin de turno
    assert validar_permiso("X", "G", True, time(11, 30), None, hora_fin_turno=time(11))


# ── Horarios especiales (Sin Retorno SJ) ─────────────────────
def _horarios(excluidos=""):
    return pd.DataFrame([{
        "id": "H1", "planta": "Fábrica",
        "desde": date(2026, 9, 1), "hasta": date(2026, 12, 31),
        "hora_fin": "11:00", "descripcion": "Reducción horaria", "activo": "SI",
        "excluidos_legajos": excluidos,
    }])


def test_horario_especial_aplica_en_rango_y_planta():
    h = _horarios()
    assert obtener_hora_fin_turno(h, "Fábrica", date(2026, 9, 17)) == time(11)
    assert obtener_hora_fin_turno(h, "Fábrica", date(2026, 8, 31)) == HORA_FIN_TURNO
    assert obtener_hora_fin_turno(h, "Casa Central", date(2026, 9, 17)) == HORA_FIN_TURNO_BSAS


def test_horario_especial_respeta_excluidos():
    h = _horarios(excluidos="100, 200")
    assert obtener_hora_fin_turno(h, "Fábrica", date(2026, 9, 17), legajo="100") == HORA_FIN_TURNO
    assert obtener_hora_fin_turno(h, "Fábrica", date(2026, 9, 17), legajo="300") == time(11)


def test_horario_especial_inactivo_o_mal_cargado_se_ignora():
    h = _horarios()
    h.loc[0, "activo"] = "NO"
    assert excepcion_horario_activa(h, "Fábrica", date(2026, 9, 17)) is None
    h = _horarios()
    h.loc[0, "hora_fin"] = "once"
    assert obtener_hora_fin_turno(h, "Fábrica", date(2026, 9, 17)) == HORA_FIN_TURNO


def test_sin_retorno_con_horario_reducido():
    # Caso real: salida 10:05 S/R con horario 6 a 11 → 55 min → 1h (no 5h).
    fin = obtener_hora_fin_turno(_horarios(), "Fábrica", date(2026, 9, 17))
    assert redondear_horas(minutos_entre(time(10, 5), fin)) == 1


# ── IDs ──────────────────────────────────────────────────────
def test_ids_no_se_repiten_en_el_mismo_segundo():
    ids = {generar_id("P") for _ in range(500)}
    assert len(ids) == 500
    assert all(i.startswith("P") for i in ids)


# ── Horarios por días y por persona (caso Bs. As. octubre 2026) ──
def test_horario_normal_por_planta():
    assert hora_fin_normal("Fábrica") == time(15)
    assert hora_fin_normal("Casa Central") == time(16)
    assert obtener_hora_fin_turno(None, "Casa Central", date(2026, 10, 27)) == time(16)


def test_parse_dias_semana():
    assert parse_dias_semana("") is None
    assert parse_dias_semana("LU,MA") == {0, 1}
    assert parse_dias_semana("lunes, Miércoles, sábado") == {0, 2, 5}
    assert parse_dias_semana("cualquiera") == set()


def _fila_h(id_, hora_fin, dias="", solo="", excluidos="", planta="Casa Central"):
    return {"id": id_, "planta": planta, "desde": date(2026, 10, 1), "hasta": date(2026, 12, 31),
            "hora_fin": hora_fin, "descripcion": id_, "activo": "SI",
            "excluidos_legajos": excluidos, "dias_semana": dias, "solo_legajos": solo}


def _horarios_bsas():
    # 7 a 13 para todos · 5 fijos con jornada completa 7 a 16 · rotativos 7 a 16 lunes y martes
    return pd.DataFrame([
        _fila_h("general", "13:00"),
        _fila_h("fijos", "16:00", solo="2455,2458,9010,9016,2411"),
        _fila_h("rotativos", "16:00", dias="LU,MA", solo="2459,9260,9236,9261"),
    ])


LUNES, MIERCOLES = date(2026, 10, 26), date(2026, 10, 28)


def test_bsas_general_fijos_y_rotativos():
    h = _horarios_bsas()
    assert obtener_hora_fin_turno(h, "Casa Central", LUNES, legajo="9999") == time(13)
    assert obtener_hora_fin_turno(h, "Casa Central", LUNES, legajo="2411") == time(16)
    assert obtener_hora_fin_turno(h, "Casa Central", MIERCOLES, legajo="2411") == time(16)
    assert obtener_hora_fin_turno(h, "Casa Central", LUNES, legajo="9260") == time(16)
    assert obtener_hora_fin_turno(h, "Casa Central", MIERCOLES, legajo="9260") == time(13)
    # Antes del 1/10 rige el horario normal de Bs. As.
    assert obtener_hora_fin_turno(h, "Casa Central", date(2026, 9, 30), legajo="9260") == time(16)


def test_horario_solo_legajos_no_aplica_sin_legajo_ni_en_otra_planta():
    h = _horarios_bsas()
    assert excepcion_horario_activa(h, "Casa Central", LUNES)["id"] == "general"
    assert obtener_hora_fin_turno(h, "Fábrica", LUNES, legajo="2411") == HORA_FIN_TURNO


def test_excluido_de_la_general_va_al_horario_normal():
    h = pd.DataFrame([_fila_h("general", "13:00", excluidos="2455")])
    assert obtener_hora_fin_turno(h, "Casa Central", LUNES, legajo="2455") == time(16)


def test_dias_invalidos_ignoran_la_fila():
    h = pd.DataFrame([_fila_h("mal", "13:00", dias="xx")])
    assert excepcion_horario_activa(h, "Casa Central", LUNES) is None


def test_san_juan_sin_columnas_nuevas_sigue_igual():
    h = _horarios()  # hoja sin dias_semana ni solo_legajos
    assert obtener_hora_fin_turno(h, "Fábrica", LUNES) == time(11)
    assert obtener_hora_fin_turno(h, "Fábrica", date(2026, 10, 25)) == time(11)  # domingo: sin días = todos


# ── Filtro por rango (mes productivo) ────────────────────────
def test_filtrar_permisos_rango_inclusive_y_ordenado():
    p = pd.DataFrame({
        "fecha": pd.to_datetime(["2026-10-24", "2026-09-28", "2026-10-23", "2026-09-27", "2026-10-01"]),
        "nombre": ["E", "B", "D", "A", "C"],
    })
    r = filtrar_permisos_rango(p, date(2026, 9, 28), date(2026, 10, 23))
    assert r["nombre"].tolist() == ["B", "C", "D"]


def test_filtrar_permisos_rango_vacio():
    assert filtrar_permisos_rango(pd.DataFrame(), date(2026, 1, 1), date(2026, 1, 31)).empty


# ── Jornada por permiso ──────────────────────────────────────
def test_opciones_jornada_sin_horarios_es_normal():
    o = opciones_jornada(None, "Casa Central", LUNES, "1")
    assert o == {"fin_reducido": None, "fin_normal": time(16), "fin_auto": time(16), "default": "normal"}


def test_opciones_jornada_reducido_por_defecto_y_excluido_normal():
    h = pd.DataFrame([_fila_h("general", "13:00", excluidos="2455")])
    o = opciones_jornada(h, "Casa Central", LUNES, "9999")
    assert o["fin_reducido"] == time(13) and o["default"] == "reducido" and o["fin_auto"] == time(13)
    ex = opciones_jornada(h, "Casa Central", LUNES, "2455")
    assert ex["fin_reducido"] == time(13) and ex["default"] == "normal" and ex["fin_auto"] == time(16)


def test_opciones_jornada_fila_solo_legajos_con_otra_hora_es_otro():
    h = pd.DataFrame([_fila_h("general", "13:00"), _fila_h("uno", "15:30", solo="7")])
    o = opciones_jornada(h, "Casa Central", LUNES, "7")
    assert o["default"] == "otro" and o["fin_auto"] == time(15, 30) and o["fin_reducido"] == time(13)


def test_opciones_jornada_excepcion_igual_a_la_normal_no_es_reducido():
    h = pd.DataFrame([_fila_h("igual", "16:00")])
    o = opciones_jornada(h, "Casa Central", LUNES, "1")
    assert o["fin_reducido"] is None and o["default"] == "normal"


def test_validar_jornada():
    fin = time(13)
    assert validar_jornada(time(12, 10), time(12, 50), False, fin) == []
    e = validar_jornada(time(13, 0), time(13, 30), False, fin)
    assert len(e) == 2 and "Salió a las 13:00, después del fin de su jornada (13:00)" in e[0]
    assert "Volvió a las 13:30, después del fin de su jornada (13:00)" in e[1]
    # S/R bloqueado no evalúa el regreso; sin regreso tampoco
    assert validar_jornada(time(10), time(18), True, fin) == []
    assert validar_jornada(time(10), None, False, fin) == []
    assert validar_jornada(time(14), None, True, fin)  # igual valida la salida


def test_validar_permiso_acepta_horas_vacias():
    e = validar_permiso("X", "G", False, None, None, hora_fin_turno=None)
    assert "Falta la hora en que salió." in e and "Falta la hora en que volvió." in e
    assert validar_permiso("X", "G", True, time(9), None, hora_fin_turno=None) == []


# ── Motivos por planta y sugerencia para "Otro" ──────────────
def test_motivos_para_planta_filtra_ordena_y_deja_otro_al_final():
    sj, ba = motivos_para_planta("Fábrica"), motivos_para_planta("Casa Central")
    assert sj[-1] == ba[-1] == "Otro"
    assert not {"Jardín", "Trámite Automotor", "Paro General"} & set(sj)
    assert not {"Médico turno mañana", "Promesa Bandera Primaria Hijo",
                "Adaptación Jardín / 2do Grado Hijo"} & set(ba)
    assert {"Jardín", "Paro General"} <= set(ba) and "Médico turno mañana" in sj
    assert sj[:-1] == sorted(sj[:-1], key=lambda m: m.lower().replace("é", "e").replace("á", "a"))
    # las políticas no cambian: Paro General sigue compensando en Bs. As.
    assert puede_compensar_por_politica("Paro General", "Casa Central", False)


@pytest.mark.parametrize("texto, esperado", [
    ("medico", "Médico propio"),
    ("Médico", "Médico propio"),
    ("banco", "Banco / Cajero"),
    ("Bancoo", "Banco / Cajero"),
    ("escribania", "Escribanía"),
    ("acto escolar", None),     # sin parecido razonable: mejor no sugerir que sugerir mal
    ("", None),
    ("ab", None),
])
def test_sugerir_motivo(texto, esperado):
    assert sugerir_motivo(texto, motivos_para_planta("Casa Central")) == esperado


def test_sugerir_motivo_solo_entre_los_motivos_de_la_planta():
    assert sugerir_motivo("paro general", motivos_para_planta("Casa Central")) == "Paro General"
    assert sugerir_motivo("paro general", motivos_para_planta("Fábrica")) is None


# ── Tope y política juntos (tarjeta del guardia) ─────────────
def _permisos_df(filas):
    df = pd.DataFrame(filas, columns=["legajo", "fecha", "compensa", "horas_redondeadas", "motivo",
                                      "planta", "hora_salida", "hora_entrada"])
    df["fecha"] = pd.to_datetime(df["fecha"])
    return df


def test_estado_tope_persona_san_juan_normal_lider_y_cupo_extra():
    p = _permisos_df([("1", "2026-03-01", "SI", 8, "Banco / Cajero", "Fábrica", "10:00", "11:00"),
                   ("1", "2026-03-02", "SI", 4, "Renovación Carnet de Conducir", "Fábrica", "10:00", "11:00")])
    e = estado_tope_persona(p, "1", 2026, "Banco / Cajero", "Fábrica", False)
    assert e["tope"] == 8 and e["consumido"] == 8 and e["alcanzado"] and not e["puede_compensar"]
    assert estado_tope_persona(p, "1", 2026, "Banco / Cajero", "Fábrica", True)["puede_compensar"]  # líder 16h
    x = estado_tope_persona(p, "1", 2026, "Renovación Carnet de Conducir", "Fábrica", False)
    assert x["cupo_extra"] and x["tope"] == 4 and x["alcanzado"]
    assert estado_tope_persona(p, "1", 2027, "Banco / Cajero", "Fábrica", False)["consumido"] == 0


def test_estado_tope_persona_bsas_y_politica():
    p = _permisos_df([("1", "2026-03-01", "SI", 6, "Banco / Cajero", "Casa Central", "10:00", "11:00")])
    e = estado_tope_persona(p, "1", 2026, "Banco / Cajero", "Casa Central", False)
    assert e["tope"] == 10 and e["disponible"] == 4 and e["puede_compensar"] and not e["cupo_extra"]
    f = estado_tope_persona(p, "1", 2026, "Familiar enfermo", "Fábrica", False)
    assert not f["politica_ok"] and not f["puede_compensar"]
    assert estado_tope_persona(p, "1", 2026, None, "Fábrica", False)["politica_ok"]


def test_permiso_duplicado_ignora_anulados_y_otras_fechas():
    p = _permisos_df([("1", "2026-03-01", "SI", 1, "Banco / Cajero", "Fábrica", "10:00", "11:00"),
                   ("2", "2026-03-01", "ANULADO", 0, "Banco / Cajero", "Fábrica", "10:00", "11:00")])
    assert permiso_duplicado(p, "1", date(2026, 3, 1))["hora_salida"] == "10:00"
    assert permiso_duplicado(p, "1", date(2026, 3, 2)) is None
    assert permiso_duplicado(p, "2", date(2026, 3, 1)) is None
    assert permiso_duplicado(pd.DataFrame(), "1", date(2026, 3, 1)) is None


def test_ultimos_permisos_ordena_por_carga_y_limita():
    filas = [(str(i), "2026-03-01", "SI", 1, "Banco / Cajero", "Fábrica", "10:00", "S/R" if i == 3 else "11:00")
             for i in range(20)]
    p = _permisos_df(filas)
    p["nombre"] = [f"N{i}" for i in range(20)]
    p["sin_retorno"] = ["SI" if i == 3 else "NO" for i in range(20)]
    p["timestamp"] = [f"2026-03-0{1 + i // 10} 09:{i % 10:02d}:00" for i in range(20)]
    u = ultimos_permisos(p, 15)
    assert len(u) == 15 and u["Nombre"].iloc[0] == "N19"
    assert u["Cargado"].iloc[0] == "02/03 09:09"
    r = ultimos_permisos(p[p["nombre"] == "N3"], 15).iloc[0]
    assert r["Volvió"] == "—" and r["No volvió"] == "Sí" and r["Recupera"] == "Sí"
    assert ultimos_permisos(pd.DataFrame()).empty


def test_validar_jornada_sin_retorno_sugerido_mensaje_propio():
    e = validar_jornada(time(10), time(16, 30), False, time(16), sin_retorno_sugerido=True)
    assert len(e) == 1 and "Con 'No volvió' se cuenta hasta el fin de su jornada (16:00)" in e[0]
    assert "Otro horario" in e[0] and "marcá 'No volvió'" not in e[0]
    assert validar_jornada(time(10), time(16), False, time(16), sin_retorno_sugerido=True) == []


def test_validar_permiso_hora_vacia_con_no_volvio_sugerido():
    e = validar_permiso("X", "G", False, time(9), None, hora_fin_turno=None, sin_retorno_sugerido=True)
    assert e == ["Falta la hora de fin de jornada."]
