"""
Tests de escritura contra un Sheet falso: verifican que se escribe en la
columna correcta por NOMBRE, que las personas se buscan por legajo y que
una hoja con columnas faltantes da error claro en vez de correr datos.
"""
import pytest

from repositories import sheets_repo as repo
from tests.fake_sheet import (
    workbook_base, HEADERS_HORARIOS, FakeWorksheet, HEADERS_PERMISOS, HEADERS_PERMISOS_VIEJA,
)


@pytest.fixture
def wb(monkeypatch):
    wb = workbook_base()
    monkeypatch.setattr(repo, "get_workbook", lambda gc: wb)
    import streamlit as st
    st.cache_data.clear()
    return wb


def test_normalizar_motivo_respeta_motivos_oficiales():
    from config import MOTIVOS_LISTA
    for m in MOTIVOS_LISTA:
        assert repo.normalizar_motivo(m) == m
        assert repo.normalizar_motivo(f"  {m.upper()} ") == m
    assert repo.normalizar_motivo("bco") == "Banco / Cajero"
    assert repo.normalizar_motivo("IPV") == "Trámite personal"
    assert repo.normalizar_motivo("turno con hijo especial") == "Turno Con Hijo Especial"
    assert repo.normalizar_motivo("") == "Otro"


def test_ordenar_por_encabezado_respeta_orden_del_sheet():
    valores, desc = repo.ordenar_por_encabezado({"b": 2, "a": 1}, ["a", "x", "b"])
    assert valores == [1, "", 2] and desc == []


def test_ordenar_por_encabezado_falta_obligatoria():
    with pytest.raises(ValueError, match="excluidos_legajos"):
        repo.ordenar_por_encabezado({"a": 1, "excluidos_legajos": "1"}, ["a"])


def test_ordenar_por_encabezado_descarta_opcional():
    valores, desc = repo.ordenar_por_encabezado({"a": 1, "es_lider": "SI"}, ["a"], opcionales=("es_lider",))
    assert valores == [1] and desc == ["es_lider"]


# ── Bug 1: marcar inactivo pisaba la planta ──────────────────
def test_marcar_inactivo_escribe_activo_y_no_toca_planta(wb):
    assert repo.marcar_activo(None, "2001", "NO")
    fila = wb.worksheet("padron").as_dicts()[0]
    assert fila["activo"] == "NO"
    assert fila["planta"] == "Fábrica"


def test_marcar_activo_busca_solo_en_columna_legajo(wb):
    # "2001" aparece como legajo de Ana; ningún otro campo debe coincidir
    assert not repo.marcar_activo(None, "9999", "NO")
    assert all(f["activo"] == "SI" for f in wb.worksheet("padron").as_dicts())


def test_eliminar_por_legajo(wb):
    assert repo.eliminar_empleado_padron(None, "2002")
    legajos = [f["legajo"] for f in wb.worksheet("padron").as_dicts()]
    assert legajos == ["2001", "3001"]


def test_agregar_empleado_sin_columna_es_lider_avisa(wb):
    desc = repo.agregar_empleado(None, "2003", "nueva, persona", "CALIDAD", "Fábrica", "EXEMPT", "SI")
    assert desc == ["es_lider"]
    ultima = wb.worksheet("padron").as_dicts()[-1]
    assert ultima["nombre"] == "NUEVA, PERSONA"
    assert ultima["planta"] == "Fábrica" and ultima["activo"] == "SI"


# ── Corrección de permisos por nombre de columna ─────────────
def test_corregir_horas_manual(wb):
    assert repo.corregir_permiso(None, "P1", "Corregir horas manualmente", "Horario reducido", "RRHH", nuevas_horas=1.0)
    f = wb.worksheet("permisos").as_dicts()[0]
    assert f["horas_redondeadas"] == 1.0 and isinstance(f["horas_redondeadas"], float)
    assert f["compensa"] == "SI"
    assert "5h → 1.0h" in f["registrado_por"]


def test_anular_no_borra(wb):
    assert repo.corregir_permiso(None, "P1", "Anular registro", "Duplicado", "RRHH")
    f = wb.worksheet("permisos").as_dicts()[0]
    assert f["compensa"] == "ANULADO" and f["horas_redondeadas"] == 0 and not isinstance(f["horas_redondeadas"], str)


def test_corregir_id_inexistente(wb):
    assert not repo.corregir_permiso(None, "NOEXISTE", "Anular registro", "x", "y")


def test_guardar_permiso_en_orden_del_sheet(wb):
    fila = {
        "id": "P2", "fecha": "2026-10-13", "legajo": "2002", "nombre": "GOMEZ, LUIS",
        "hora_salida": "08:00", "hora_entrada": "09:00", "sin_retorno": "NO",
        "motivo": "Banco / Cajero", "compensa": "SI", "minutos_reales": 60,
        "horas_redondeadas": 1.0, "registrado_por": "G", "planta": "Fábrica",
        "timestamp": "2026-10-13 09:00:00",
    }
    repo.guardar_permiso(None, fila)
    assert wb.worksheet("permisos").as_dicts()[-1] == {**fila, "fin_jornada": ""}


# ── Horarios especiales con la hoja como está hoy ────────────
def _excepcion(excluidos=""):
    return {
        "id": "H1", "planta": "Fábrica", "desde": "2026-09-01", "hasta": "2026-12-31",
        "hora_fin": "11:00", "descripcion": "Reducción horaria", "activo": "SI",
        "excluidos_legajos": excluidos, "creado_por": "RRHH", "timestamp": "2026-10-13 08:00:00",
    }


def test_horario_sin_excluidos_funciona_con_hoja_vieja(wb):
    repo.guardar_excepcion_horario(None, _excepcion())
    f = wb.worksheet("config_horarios").as_dicts()[0]
    assert f["creado_por"] == "RRHH" and f["timestamp"] == "2026-10-13 08:00:00"


def test_horario_con_excluidos_y_hoja_vieja_da_error_claro(wb):
    with pytest.raises(ValueError, match="excluidos_legajos"):
        repo.guardar_excepcion_horario(None, _excepcion("2002"))
    assert wb.worksheet("config_horarios").as_dicts() == []


def test_horario_con_excluidos_y_hoja_nueva(wb):
    wb.hojas["config_horarios"] = FakeWorksheet(HEADERS_HORARIOS)
    repo.guardar_excepcion_horario(None, _excepcion("2002"))
    assert repo.editar_excluidos_horario(None, "H1", ["2002", "2001"])
    assert wb.worksheet("config_horarios").as_dicts()[0]["excluidos_legajos"] == "2002,2001"
    assert repo.desactivar_excepcion_horario(None, "H1")
    assert wb.worksheet("config_horarios").as_dicts()[0]["activo"] == "NO"


def test_config_app_crea_y_actualiza(wb):
    repo.actualizar_config_app(None, "password_rrhh", "h1", "Fede")
    repo.actualizar_config_app(None, "password_rrhh", "h2", "Fede")
    filas = wb.worksheet("config_app").as_dicts()
    assert len(filas) == 1 and filas[0]["valor"] == "h2"


# ── Horarios por días / por persona y edición desde el panel ─
from tests.fake_sheet import HEADERS_HORARIOS_COMPLETA  # noqa: E402


def test_horario_con_dias_en_hoja_sin_columna_da_error_claro(wb):
    wb.hojas["config_horarios"] = FakeWorksheet(HEADERS_HORARIOS)
    with pytest.raises(ValueError, match="dias_semana"):
        repo.guardar_excepcion_horario(None, {**_excepcion(), "dias_semana": "LU,MA"})
    assert wb.worksheet("config_horarios").as_dicts() == []


def test_horario_completo_se_lee_con_columnas_nuevas(wb):
    wb.hojas["config_horarios"] = FakeWorksheet(HEADERS_HORARIOS_COMPLETA)
    repo.guardar_excepcion_horario(None, {**_excepcion(), "dias_semana": "LU,MA", "solo_legajos": "3001"})
    df = repo.leer_config_horarios(None)
    assert df.iloc[0]["dias_semana"] == "LU,MA" and df.iloc[0]["solo_legajos"] == "3001"
    assert df.iloc[0]["creado_por"] == "RRHH"


def test_hoja_vieja_lee_columnas_nuevas_vacias(wb):
    repo.guardar_excepcion_horario(None, _excepcion())  # hoja sin columnas opcionales
    df = repo.leer_config_horarios(None)
    assert df.iloc[0]["dias_semana"] == "" and df.iloc[0]["solo_legajos"] == ""
    assert df.iloc[0]["excluidos_legajos"] == ""


def test_editar_horario_por_nombre_de_columna_y_audita(wb):
    wb.hojas["config_horarios"] = FakeWorksheet(HEADERS_HORARIOS_COMPLETA)
    repo.guardar_excepcion_horario(None, _excepcion())
    assert repo.editar_excepcion_horario(None, "H1", {
        "hasta": "2027-01-31", "hora_fin": "13:00", "dias_semana": "LU,MA", "solo_legajos": "3001",
    }, "Ailen")
    f = wb.worksheet("config_horarios").as_dicts()[0]
    assert f["hasta"] == "2027-01-31" and f["hora_fin"] == "13:00"
    assert f["dias_semana"] == "LU,MA" and f["solo_legajos"] == "3001"
    assert f["planta"] == "Fábrica" and f["activo"] == "SI"
    assert f["creado_por"].startswith("RRHH | editado por Ailen")


def test_editar_horario_columna_faltante_no_escribe_nada(wb):
    wb.hojas["config_horarios"] = FakeWorksheet(HEADERS_HORARIOS)
    repo.guardar_excepcion_horario(None, _excepcion())
    with pytest.raises(ValueError, match="solo_legajos"):
        repo.editar_excepcion_horario(None, "H1", {"hora_fin": "13:00", "solo_legajos": "3001"}, "Ailen")
    assert wb.worksheet("config_horarios").as_dicts()[0]["hora_fin"] == "11:00"
    # Vacío en una columna que no existe: se ignora, el resto se guarda
    assert repo.editar_excepcion_horario(None, "H1", {"hora_fin": "13:00", "solo_legajos": ""}, "Ailen")
    assert wb.worksheet("config_horarios").as_dicts()[0]["hora_fin"] == "13:00"


def test_editar_horario_campo_no_editable(wb):
    with pytest.raises(ValueError, match="planta"):
        repo.editar_excepcion_horario(None, "H1", {"planta": "Todas"}, "Ailen")


# ── Líderes: solo desde la columna es_lider del padrón ───────
def test_padron_sin_columna_es_lider_nadie_es_lider(wb):
    repo.leer_padron.clear()
    df = repo.leer_padron(None)
    assert set(df["es_lider"]) == {"NO"}


def test_padron_es_lider_normaliza_valores(wb):
    from tests.fake_sheet import HEADERS_PADRON
    wb.hojas["padron"] = FakeWorksheet(HEADERS_PADRON + ["es_lider"], [
        ["2001", "PEREZ, ANA", "COSTURA", "", "Fábrica", "SI", "HOURLY DIRECT", " si "],
        ["2002", "GOMEZ, LUIS", "CALIDAD", "", "Fábrica", "SI", "NON EXEMPT", ""],
        ["2003", "DIAZ, EVA", "CALIDAD", "", "Fábrica", "SI", "NON EXEMPT", "X"],
    ])
    repo.leer_padron.clear()
    df = repo.leer_padron(None)
    assert list(df["es_lider"]) == ["SI", "NO", "NO"]


# ── Escritura RAW: Sheets no debe "interpretar" listas de legajos ──
def test_editar_horario_conserva_listas_de_legajos_exactas(wb):
    from tests.fake_sheet import HEADERS_HORARIOS_COMPLETA
    wb.hojas["config_horarios"] = FakeWorksheet(HEADERS_HORARIOS_COMPLETA, [[
        "H1", "Fábrica", "2026-09-01", "2026-12-31", "11:00", "Red", "SI", "", "RRHH", "", "", "",
    ]])
    assert repo.editar_excepcion_horario(
        None, "H1", {"excluidos_legajos": "2455,2458", "solo_legajos": "3001,3002",
                     "desde": "2026-10-01", "hora_fin": "12:30"}, "Ana")
    repo.leer_config_horarios.clear()
    df = repo.leer_config_horarios(None)
    assert df.iloc[0]["excluidos_legajos"] == "2455,2458"
    assert df.iloc[0]["solo_legajos"] == "3001,3002"
    assert df.iloc[0]["hora_fin"] == "12:30"
    assert repo.editar_excluidos_horario(None, "H1", ["2455", "2458", "9010"])
    repo.leer_config_horarios.clear()
    assert repo.leer_config_horarios(None).iloc[0]["excluidos_legajos"] == "2455,2458,9010"


def test_corregir_permiso_deja_horas_como_numero(wb):
    assert repo.corregir_permiso(None, "P1", "Anular registro", "Duplicado", "RRHH")
    h = wb.worksheet("permisos").as_dicts()[0]["horas_redondeadas"]
    assert h == 0 and not isinstance(h, str)


def test_lectura_de_celda_numerica_danada_sin_notacion_cientifica(wb):
    from tests.fake_sheet import HEADERS_HORARIOS_COMPLETA
    wb.hojas["config_horarios"] = FakeWorksheet(HEADERS_HORARIOS_COMPLETA, [[
        "H1", "Fábrica", "2026-09-01", "2026-12-31", "11:00", "Red", "SI",
        24552458901090100000.0, "RRHH", "", "", "",
    ]])
    repo.leer_config_horarios.clear()
    v = repo.leer_config_horarios(None).iloc[0]["excluidos_legajos"]
    assert v.isdigit() and v.startswith("2455245890109") and len(v) == 20  # sin "e+19"


def test_ningun_camino_del_repo_usa_update_cell(wb, monkeypatch):
    def prohibido(*a, **k):
        raise AssertionError("update_cell escribe USER_ENTERED: usar _escribir_celda")
    for ws in wb.hojas.values():
        monkeypatch.setattr(ws, "update_cell", prohibido)
    repo.corregir_permiso(None, "P1", "Cambiar compensa=SI a NO", "x", "RRHH")
    repo.corregir_permiso(None, "P1", "Cambiar compensa=NO a SI", "x", "RRHH")
    repo.corregir_permiso(None, "P1", "Corregir horas manualmente", "x", "RRHH", nuevas_horas=2)
    repo.marcar_activo(None, "2001", "NO")
    repo.actualizar_config_app(None, "password_guardia", "abc", "RRHH")
    repo.actualizar_config_app(None, "password_guardia", "def", "RRHH")
    wb.hojas["config_horarios"].rows.append(
        ["H9", "Fábrica", "2026-09-01", "2026-12-31", "11:00", "R", "SI", "RRHH", ""])
    for ws_ in [wb.hojas["config_horarios"]]:
        monkeypatch.setattr(ws_, "update_cell", prohibido)
    repo.desactivar_excepcion_horario(None, "H9")
    # columnas opcionales ausentes en la hoja vieja: no se editan, pero la auditoría sí se escribe
    repo.editar_excepcion_horario(None, "H9", {"hora_fin": "10:00"}, "Ana")


# ── Lectura: gspread numericise_all rompía "2455,2458" al leer ──
def test_excluidos_con_varios_legajos_se_leen_exactos_al_guardar_y_editar(wb):
    from datetime import date
    from services.permisos_service import excepcion_horario_activa, obtener_hora_fin_turno
    from tests.fake_sheet import HEADERS_HORARIOS_COMPLETA
    wb.hojas["config_horarios"] = FakeWorksheet(HEADERS_HORARIOS_COMPLETA)
    repo.guardar_excepcion_horario(None, {
        "id": "H1", "planta": "Casa Central", "desde": "2026-01-01", "hasta": "2026-12-31",
        "hora_fin": "9:00", "descripcion": "Red", "activo": "SI",
        "excluidos_legajos": "2455,2458", "creado_por": "RRHH", "timestamp": "",
        "dias_semana": "", "solo_legajos": "",
    })
    repo.leer_config_horarios.clear()
    df = repo.leer_config_horarios(None)
    assert df.iloc[0]["excluidos_legajos"] == "2455,2458"
    assert df.iloc[0]["hora_fin"] == "9:00"   # "9:00" también parsea con %H:%M
    assert excepcion_horario_activa(df, "Casa Central", date(2026, 5, 4), legajo="2458") is None
    assert excepcion_horario_activa(df, "Casa Central", date(2026, 5, 4), legajo="2001") is not None
    assert obtener_hora_fin_turno(df, "Casa Central", date(2026, 5, 4), legajo="2001").hour == 9

    assert repo.editar_excepcion_horario(None, "H1", {"excluidos_legajos": "2455,2458,9010"}, "Ana")
    repo.leer_config_horarios.clear()
    df = repo.leer_config_horarios(None)
    assert df.iloc[0]["excluidos_legajos"] == "2455,2458,9010"
    assert excepcion_horario_activa(df, "Casa Central", date(2026, 5, 4), legajo="9010") is None


@pytest.mark.parametrize("dañado", ["24,552,458,901,090,100,000", "24552458901090100000", 24552458901090100000.0])
def test_lista_danada_se_marca_como_desconocida(wb, dañado):
    from services.permisos_service import legajos_desconocidos
    wb.hojas["config_horarios"] = FakeWorksheet(HEADERS_HORARIOS, [
        ["H1", "Fábrica", "2026-09-01", "2026-12-31", "11:00", "R", "SI", dañado, "RRHH", ""]])
    repo.leer_config_horarios.clear()
    valor = repo.leer_config_horarios(None).iloc[0]["excluidos_legajos"]
    assert "e+" not in valor
    assert legajos_desconocidos(valor, {"2455", "2458", "9010"})


# ── fin_jornada (columna opcional de permisos) ───────────────
_FILA_PERMISO = {
    "id": "P9", "fecha": "2026-10-01", "legajo": "2001", "nombre": "PEREZ, ANA",
    "hora_salida": "10:00", "hora_entrada": "11:00", "sin_retorno": "NO", "motivo": "Banco / Cajero",
    "compensa": "SI", "minutos_reales": 60.0, "horas_redondeadas": 1.0, "registrado_por": "G",
    "planta": "Fábrica", "timestamp": "", "fin_jornada": "13:00",
}


def test_guardar_permiso_guarda_fin_jornada_si_la_hoja_tiene_la_columna(wb):
    wb.hojas["permisos"] = FakeWorksheet(HEADERS_PERMISOS)
    assert repo.guardar_permiso(None, dict(_FILA_PERMISO)) == []
    assert wb.worksheet("permisos").as_dicts()[-1]["fin_jornada"] == "13:00"
    assert repo.columnas_faltantes_permisos(None) == []


def test_guardar_permiso_descarta_fin_jornada_si_la_hoja_no_la_tiene(wb):
    wb.hojas["permisos"] = FakeWorksheet(HEADERS_PERMISOS_VIEJA)
    assert repo.guardar_permiso(None, dict(_FILA_PERMISO)) == ["fin_jornada"]
    fila = wb.worksheet("permisos").as_dicts()[-1]
    assert fila["id"] == "P9" and "fin_jornada" not in fila
    assert repo.columnas_faltantes_permisos(None) == ["fin_jornada"]


# ── marcar_lider ─────────────────────────────────────────────
def test_marcar_lider_escribe_es_lider_por_legajo(wb):
    from tests.fake_sheet import HEADERS_PADRON
    wb.hojas["padron"] = FakeWorksheet(HEADERS_PADRON + ["es_lider"], [
        ["2001", "PEREZ, ANA", "COSTURA", "", "Fábrica", "SI", "HOURLY DIRECT", "NO"],
        ["2002", "GOMEZ, LUIS", "CALIDAD", "", "Fábrica", "SI", "NON EXEMPT", "NO"],
    ])
    assert repo.marcar_lider(None, "2002", "SI")
    filas = wb.worksheet("padron").as_dicts()
    assert [f["es_lider"] for f in filas] == ["NO", "SI"]
    assert filas[1]["planta"] == "Fábrica" and filas[1]["activo"] == "SI"
    assert repo.marcar_lider(None, "2002", "NO")
    assert wb.worksheet("padron").as_dicts()[1]["es_lider"] == "NO"
    assert repo.marcar_lider(None, "9999", "SI") is False


def test_marcar_lider_sin_columna_lanza_error_claro(wb):
    with pytest.raises(ValueError, match="es_lider"):
        repo.marcar_lider(None, "2001", "SI")
    with pytest.raises(ValueError):
        repo.marcar_lider(None, "2001", "TAL VEZ")


def test_columnas_faltantes_permisos_se_cachea(wb):
    ws = FakeWorksheet(HEADERS_PERMISOS_VIEJA)
    llamadas = []
    original = ws.row_values
    ws.row_values = lambda n: (llamadas.append(n), original(n))[1]
    wb.hojas["permisos"] = ws
    assert repo.columnas_faltantes_permisos(None) == ["fin_jornada"]
    assert repo.columnas_faltantes_permisos(None) == ["fin_jornada"]
    assert len(llamadas) == 1
