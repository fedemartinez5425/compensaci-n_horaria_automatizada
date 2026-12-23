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


# ── Helpers del panel del guardia ─────────────────────────────
def _guardia_en(wb, planta, guardia="Guardia Test"):
    """Entra al panel del guardia en la planta y confirma el nombre del guardia."""
    at = _login(_app(wb))
    at = _ir(at, planta, "🔵 Panel Guardia")
    at.text_input(key="guardia_nombre_input").set_value(guardia)
    at.button(key="btn_confirmar_guardia").click()
    return at.run()


def _w(coleccion, prefijo):
    """Widget cuyo key empieza con el prefijo (los keys llevan planta y contador de carga)."""
    return next(w for w in coleccion if w.key and w.key.startswith(prefijo))


def _hora(at, prefijo):
    return next(t for t in at.time_input if t.label.startswith(prefijo))


def _radio_jornada(at):
    return next(r for r in at.radio if r.label.startswith("🕐"))


def _elegir(at, persona, motivo=None):
    _w(at.selectbox, "persona_").select(persona)
    at = at.run()
    if motivo:
        _w(at.selectbox, "motivo_").select(motivo)
        at = at.run()
    return at


def _boton_guardar(at):
    return at.button(key="guardar_permiso")


def _textos(at):
    return [x.value for x in (*at.error, *at.warning, *at.info, *at.success, *at.markdown)]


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


def _horarios_bsas(wb):
    # general 7 a 13 + jornada completa (16:00) solo para DIAZ, EVA (3001)
    wb.hojas["config_horarios"] = FakeWorksheet(HEADERS_HORARIOS_COMPLETA, [
        ["H1", "Casa Central", "2020-01-01", "2099-12-31", "13:00", "Reducción 7 a 13",
         "SI", "", "RRHH", "", "", ""],
        ["H2", "Casa Central", "2020-01-01", "2099-12-31", "16:00", "Jornada completa",
         "SI", "", "RRHH", "", "", "3001"],
    ])


def test_guardia_en_total_empresa_no_permite_cargar(wb):
    at = _login(_app(wb))
    at = _ir(at, "🏢 Total Empresa", "🔵 Panel Guardia")
    assert not at.exception
    assert any("elegí la planta" in i.value for i in at.info)
    assert not any("GUARDAR PERMISO" in b.label for b in at.button)
    assert not at.text_input   # tampoco pide el nombre del guardia


def test_guardia_sin_retorno_con_horario_reducido(wb):
    wb.hojas["config_horarios"] = FakeWorksheet(HEADERS_HORARIOS, [[
        "H1", "Fábrica", "2020-01-01", "2099-12-31", "11:00", "Reducción horaria",
        "SI", "", "RRHH", "",
    ]])
    at = _guardia_en(wb, "Fábrica San Juan")
    at = _elegir(at, "2002 — GOMEZ, LUIS", "Banco / Cajero")
    _hora(at, "🚪").set_value(time(10, 0))
    at.checkbox(key="sr_0").check()
    at = at.run()
    assert _hora(at, "🏁").disabled and _hora(at, "🏁").value == time(11, 0)
    _boton_guardar(at).click()
    at = at.run()
    assert not at.exception, at.exception
    nuevo = wb.worksheet("permisos").as_dicts()[-1]
    assert nuevo["nombre"] == "GOMEZ, LUIS"
    assert nuevo["hora_entrada"] == "S/R"
    assert nuevo["minutos_reales"] == 60.0     # 10:00 → 11:00, no hasta las 15:00
    assert nuevo["horas_redondeadas"] == 1.0
    assert nuevo["planta"] == "Fábrica"
    assert nuevo["registrado_por"] == "Guardia Test"


def test_guardia_bsas_sin_retorno_sugiere_fin_de_jornada_de_la_persona(wb):
    _horarios_bsas(wb)
    at = _guardia_en(wb, "Casa Central Bs. As.")
    at = _elegir(at, "3001 — DIAZ, EVA", "Banco / Cajero")
    _hora(at, "🚪").set_value(time(13, 0))
    at.checkbox(key="sr_0").check()
    at = at.run()
    entrada = _hora(at, "🏁")
    assert "sugerido 16:00" in entrada.label and not entrada.disabled
    assert entrada.value == time(16, 0)
    _boton_guardar(at).click()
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
    at.text_input(key="guardia_nombre_input").set_value("G")
    at.button(key="btn_confirmar_guardia").click()
    at = at.run()
    at = _elegir(at, "2001 — PEREZ, ANA", "Banco / Cajero")
    assert any("máximo 16 h por año" in m.value for m in at.markdown)
    assert any(m.value.startswith("Legajo **2001**") and "líder" in m.value for m in at.markdown)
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


# ── Bs. As.: reactivo, sin form, resumen en vivo ──
def _bsas_cargar(wb, salida, vuelta, motivo="Escuela hijo/a", sr=False, compensa=None, horarios=False,
                 jornada=None, otro=None, persona="3001 — DIAZ, EVA"):
    if horarios:
        wb.hojas["config_horarios"] = FakeWorksheet(HEADERS_HORARIOS_COMPLETA, [[
            "H1", "Casa Central", "2020-01-01", "2099-12-31", "13:00", "Reducción 7 a 13",
            "SI", "", "RRHH", "", "", "",
        ]])
    at = _guardia_en(wb, "Casa Central Bs. As.")
    at = _elegir(at, persona, motivo)
    if jornada:
        _radio_jornada(at).set_value(jornada)
        at = at.run()
    if otro:
        next(t for t in at.time_input if t.label == "Termina a las").set_value(otro)
    if salida is not None:
        _hora(at, "🚪").set_value(salida)
    if sr:
        at.checkbox(key="sr_0").check()
    at = at.run()
    if vuelta is not None:
        _hora(at, "🏁").set_value(vuelta)
    if compensa:
        _w(at.radio, "compensa_").set_value(compensa)
    return at.run()


def _guardar(at):
    _boton_guardar(at).click()
    return at.run()


def test_bsas_salida_antes_que_vuelta_guarda_230_min_4h(wb):
    at = _bsas_cargar(wb, time(12, 10), time(16, 0), compensa="SI")
    assert _hora(at, "🚪").label == "🚪 Hora en que salió" and _hora(at, "🏁").label == "🏁 Hora en que volvió"
    # resumen en vivo con la hora real, antes de guardar
    resumen = next(m.value for m in at.markdown if m.value.startswith("**Vas a guardar:**"))
    assert "DIAZ, EVA (3001)" in resumen and "salió 12:10 → volvió 16:00" in resumen
    assert "3h 50min fuera" in resumen and "**4 h a recuperar**" in resumen
    assert not _boton_guardar(at).disabled
    n_antes = len(wb.worksheet("permisos").as_dicts())
    at = _guardar(at)
    assert not at.exception, at.exception
    filas = wb.worksheet("permisos").as_dicts()
    assert len(filas) == n_antes + 1
    nuevo = filas[-1]
    assert nuevo["minutos_reales"] == 230.0 and nuevo["horas_redondeadas"] == 4.0
    assert nuevo["compensa"] == "SI" and nuevo["hora_entrada"] == "16:00"
    assert nuevo["motivo"] == "Escuela hijo/a" and nuevo["registrado_por"] == "Guardia Test"


def test_bsas_horas_invertidas_deshabilita_el_boton(wb):
    at = _bsas_cargar(wb, time(16, 0), time(12, 10), compensa="SI")
    assert _boton_guardar(at).disabled
    assert any("¿Las cargaste al revés?" in w.value for w in at.warning)
    assert not any("supera el máximo" in x.value for x in (*at.error, *at.warning))
    assert not any("20h" in t for t in _textos(at))
    assert not any(m.value.startswith("**Vas a guardar:**") for m in at.markdown)
    n_antes = len(wb.worksheet("permisos").as_dicts())
    assert len(wb.worksheet("permisos").as_dicts()) == n_antes


def test_bsas_mas_de_4h_con_compensa_si_se_anticipa_y_se_bloquea(wb):
    at = _bsas_cargar(wb, time(11, 0), time(15, 40), compensa="SI", jornada="Otro horario", otro=time(16, 0))
    assert any("supera el máximo de 4h por permiso" in w.value for w in at.warning)
    assert _boton_guardar(at).disabled
    # Con "No" ya no hay máximo por permiso: se puede guardar sin recuperar.
    _w(at.radio, "compensa_").set_value("NO")
    at = at.run()
    assert not _boton_guardar(at).disabled
    assert any("no recupera" in m.value for m in at.markdown if m.value.startswith("**Vas a guardar"))


def test_bsas_sin_retorno_sugiere_13_y_vale_la_hora_que_cambia_el_guardia(wb):
    at = _bsas_cargar(wb, time(11, 0), None, sr=True, compensa="SI", horarios=True)
    entrada = _hora(at, "🏁")
    assert "sugerido 13:00" in entrada.label and entrada.value == time(13, 0) and not entrada.disabled
    entrada.set_value(time(12, 30))
    at = at.run()
    assert any("1h 30min fuera" in m.value and "no volvió, se cuenta hasta 12:30" in m.value
               for m in at.markdown)
    at = _guardar(at)
    assert not at.exception, at.exception
    nuevo = wb.worksheet("permisos").as_dicts()[-1]
    assert nuevo["sin_retorno"] == "SI" and nuevo["hora_entrada"] == "12:30"
    assert nuevo["minutos_reales"] == 90.0 and nuevo["horas_redondeadas"] == 2.0
    assert nuevo["fin_jornada"] == "13:00"


def test_bsas_excluido_de_horario_ve_16_y_el_otro_13(wb):
    wb.worksheet("padron").rows.append(
        ["3002", "RIOS, TOMAS", "E-COMMERCE", "", "Casa Central", "SI", "NON EXEMPT"])
    wb.hojas["config_horarios"] = FakeWorksheet(HEADERS_HORARIOS_COMPLETA, [[
        "H1", "Casa Central", "2020-01-01", "2099-12-31", "13:00", "Reducción 7 a 13",
        "SI", "3001,3999", "RRHH", "", "", "",
    ]])
    sugeridos = {}
    for persona in ("3001 — DIAZ, EVA", "3002 — RIOS, TOMAS"):
        at = _guardia_en(wb, "Casa Central Bs. As.")
        at = _elegir(at, persona)
        at.checkbox(key="sr_0").check()
        at = at.run()
        assert not at.exception, at.exception
        sugeridos[persona] = _hora(at, "🏁").value
    assert sugeridos == {"3001 — DIAZ, EVA": time(16, 0), "3002 — RIOS, TOMAS": time(13, 0)}


def test_bsas_tras_guardar_se_resetean_los_campos_menos_el_guardia(wb):
    at = _bsas_cargar(wb, time(12, 10), time(16, 0), compensa="SI")
    at = _guardar(at)
    assert not at.exception, at.exception
    assert any("Guardado — DIAZ, EVA" in x.value for x in at.success)
    assert any("Tiempo fuera: 3h 50min" in x.value for x in at.info)
    assert _w(at.selectbox, "persona_").value is None   # persona vacía, campos de un permiso nuevo
    _w(at.selectbox, "persona_").select("3001 — DIAZ, EVA")
    at = at.run()
    assert _w(at.selectbox, "motivo_").value is None and _w(at.selectbox, "persona_").value
    assert _hora(at, "🚪").value is None and _hora(at, "🏁").value is None
    assert not at.checkbox(key="sr_1").value
    assert at.session_state["guardia_nombre"] == "Guardia Test"
    assert any("Guardia: **Guardia Test**" in m.value for m in at.markdown)


def test_errores_no_borran_lo_cargado(wb):
    at = _bsas_cargar(wb, time(16, 0), time(12, 10), compensa="SI")
    assert _boton_guardar(at).disabled
    assert _w(at.selectbox, "persona_").value == "3001 — DIAZ, EVA"
    assert _hora(at, "🚪").value == time(16, 0)


# ── Jornada por permiso (selector "¿Qué horario hace hoy?") ──
def test_bsas_jornada_reducida_bloquea_y_horario_normal_guarda(wb):
    at = _bsas_cargar(wb, time(12, 10), time(16, 0), compensa="SI", horarios=True)
    r = _radio_jornada(at)
    assert r.value == "Horario reducido (hasta 13:00)"
    assert list(r.options) == ["Horario reducido (hasta 13:00)", "Horario normal (hasta 16:00)", "Otro horario"]
    n_antes = len(wb.worksheet("permisos").as_dicts())
    assert any("Volvió a las 16:00, después del fin de su jornada (13:00)" in w.value for w in at.warning)
    assert _boton_guardar(at).disabled
    assert len(wb.worksheet("permisos").as_dicts()) == n_antes
    _radio_jornada(at).set_value("Horario normal (hasta 16:00)")
    at = at.run()
    _hora(at, "🏁").set_value(time(16, 0))
    at = at.run()
    assert not _boton_guardar(at).disabled
    at = _guardar(at)
    assert not at.exception, at.exception
    nuevo = wb.worksheet("permisos").as_dicts()[-1]
    assert nuevo["minutos_reales"] == 230.0 and nuevo["horas_redondeadas"] == 4.0
    assert nuevo["fin_jornada"] == "16:00"


def test_bsas_persona_excluida_del_horario_reducido_arranca_en_horario_normal(wb):
    wb.hojas["config_horarios"] = FakeWorksheet(HEADERS_HORARIOS_COMPLETA, [[
        "H1", "Casa Central", "2020-01-01", "2099-12-31", "13:00", "Reducción 7 a 13",
        "SI", "3001", "RRHH", "", "", "",
    ]])
    at = _guardia_en(wb, "Casa Central Bs. As.")
    at = _elegir(at, "3001 — DIAZ, EVA")
    assert _radio_jornada(at).value == "Horario normal (hasta 16:00)"


def test_bsas_otro_horario_17_fuera_de_convenio(wb):
    at = _bsas_cargar(wb, time(16, 0), time(17, 0), compensa="SI",
                      jornada="Otro horario", otro=time(17, 0))
    at = _guardar(at)
    assert not at.exception, at.exception
    nuevo = wb.worksheet("permisos").as_dicts()[-1]
    assert nuevo["hora_entrada"] == "17:00" and nuevo["fin_jornada"] == "17:00"
    assert nuevo["minutos_reales"] == 60.0


def test_sj_sin_retorno_jornada_reducida_o_normal(wb):
    wb.hojas["config_horarios"] = FakeWorksheet(HEADERS_HORARIOS, [[
        "H1", "Fábrica", "2020-01-01", "2099-12-31", "11:00", "Reducción horaria",
        "SI", "", "RRHH", "",
    ]])
    at = _guardia_en(wb, "Fábrica San Juan")
    at = _elegir(at, "2002 — GOMEZ, LUIS", "Banco / Cajero")
    assert _radio_jornada(at).value == "Horario reducido (hasta 11:00)"
    _hora(at, "🚪").set_value(time(10, 0))
    at.checkbox(key="sr_0").check()
    at = at.run()
    assert _hora(at, "🏁").disabled and _hora(at, "🏁").value == time(11, 0)
    _radio_jornada(at).set_value("Horario normal (hasta 15:00)")
    at = at.run()
    assert _hora(at, "🏁").disabled and _hora(at, "🏁").value == time(15, 0)
    _w(at.radio, "compensa_").set_value("SI")
    at = at.run()
    at = _guardar(at)
    nuevo = wb.worksheet("permisos").as_dicts()[-1]
    assert nuevo["hora_entrada"] == "S/R" and nuevo["minutos_reales"] == 300.0
    assert nuevo["horas_redondeadas"] == 5.0 and nuevo["fin_jornada"] == "15:00"


def test_rrhh_avisa_si_permisos_no_tiene_fin_jornada(wb):
    from tests.fake_sheet import HEADERS_PERMISOS_VIEJA
    wb.hojas["permisos"] = FakeWorksheet(HEADERS_PERMISOS_VIEJA, wb.worksheet("permisos").rows[1:])
    at = _login(_app(wb))
    at = _ir(at, "Fábrica San Juan", "🟢 Panel RRHH")
    at = _login_rrhh(at)
    assert any("no tiene la columna 'fin_jornada'" in w.value for w in at.warning)


# ── Panel del guardia: UX ─────────────────────────────────────
def test_nombre_del_guardia_se_pide_una_vez_y_se_puede_cambiar(wb):
    at = _login(_app(wb))
    at = _ir(at, "Fábrica San Juan", "🔵 Panel Guardia")
    # sin confirmar no hay formulario
    assert not any(s.key and s.key.startswith("persona_") for s in at.selectbox)
    at.button(key="btn_confirmar_guardia").click()      # vacío: no avanza
    at = at.run()
    assert any("Escribí tu nombre" in e.value for e in at.error)
    at.text_input(key="guardia_nombre_input").set_value("García Juan")
    at.button(key="btn_confirmar_guardia").click()
    at = at.run()
    assert at.session_state["guardia_nombre"] == "García Juan"
    assert any("Guardia: **García Juan**" in m.value for m in at.markdown)
    assert any(s.key and s.key.startswith("persona_") for s in at.selectbox)
    # navegar a otra planta no lo vuelve a pedir
    at = _ir(at, "Casa Central Bs. As.", "🔵 Panel Guardia")
    assert not any(t.key == "guardia_nombre_input" for t in at.text_input)
    at.button(key="btn_cambiar_guardia").click()
    at = at.run()
    assert "guardia_nombre" not in at.session_state
    assert any(t.key == "guardia_nombre_input" for t in at.text_input)


def test_cerrar_sesion_borra_el_nombre_del_guardia(wb):
    at = _guardia_en(wb, "Fábrica San Juan")
    assert at.session_state["guardia_nombre"] == "Guardia Test"
    at.sidebar.button[0].click()
    at = at.run()
    assert "guardia_nombre" not in at.session_state


def test_motivo_otro_arranca_en_no_y_sugiere_un_motivo_de_la_lista(wb):
    at = _guardia_en(wb, "Fábrica San Juan")
    at = _elegir(at, "2002 — GOMEZ, LUIS", "Otro")
    r = _w(at.radio, "compensa_")
    assert r.value == "NO" and list(r.options) == ["Sí, las recupera", "No"]
    _w(at.text_input, "motivo_otro_").set_value("medico")
    at = at.run()
    assert any("¿Quisiste decir **Médico propio**?" in w.value for w in at.warning)
    _hora(at, "🚪").set_value(time(9, 0))
    _hora(at, "🏁").set_value(time(10, 0))
    _w(at.text_input, "motivo_otro_").set_value("Trámite raro")
    at = at.run()
    assert not any("Quisiste decir" in w.value for w in at.warning)
    assert not _boton_guardar(at).disabled
    at = _guardar(at)
    nuevo = wb.worksheet("permisos").as_dicts()[-1]
    assert nuevo["motivo"] == "Trámite raro" and nuevo["compensa"] == "NO"


def test_motivo_con_politica_se_muestra_si_recupera_y_se_guarda_canonico(wb):
    at = _guardia_en(wb, "Fábrica San Juan")
    at = _elegir(at, "2002 — GOMEZ, LUIS")
    ops = _w(at.selectbox, "motivo_").options
    assert "Banco / Cajero — recupera horas" in ops and "Familiar enfermo — no recupera" in ops
    assert ops[-1] == "Otro"
    at = _elegir(at, "2002 — GOMEZ, LUIS", "Familiar enfermo")
    assert _w(at.selectbox, "motivo_").value == "Familiar enfermo"
    assert not any(r.key and r.key.startswith("compensa_") for r in at.radio)   # no recupera: sin radio
    assert any("No puede recuperar horas" in m.value for m in at.markdown)


def test_motivos_se_muestran_segun_la_planta(wb):
    solo_bsas = ("Jardín", "Trámite Automotor", "Paro General")
    solo_sj = ("Médico turno mañana", "Promesa Bandera", "Adaptación Jardín")
    at = _guardia_en(wb, "Fábrica San Juan")
    at = _elegir(at, "2002 — GOMEZ, LUIS")
    ops = _w(at.selectbox, "motivo_").options
    assert not any(o.startswith(solo_bsas) for o in ops) and any(o.startswith(solo_sj) for o in ops)
    at = _guardia_en(wb, "Casa Central Bs. As.")
    at = _elegir(at, "3001 — DIAZ, EVA")
    ops = _w(at.selectbox, "motivo_").options
    assert any(o.startswith("Paro General") for o in ops) and any(o.startswith("Jardín") for o in ops)
    assert not any(o.startswith(solo_sj) for o in ops)


def test_ultimos_cargados_muestra_un_permiso_de_ayer_primero_por_carga(wb):
    from datetime import date, datetime, timedelta
    ayer = (date.today() - timedelta(days=1)).strftime("%Y-%m-%d")
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    wb.worksheet("permisos").append_row(["P7", ayer, "2002", "GOMEZ, LUIS", "09:00", "10:00", "NO",
                                         "Banco / Cajero", "SI", 60, 1, "G", "Fábrica", ts])
    at = _guardia_en(wb, "Fábrica San Juan")
    assert at.subheader[-1].value == "Últimos cargados"
    df = at.dataframe[-1].value
    assert list(df.columns) == ["Cargado", "Fecha del permiso", "Nombre", "Salió", "Volvió",
                                "No volvió", "Motivo", "Recupera", "Hs."]
    assert df["Nombre"].tolist()[0] == "GOMEZ, LUIS"           # el más nuevo por timestamp
    assert df["Fecha del permiso"].tolist()[0] == (date.today() - timedelta(days=1)).strftime("%d/%m/%Y")
    assert df["Recupera"].tolist()[0] == "Sí"


def test_permiso_duplicado_avisa_pero_no_bloquea(wb):
    from datetime import date
    hoy = date.today().strftime("%Y-%m-%d")
    wb.worksheet("permisos").append_row(["P8", hoy, "2002", "GOMEZ, LUIS", "10:00", "11:00", "NO",
                                         "Banco / Cajero", "SI", 60, 1, "G", "Fábrica", ""])
    at = _guardia_en(wb, "Fábrica San Juan")
    at = _elegir(at, "2002 — GOMEZ, LUIS", "Banco / Cajero")
    _hora(at, "🚪").set_value(time(9, 0))
    _hora(at, "🏁").set_value(time(9, 40))
    at = at.run()
    assert any("Ya hay un permiso de esta persona el" in w.value and "(10:00 → 11:00)" in w.value
               for w in at.warning)
    assert not _boton_guardar(at).disabled


def test_menu_lateral_muestra_candado_en_secciones_de_rrhh(wb):
    at = _login(_app(wb))
    ops = at.sidebar.radio[0].options
    assert ops[0] == "🔵 Panel Guardia"
    assert all(o.endswith("🔒") for o in ops[1:]) and len(ops) == 4
    at = _ir(at, "Fábrica San Juan", "🟢 Panel RRHH")     # el valor real no cambia
    assert at.sidebar.radio[0].value == "🟢 Panel RRHH"


def test_tope_alcanzado_se_ve_en_la_tarjeta_y_fuerza_no(wb):
    # 2001 ya tiene 5h; sumamos 3h más → 8h = tope normal de San Juan.
    from datetime import date
    wb.worksheet("permisos").append_row(["P9", f"{date.today().year}-01-05", "2001", "PEREZ, ANA", "10:00",
                                         "13:00", "NO", "Banco / Cajero", "SI", 180, 3, "G", "Fábrica", ""])
    wb.worksheet("permisos").rows[1][1] = f"{date.today().year}-01-04"   # el P1 de 5h pasa al año actual
    at = _guardia_en(wb, "Fábrica San Juan")
    at = _elegir(at, "2001 — PEREZ, ANA", "Banco / Cajero")
    assert any("ya llegó al máximo de 8 h" in w.value for w in at.warning)
    assert not any(r.key and r.key.startswith("compensa_") for r in at.radio)
    _hora(at, "🚪").set_value(time(9, 0))
    _hora(at, "🏁").set_value(time(10, 0))
    at = at.run()
    at = _guardar(at)
    assert wb.worksheet("permisos").as_dicts()[-1]["compensa"] == "NO"


# ── Panel RRHH: alta de empleados y líderes ───────────────────
def test_rrhh_alta_de_empleado_nuevo_y_legajo_duplicado(wb):
    at = _login(_app(wb))
    at = _ir(at, "Fábrica San Juan", "🟢 Panel RRHH")
    at = _login_rrhh(at)
    leg = next(t for t in at.text_input if t.label == "Legajo *")
    nom = next(t for t in at.text_input if t.label == "Apellido y Nombre *")
    leg.set_value("2001"); nom.set_value("Nuevo, Pedro")
    next(b for b in at.button if b.label == "Agregar al padrón").click()
    at = at.run()
    assert any("Ya existe una persona con legajo 2001" in e.value for e in at.error)
    leg = next(t for t in at.text_input if t.label == "Legajo *")
    leg.set_value("3050")
    next(b for b in at.button if b.label == "Agregar al padrón").click()
    at = at.run()
    assert not at.exception, at.exception
    nuevo = wb.worksheet("padron").as_dicts()[-1]
    assert nuevo["legajo"] == "3050" and nuevo["nombre"] == "NUEVO, PEDRO" and nuevo["activo"] == "SI"
    # el panel del guardia ya no tiene el alta
    at = _ir(at, "Fábrica San Juan", "🔵 Panel Guardia")
    assert not any(t.label == "Legajo *" for t in at.text_input)


def test_rrhh_marcar_lider_con_confirmacion(wb):
    from tests.fake_sheet import HEADERS_PADRON
    wb.hojas["padron"] = FakeWorksheet(HEADERS_PADRON + ["es_lider"], [
        ["2001", "PEREZ, ANA", "COSTURA SAN JUAN", "", "Fábrica", "SI", "HOURLY DIRECT", "NO"],
        ["2002", "GOMEZ, LUIS", "CALIDAD", "", "Fábrica", "SI", "NON EXEMPT", "NO"],
    ])
    at = _login(_app(wb))
    at = _ir(at, "Fábrica San Juan", "🟢 Panel RRHH")
    at = _login_rrhh(at)
    _w(at.selectbox, "lider_persona_").select("PEREZ, ANA")
    at = at.run()
    _w(at.radio, "lider_valor_").set_value("SI")
    at = at.run()
    assert _w(at.button, "btn_lider_").disabled           # falta confirmar
    _w(at.checkbox, "lider_conf_2001_").check()
    at = at.run()
    _w(at.button, "btn_lider_").click()
    at = at.run()
    assert not at.exception, at.exception
    filas = wb.worksheet("padron").as_dicts()
    assert filas[0]["es_lider"] == "SI" and filas[1]["es_lider"] == "NO"


def test_rrhh_marcar_lider_sin_columna_es_lider_da_error_claro(wb):
    at = _login(_app(wb))
    at = _ir(at, "Fábrica San Juan", "🟢 Panel RRHH")
    at = _login_rrhh(at)
    _w(at.selectbox, "lider_persona_").select("PEREZ, ANA")
    at = at.run()
    _w(at.radio, "lider_valor_").set_value("SI")
    _w(at.checkbox, "lider_conf_2001_").check()
    at = at.run()
    _w(at.button, "btn_lider_").click()
    at = at.run()
    assert any("no tiene la columna 'es_lider'" in e.value for e in at.error)


# ── Correcciones de revisión ──────────────────────────────────
def test_bsas_no_volvio_no_puede_pasar_el_fin_de_jornada(wb):
    at = _guardia_en(wb, "Casa Central Bs. As.")
    at = _elegir(at, "3001 — DIAZ, EVA", "Banco / Cajero")
    _hora(at, "🚪").set_value(time(12, 0))
    at.checkbox(key="sr_0").check()
    at = at.run()
    _hora(at, "🏁").set_value(time(16, 30))
    at = at.run()
    assert _boton_guardar(at).disabled
    msgs = [w.value for w in at.warning]
    assert any("Con 'No volvió' se cuenta hasta el fin de su jornada (16:00)" in m for m in msgs)
    assert not any("Si no volvió, marcá" in m for m in msgs)


def test_motivo_otro_sin_texto_bloquea(wb):
    at = _guardia_en(wb, "Fábrica San Juan")
    at = _elegir(at, "2002 — GOMEZ, LUIS", "Otro")
    _hora(at, "🚪").set_value(time(9, 0))
    _hora(at, "🏁").set_value(time(10, 0))
    at = at.run()
    assert any("Escribí el motivo de la salida." in w.value for w in at.warning)
    assert _boton_guardar(at).disabled
    _w(at.text_input, "motivo_otro_").set_value("Trámite raro")
    at = at.run()
    assert not _boton_guardar(at).disabled


def test_tope_se_controla_con_el_año_de_la_fecha_del_permiso(wb):
    from datetime import date
    hoy = date.today()
    prev = hoy.year - 1
    ws = wb.worksheet("permisos")
    ws.rows[1][1] = f"{hoy.year}-01-04"                      # P1: 5h de 2001 en el año actual
    ws.append_row(["P20", f"{hoy.year}-01-05", "2001", "PEREZ, ANA", "10:00", "13:00", "NO",
                   "Banco / Cajero", "SI", 180, 3, "G", "Fábrica", ""])     # 2001: 8h este año (tope)
    ws.append_row(["P21", f"{prev}-03-01", "2002", "GOMEZ, LUIS", "08:00", "16:00", "NO",
                   "Banco / Cajero", "SI", 480, 8, "G", "Fábrica", ""])     # 2002: 8h el año pasado (tope)

    # 2002: tope alcanzado en el año anterior → para el 30/12 de ese año se fuerza NO
    at = _guardia_en(wb, "Fábrica San Juan")
    at = _elegir(at, "2002 — GOMEZ, LUIS")
    _w(at.date_input, "fecha_").set_value(date(prev, 12, 30))
    at = at.run()
    _w(at.selectbox, "motivo_").select("Banco / Cajero")
    at = at.run()
    assert any(f"ya llegó al máximo de 8 h para recuperar en {prev}" in w.value for w in at.warning)
    assert not any(r.key and r.key.startswith("compensa_") for r in at.radio)
    _hora(at, "🚪").set_value(time(9, 0))
    _hora(at, "🏁").set_value(time(10, 0))
    at = at.run()
    at = _guardar(at)
    nuevo = wb.worksheet("permisos").as_dicts()[-1]
    assert nuevo["legajo"] == "2002" and nuevo["compensa"] == "NO" and nuevo["fecha"] == f"{prev}-12-30"

    # 2001: tope alcanzado este año pero no el anterior → el 30/12 del año pasado puede elegir SÍ
    at = _guardia_en(wb, "Fábrica San Juan")
    at = _elegir(at, "2001 — PEREZ, ANA")
    _w(at.date_input, "fecha_").set_value(date(prev, 12, 30))
    at = at.run()
    _w(at.selectbox, "motivo_").select("Banco / Cajero")
    at = at.run()
    assert not any("ya llegó al máximo" in w.value for w in at.warning)
    assert _w(at.radio, "compensa_").value == "SI"
    _w(at.radio, "compensa_").set_value("SI")
    _hora(at, "🚪").set_value(time(9, 0))
    _hora(at, "🏁").set_value(time(10, 0))
    at = at.run()
    at = _guardar(at)
    nuevo = wb.worksheet("permisos").as_dicts()[-1]
    assert nuevo["legajo"] == "2001" and nuevo["compensa"] == "SI" and nuevo["horas_redondeadas"] == 1.0
    # y para hoy sigue bloqueado
    at = _guardia_en(wb, "Fábrica San Juan")
    at = _elegir(at, "2001 — PEREZ, ANA", "Banco / Cajero")
    assert any("ya llegó al máximo" in w.value for w in at.warning)


def test_rrhh_alta_y_lider_muestran_mensaje_y_se_limpian(wb):
    from tests.fake_sheet import HEADERS_PADRON
    wb.hojas["padron"] = FakeWorksheet(HEADERS_PADRON + ["es_lider"], [
        ["2001", "PEREZ, ANA", "COSTURA SAN JUAN", "", "Fábrica", "SI", "HOURLY DIRECT", "NO"],
    ])
    at = _login(_app(wb))
    at = _ir(at, "Fábrica San Juan", "🟢 Panel RRHH")
    at = _login_rrhh(at)
    next(t for t in at.text_input if t.label == "Legajo *").set_value("3050")
    next(t for t in at.text_input if t.label == "Apellido y Nombre *").set_value("Nuevo, Pedro")
    next(b for b in at.button if b.label == "Agregar al padrón").click()
    at = at.run()
    assert any("NUEVO, PEDRO agregado al padrón" in x.value for x in at.success)
    assert next(t for t in at.text_input if t.label == "Legajo *").value == ""
    assert not any("Recargá la página" in x.value for x in at.success)
    _w(at.selectbox, "lider_persona_").select("PEREZ, ANA")
    at = at.run()
    _w(at.radio, "lider_valor_").set_value("SI")
    _w(at.checkbox, "lider_conf_2001_").check()
    at = at.run()
    _w(at.button, "btn_lider_").click()
    at = at.run()
    assert any("PEREZ, ANA: líder" in x.value for x in at.success)
    assert _w(at.selectbox, "lider_persona_").value == "— Seleccioná —"
    assert not any(c.key and c.key.startswith("lider_conf_") for c in at.checkbox)


def test_rrhh_alta_nombre_existente_inactivo_o_de_otra_planta(wb):
    wb.worksheet("padron").rows.append(
        ["3009", "BAJA, JUAN", "CALIDAD", "", "Casa Central", "NO", "NON EXEMPT"])
    at = _login(_app(wb))
    at = _ir(at, "Fábrica San Juan", "🟢 Panel RRHH")
    at = _login_rrhh(at)
    next(t for t in at.text_input if t.label == "Legajo *").set_value("4000")
    next(t for t in at.text_input if t.label == "Apellido y Nombre *").set_value("baja, juan")
    next(b for b in at.button if b.label == "Agregar al padrón").click()
    at = at.run()
    assert any("ya existe dado de baja con legajo 3009: reactivalo" in e.value for e in at.error)
    assert "4000" not in [f["legajo"] for f in wb.worksheet("padron").as_dicts()]
    next(t for t in at.text_input if t.label == "Apellido y Nombre *").set_value("DIAZ, EVA")
    next(b for b in at.button if b.label == "Agregar al padrón").click()
    at = at.run()
    assert any("Ya existe 'DIAZ, EVA' (legajo 3001)" in e.value for e in at.error)


def test_guardia_cambiar_de_planta_no_arrastra_persona_ni_motivo(wb):
    at = _guardia_en(wb, "Casa Central Bs. As.")
    at = _elegir(at, "3001 — DIAZ, EVA", "Trámite Automotor")
    at = _ir(at, "Fábrica San Juan", "🔵 Panel Guardia")
    assert not at.exception, at.exception
    assert _w(at.selectbox, "persona_").value is None
    assert not any(s.key and s.key.startswith("motivo_") for s in at.selectbox)
