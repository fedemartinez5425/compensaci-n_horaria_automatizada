"""
Prueba de punta a punta: corre app.py completo con streamlit AppTest,
contra el Sheet falso en memoria (nunca el real), y hace clics como un
usuario. Cubre los arreglos de la rama fix/auditoria.
"""
from datetime import time
from pathlib import Path

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from repositories import sheets_repo as repo
from services.auth_service import hashear_password
from tests.fake_sheet import workbook_base, FakeWorksheet, HEADERS_HORARIOS, HEADERS_HORARIOS_COMPLETA

PW_GUARDIA, PW_RRHH = "guardia-test", "rrhh-test"
APP_PY = Path(__file__).resolve().parent.parent / "app.py"


@pytest.fixture
def wb(monkeypatch):
    wb = workbook_base()
    monkeypatch.setattr(repo, "conectar", lambda: None)
    monkeypatch.setattr(repo, "get_workbook", lambda gc: wb)
    st.cache_data.clear()
    yield wb
    st.cache_data.clear()


def _app(wb, secrets=True):
    at = AppTest.from_file(str(APP_PY), default_timeout=30)
    if secrets:
        at.secrets["PASSWORD_GUARDIA_INICIAL"] = PW_GUARDIA
        at.secrets["PASSWORD_RRHH_INICIAL"] = PW_RRHH
    return at.run()


def _login(at, clave=PW_GUARDIA):
    at.text_input[0].set_value(clave)
    at.button[0].click()
    return at.run()


def _ir(at, planta, pagina):
    at.sidebar.selectbox[0].select(planta)
    at.sidebar.radio[0].set_value(pagina)
    return at.run()


def _login_rrhh(at):
    at.text_input(key="pw_rrhh").set_value(PW_RRHH)
    at.button(key="btn_rrhh").click()
    return at.run()


def test_sin_passwords_configuradas_no_deja_entrar(wb):
    at = _app(wb, secrets=False)
    assert any("No hay contraseñas" in e.value for e in at.error)


def test_login_correcto_e_incorrecto(wb):
    at = _app(wb)
    at = _login(at, "1234")  # la vieja clave por defecto ya no existe
    assert any("incorrecta" in e.value for e in at.error)
    at = _login(at, PW_GUARDIA)
    assert not at.exception
    assert at.session_state["autenticado"]


def test_login_con_password_hasheada_en_config_app(wb):
    wb.worksheet("config_app").append_row(["password_guardia", hashear_password("nueva"), "Fede", ""])
    at = _login(_app(wb), "nueva")
    assert at.session_state["autenticado"]


def test_cerrar_sesion_tambien_cierra_rrhh(wb):
    at = _login(_app(wb))
    at = _ir(at, "Fábrica San Juan", "🟢 Panel RRHH")
    at = _login_rrhh(at)
    assert at.session_state["rrhh_autenticado"]
    at.sidebar.button[0].click()
    at = at.run()
    assert not at.session_state["autenticado"]
    assert not at.session_state["rrhh_autenticado"]


def test_guardia_en_total_empresa_no_permite_cargar(wb):
    at = _login(_app(wb))
    at = _ir(at, "🏢 Total Empresa", "🔵 Panel Guardia")
    assert not at.exception
    assert any("elegí la planta" in i.value for i in at.info)
    assert not any(b.label == "💾 GUARDAR REGISTRO" for b in at.button)


def test_guardia_sin_retorno_con_horario_reducido(wb):
    wb.hojas["config_horarios"] = FakeWorksheet(HEADERS_HORARIOS, [[
        "H1", "Fábrica", "2020-01-01", "2099-12-31", "11:00", "Reducción horaria",
        "SI", "", "RRHH", "",
    ]])
    at = _login(_app(wb))
    at = _ir(at, "Fábrica San Juan", "🔵 Panel Guardia")
    at.selectbox[0].select("GOMEZ, LUIS")
    at.selectbox(key="motivo_pre").select("Banco / Cajero")
    at.time_input[0].set_value(time(10, 0))
    at.checkbox(key="sr_pre").check()
    at = at.run()
    next(t for t in at.text_input if t.label == "👮 Tu nombre *").set_value("Guardia Test")
    next(b for b in at.button if b.label == "💾 GUARDAR REGISTRO").click()
    at = at.run()
    assert not at.exception, at.exception
    nuevo = wb.worksheet("permisos").as_dicts()[-1]
    assert nuevo["nombre"] == "GOMEZ, LUIS"
    assert nuevo["hora_entrada"] == "S/R"
    assert nuevo["minutos_reales"] == 60.0     # 10:00 → 11:00, no hasta las 15:00
    assert nuevo["horas_redondeadas"] == 1.0
    assert nuevo["planta"] == "Fábrica"


def _horarios_bsas(wb):
    # general 7 a 13 + jornada completa (16:00) solo para DIAZ, EVA (3001)
    wb.hojas["config_horarios"] = FakeWorksheet(HEADERS_HORARIOS_COMPLETA, [
        ["H1", "Casa Central", "2020-01-01", "2099-12-31", "13:00", "Reducción 7 a 13",
         "SI", "", "RRHH", "", "", ""],
        ["H2", "Casa Central", "2020-01-01", "2099-12-31", "16:00", "Jornada completa",
         "SI", "", "RRHH", "", "", "3001"],
    ])


def test_guardia_bsas_sin_retorno_sugiere_fin_de_jornada_de_la_persona(wb):
    _horarios_bsas(wb)
    at = _login(_app(wb))
    at = _ir(at, "Casa Central Bs. As.", "🔵 Panel Guardia")
    at.selectbox[0].select("DIAZ, EVA")
    at.selectbox(key="motivo_pre").select("Banco / Cajero")
    at.time_input[0].set_value(time(13, 0))
    at.checkbox(key="sr_pre").check()
    at = at.run()
    entrada = next(t for t in at.time_input if t.label.startswith("🏁"))
    assert "sugerido 16:00" in entrada.label and not entrada.disabled
    assert entrada.value == time(16, 0)
    next(t for t in at.text_input if t.label == "👮 Tu nombre *").set_value("Guardia BA")
    next(b for b in at.button if b.label == "💾 GUARDAR REGISTRO").click()
    at = at.run()
    assert not at.exception, at.exception
    nuevo = wb.worksheet("permisos").as_dicts()[-1]
    assert nuevo["nombre"] == "DIAZ, EVA" and nuevo["planta"] == "Casa Central"
    assert nuevo["sin_retorno"] == "SI" and nuevo["hora_entrada"] == "16:00"
    assert nuevo["minutos_reales"] == 180.0


def test_rrhh_edita_horario_especial_desde_el_panel(wb):
    _horarios_bsas(wb)
    # El Panel RRHH solo muestra el resto de las secciones si la planta tiene permisos.
    wb.worksheet("permisos").append_row(["P2", "2026-10-01", "3001", "DIAZ, EVA", "13:00", "16:00", "SI",
                                         "Banco / Cajero", "SI", 180, 3, "Guardia", "Casa Central", ""])
    at = _login(_app(wb))
    at = _ir(at, "Casa Central Bs. As.", "🟢 Panel RRHH")
    at = _login_rrhh(at)
    sel = at.selectbox(key="sel_editar_horario")
    sel.select(next(o for o in sel.options if "Jornada completa" in o))
    at = at.run()
    [t for t in at.time_input if t.label == "Hora de fin de turno"][-1].set_value(time(15, 30))
    at.text_input(key="quien_editar_horario_H2").set_value("Ailen")
    next(b for b in at.button if b.label == "💾 Guardar cambios").click()
    at = at.run()
    assert not at.exception, at.exception
    h2 = wb.worksheet("config_horarios").as_dicts()[1]
    assert h2["hora_fin"] == "15:30" and h2["solo_legajos"] == "3001"
    assert "editado por Ailen" in h2["creado_por"]


def test_rrhh_inactivar_no_pisa_planta(wb):
    at = _login(_app(wb))
    at = _ir(at, "Fábrica San Juan", "🟢 Panel RRHH")
    at = _login_rrhh(at)
    at.selectbox(key="emp_gestion").select("PEREZ, ANA")
    at = at.run()
    at.button(key="btn_activo").click()
    at = at.run()
    assert not at.exception, at.exception
    ana = wb.worksheet("padron").as_dicts()[0]
    assert ana["activo"] == "NO" and ana["planta"] == "Fábrica"


def test_rrhh_baja_requiere_confirmacion(wb):
    at = _login(_app(wb))
    at = _ir(at, "Fábrica San Juan", "🟢 Panel RRHH")
    at = _login_rrhh(at)
    at.selectbox(key="emp_gestion").select("GOMEZ, LUIS")
    at = at.run()
    assert at.button(key="btn_baja").disabled
    at.checkbox(key="conf_baja_2002").check()
    at = at.run()
    at.button(key="btn_baja").click()
    at = at.run()
    assert "2002" not in [f["legajo"] for f in wb.worksheet("padron").as_dicts()]


def test_compensacion_desde_total_guarda_planta_de_la_persona(wb):
    at = _login(_app(wb))
    at = _ir(at, "🏢 Total Empresa", "🟢 Panel RRHH")
    at = _login_rrhh(at)
    form_sel = [s for s in at.selectbox if s.label == "Empleado/a" and s.key is None][0]
    form_sel.select("DIAZ, EVA")
    tus_nombres = [t for t in at.text_input if t.label == "Tu nombre *"]
    tus_nombres[0].set_value("RRHH Test")
    next(b for b in at.button if b.label == "✅ REGISTRAR COMPENSACIÓN").click()
    at = at.run()
    assert not at.exception, at.exception
    comp = wb.worksheet("compensaciones").as_dicts()
    assert comp and comp[-1]["planta"] == "Casa Central"


def test_cambiar_password_queda_hasheada(wb):
    at = _login(_app(wb))
    at = _ir(at, "Fábrica San Juan", "🟢 Panel RRHH")
    at = _login_rrhh(at)
    pw = [t for t in at.text_input if t.label in ("Nueva contraseña", "Repetí la nueva contraseña")]
    for t in pw:
        t.set_value("otra-clave")
    [t for t in at.text_input if t.label == "Tu nombre *"][-1].set_value("Fede")
    next(b for b in at.button if b.label == "💾 Actualizar contraseña").click()
    at = at.run()
    assert not at.exception, at.exception
    fila = wb.worksheet("config_app").as_dicts()[0]
    assert fila["clave"] == "password_guardia"
    assert fila["valor"].startswith("pbkdf2_sha256$") and "otra-clave" not in fila["valor"]


def test_rrhh_avisa_si_san_juan_no_tiene_lideres(wb):
    at = _login(_app(wb))
    at = _ir(at, "Fábrica San Juan", "🟢 Panel RRHH")
    at = _login_rrhh(at)
    assert any("es_lider" in w.value for w in at.warning)


def test_lider_marcado_en_padron_tiene_tope_16_y_figura_en_documentacion(wb):
    from tests.fake_sheet import HEADERS_PADRON
    wb.hojas["padron"] = FakeWorksheet(HEADERS_PADRON + ["es_lider"], [
        ["2001", "PEREZ, ANA", "COSTURA SAN JUAN", "", "Fábrica", "SI", "HOURLY DIRECT", "SI"],
        ["2002", "GOMEZ, LUIS", "CALIDAD", "", "Fábrica", "SI", "NON EXEMPT", "NO"],
    ])
    at = _login(_app(wb))
    at = _ir(at, "Fábrica San Juan", "🔵 Panel Guardia")
    at.selectbox[0].select("PEREZ, ANA")
    at = at.run()
    assert any("/ 16h" in c.value and "líder" in c.value for c in at.caption)
    at = _ir(at, "Fábrica San Juan", "📖 Cómo se calcula")
    at = _login_rrhh(at)
    assert any("PEREZ, ANA" in m.value for m in at.markdown)
    assert not any("es_lider" in w.value for w in at.warning)


@pytest.mark.parametrize("pagina", ["🔵 Panel Guardia", "🟢 Panel RRHH", "📊 Análisis", "📖 Cómo se calcula"])
@pytest.mark.parametrize("planta", ["Fábrica San Juan", "Casa Central Bs. As.", "🏢 Total Empresa"])
def test_todas_las_pantallas_cargan_sin_error(wb, planta, pagina):
    at = _login(_app(wb))
    at = _ir(at, planta, pagina)
    if pagina != "🔵 Panel Guardia":
        at = _login_rrhh(at)
    assert not at.exception, at.exception


def test_rrhh_detalle_por_rango_y_excel_con_filtros(wb):
    import io
    import openpyxl
    from datetime import date
    from ui.rrhh import _excel_detalle_permisos

    at = _login(_app(wb))
    at = _ir(at, "Fábrica San Juan", "🟢 Panel RRHH")
    at = _login_rrhh(at)
    rango = next(d for d in at.date_input if d.label == "Período (desde – hasta)")
    rango.set_value((date(2026, 9, 1), date(2026, 9, 30)))
    at = at.run()
    assert not at.exception, at.exception
    assert any("permisos del 01/09/2026 al 30/09/2026" in m.value for m in at.markdown)
    det = next(df.value for df in at.dataframe if "Clasificación" in df.value.columns)
    assert det["Nombre"].tolist() == ["PEREZ, ANA"]
    assert det["Clasificación"].tolist() == ["HOURLY DIRECT"]

    # Un rango sin permisos avisa en vez de romper.
    rango = next(d for d in at.date_input if d.label == "Período (desde – hasta)")
    rango.set_value((date(2026, 10, 1), date(2026, 10, 23)))
    at = at.run()
    assert any("No hay permisos en este período" in i.value for i in at.info)

    # El Excel: título, tabla con filtros y formato condicional en Compensa.
    ws = openpyxl.load_workbook(io.BytesIO(_excel_detalle_permisos(det, "Título"))).active
    assert ws["A1"].value == "Título"
    tabla = ws.tables["TablaPermisos"]
    assert tabla.ref == "A3:L4"
    assert [c.value for c in ws[3]][:3] == ["Fecha", "Legajo", "Nombre"]
    assert ws["A4"].number_format == "DD/MM/YYYY" and ws["A4"].value.date() == date(2026, 9, 17)
    assert ws["K4"].value == 295
    assert ws.freeze_panes == "A4"
    assert ws.conditional_formatting


# ── Bs. As.: hora de regreso fuera del form, previsualización real ──
def _bsas_cargar(wb, salida, vuelta, motivo="Escuela hijo/a", sr=False, compensa=None, horarios=False):
    if horarios:
        wb.hojas["config_horarios"] = FakeWorksheet(HEADERS_HORARIOS_COMPLETA, [[
            "H1", "Casa Central", "2020-01-01", "2099-12-31", "13:00", "Reducción 7 a 13",
            "SI", "", "RRHH", "", "", "",
        ]])
    at = _login(_app(wb))
    at = _ir(at, "Casa Central Bs. As.", "🔵 Panel Guardia")
    at.selectbox[0].select("DIAZ, EVA")
    at.selectbox(key="motivo_pre").select(motivo)
    at.time_input[0].set_value(salida)
    if sr:
        at.checkbox(key="sr_pre").check()
    at = at.run()
    if vuelta is not None:
        next(t for t in at.time_input if t.label.startswith("🏁")).set_value(vuelta)
    if compensa:
        at.radio(key="compensa_pre").set_value(compensa)
    return at.run()


def _guardar(at):
    next(t for t in at.text_input if t.label == "👮 Tu nombre *").set_value("Guardia BA")
    next(b for b in at.button if b.label == "💾 GUARDAR REGISTRO").click()
    return at.run()


def _textos(at):
    return [x.value for x in (*at.error, *at.warning, *at.info, *at.success)]


def test_bsas_salida_antes_que_vuelta_guarda_230_min_4h(wb):
    at = _bsas_cargar(wb, time(12, 10), time(16, 0), compensa="SI")
    assert at.time_input[0].label == "🚪 Hora en que salió *" and at.time_input[1].label == "🏁 Hora en que volvió"
    assert any("3h 50min" in t for t in _textos(at))      # previsualización con la hora real
    n_antes = len(wb.worksheet("permisos").as_dicts())
    at = _guardar(at)
    assert not at.exception, at.exception
    filas = wb.worksheet("permisos").as_dicts()
    assert len(filas) == n_antes + 1
    nuevo = filas[-1]
    assert nuevo["minutos_reales"] == 230.0 and nuevo["horas_redondeadas"] == 4.0
    assert nuevo["compensa"] == "SI" and nuevo["hora_entrada"] == "16:00"


def test_bsas_horas_invertidas_avisa_y_no_guarda(wb):
    at = _bsas_cargar(wb, time(16, 0), time(12, 10), compensa="SI")
    assert any("¿Las cargaste al revés?" in w.value for w in at.warning)
    n_antes = len(wb.worksheet("permisos").as_dicts())
    at = _guardar(at)
    assert any("¿Las cargaste al revés?" in e.value for e in at.error)
    todo = " ".join(_textos(at))
    assert "20h" not in todo and "supera el máximo" not in todo
    assert not any("supera el máximo" in x.value for x in (*at.error, *at.warning))
    assert len(wb.worksheet("permisos").as_dicts()) == n_antes


def test_bsas_mas_de_4h_con_compensa_si_se_anticipa_y_se_bloquea(wb):
    at = _bsas_cargar(wb, time(12, 0), time(16, 40), compensa="SI")
    assert any("supera el máximo de 4h" in w.value for w in at.warning)
    n_antes = len(wb.worksheet("permisos").as_dicts())
    at = _guardar(at)
    assert any("supera el máximo de 4h" in e.value for e in at.error)
    assert len(wb.worksheet("permisos").as_dicts()) == n_antes


def test_bsas_sin_retorno_sugiere_13_y_vale_la_hora_que_cambia_el_guardia(wb):
    at = _bsas_cargar(wb, time(15, 0), None, sr=True, compensa="SI", horarios=True)
    entrada = next(t for t in at.time_input if t.label.startswith("🏁"))
    assert "sugerido 13:00" in entrada.label and entrada.value == time(13, 0) and not entrada.disabled
    entrada.set_value(time(16, 0))
    at = at.run()
    assert any("Tiempo real: **1h** → Horas a compensar: **1h**" in i.value for i in at.info)
    at = _guardar(at)
    assert not at.exception, at.exception
    nuevo = wb.worksheet("permisos").as_dicts()[-1]
    assert nuevo["sin_retorno"] == "SI" and nuevo["hora_entrada"] == "16:00"
    assert nuevo["minutos_reales"] == 60.0 and nuevo["horas_redondeadas"] == 1.0


def test_bsas_excluido_de_horario_ve_17_y_el_otro_13(wb):
    wb.worksheet("padron").rows.append(
        ["3002", "RIOS, TOMAS", "E-COMMERCE", "", "Casa Central", "SI", "NON EXEMPT"])
    wb.hojas["config_horarios"] = FakeWorksheet(HEADERS_HORARIOS_COMPLETA, [[
        "H1", "Casa Central", "2020-01-01", "2099-12-31", "13:00", "Reducción 7 a 13",
        "SI", "3001,3999", "RRHH", "", "", "",
    ]])
    sugeridos = {}
    for nombre in ("DIAZ, EVA", "RIOS, TOMAS"):
        at = _login(_app(wb))
        at = _ir(at, "Casa Central Bs. As.", "🔵 Panel Guardia")
        at.selectbox[0].select(nombre)
        at.checkbox(key="sr_pre").check()
        at = at.run()
        assert not at.exception, at.exception
        sugeridos[nombre] = next(t for t in at.time_input if t.label.startswith("🏁")).value
    assert sugeridos == {"DIAZ, EVA": time(17, 0), "RIOS, TOMAS": time(13, 0)}


def test_bsas_tras_guardar_las_horas_vuelven_al_default_y_se_ve_el_mensaje(wb):
    at = _bsas_cargar(wb, time(12, 10), time(16, 0), compensa="SI")
    at = _guardar(at)
    assert not at.exception, at.exception
    assert any("Guardado — DIAZ, EVA" in x.value for x in at.success)
    assert any("Tiempo fuera: 3h 50min" in x.value for x in at.info)
    assert at.time_input[0].value == time(8, 0)
    assert at.time_input[1].value == time(9, 0)
