"""
ui/guardia.py
─────────────────────────────────────────────────────────────────
Panel de carga del guardia de seguridad.
Solo lógica de presentación — delega cálculos a services y
escritura a repositories.

Diseño: el guardia carga TODO JUNTO al final del turno, en una PC de
monitor grande, y no conoce las políticas. Por eso no hay st.form: todos
los campos son reactivos y un resumen en vivo (arriba del botón) dice qué
se va a guardar y qué falta. El botón queda deshabilitado mientras haya
errores.
"""
import streamlit as st
import pandas as pd
from datetime import date, datetime

from config import (
    COLORES, TOPE_EXTRA_FUERA_TOPE, TOPE_HORAS_POR_PERMISO_BSAS,
)
from services.permisos_service import (
    redondear_horas, minutos_entre, fmt_dur, fmt_horas,
    generar_id, validar_permiso, excede_tope_por_permiso,
    puede_compensar_por_politica, opciones_jornada, validar_jornada,
    estado_tope_persona, motivos_para_planta, sugerir_motivo,
    permiso_duplicado, ultimos_permisos,
)
from repositories.sheets_repo import guardar_permiso


def _label_planta(planta_activa: str) -> str:
    if "San Juan" in planta_activa:
        return "Hola — Fábrica San Juan"
    elif "Bs." in planta_activa:
        return "Hola — Casa Central Bs. As."
    return "Hola — Vista Total"


def _estilos():
    """Estilos mínimos para monitor grande: botón y campos más grandes, foco visible."""
    st.markdown(
        f"""
        <style>
        button[data-testid="stBaseButton-primary"] {{
            min-height: 3.6rem; font-size: 1.35rem; font-weight: 700;
        }}
        [data-testid="stTimeInput"] input {{ font-size: 1.35rem; }}
        .st-key-resumen_permiso, .st-key-resumen_permiso p {{ font-size: 1.2rem; }}
        *:focus-visible {{
            outline: 3px solid {COLORES['primario']} !important; outline-offset: 2px;
        }}
        </style>
        """,
        unsafe_allow_html=True,
    )


def _ultimos_cargados(permisos_activos: pd.DataFrame):
    st.subheader("Últimos cargados")
    ult = ultimos_permisos(permisos_activos, 15)
    if ult.empty:
        st.caption("Todavía no hay permisos cargados.")
    else:
        st.dataframe(ult, use_container_width=True, hide_index=True)


def _pedir_guardia() -> bool:
    """
    Pide el nombre del guardia una vez por sesión. Devuelve True si ya está
    confirmado (y muestra 'Guardia: X' con botón para cambiarlo).
    """
    nombre = st.session_state.get("guardia_nombre")
    if nombre:
        c1, c2 = st.columns([4, 1])
        c1.markdown(f"👮 Guardia: **{nombre}**")
        if c2.button("Cambiar guardia", key="btn_cambiar_guardia", use_container_width=True):
            st.session_state.pop("guardia_nombre", None)
            st.rerun()
        return True
    st.subheader("👮 ¿Quién está cargando?")
    ingresado = st.text_input("Tu nombre y apellido", placeholder="Ej: García Juan",
                              key="guardia_nombre_input")
    if st.button("Confirmar", key="btn_confirmar_guardia", type="primary"):
        if ingresado.strip():
            st.session_state["guardia_nombre"] = ingresado.strip()
            st.rerun()
        else:
            st.error("❌ Escribí tu nombre para poder continuar.")
    return False


def render(
    gc,
    planta_activa: str,
    key_planta: str,
    es_sj: bool,
    es_total: bool,
    padron: pd.DataFrame,
    padron_activos: pd.DataFrame,
    permisos_activos: pd.DataFrame,
    padron_dict: dict,
    nombre_a_legajo: dict,
    nombres_lista: list,
    config_horarios: pd.DataFrame,
):
    _estilos()
    st.title(f"🛡️ {_label_planta(planta_activa)}")

    # Mensaje del último guardado (se guarda en session_state porque tras
    # guardar hay un rerun para resetear los campos).
    _msg = st.session_state.pop("_msg_guardado_guardia", None)
    if _msg:
        st.success(_msg[0])
        st.info(_msg[1])
    # Contador de cargas: va en los keys de los campos, así cada permiso
    # guardado arranca con los valores por defecto y no con los del anterior.
    _n = st.session_state.setdefault("_n_carga_guardia", 0)

    # Desde "Total Empresa" no se carga: no hay una política de planta que
    # aplicar (ni tope, ni motivos, ni Sin Retorno) y el registro quedaría
    # con planta="Total", invisible en las vistas de San Juan y Bs. As.
    if es_total:
        st.info(
            "Para cargar un permiso, elegí la planta (**Fábrica San Juan** o "
            "**Casa Central Bs. As.**) en el menú de la izquierda. "
            "Desde *Total Empresa* solo se pueden consultar los registros."
        )
        _ultimos_cargados(permisos_activos)
        return

    guardia = ""
    if _pedir_guardia():
        guardia = st.session_state["guardia_nombre"]
    else:
        return

    st.info(
        "📋 Cargá los permisos al final del turno, cuando ya sabés si la persona volvió. "
        "Si marcás 'No volvió' y después vuelve, el permiso queda mal."
    )
    st.divider()

    # ── 1. Persona (un solo buscador) ────────────────────────
    opciones_persona = {
        f"{leg} — {nom}": leg
        for leg, nom in sorted(padron_dict.items(), key=lambda kv: kv[1])
    }
    persona_sel = st.selectbox(
        "👤 Persona", list(opciones_persona), index=None,
        placeholder="Escribí nombre o legajo…", key=f"persona_{key_planta}_{_n}",
    )
    legajo = opciones_persona.get(persona_sel, "")
    nombre = padron_dict.get(legajo, "")
    if not legajo:
        st.caption("Elegí a la persona para empezar a cargar el permiso.")
        st.divider()
        _ultimos_cargados(permisos_activos)
        return

    es_lider = False
    if not padron_activos.empty:
        vals = padron_activos[padron_activos["legajo"] == legajo]["es_lider"].values
        es_lider = len(vals) > 0 and str(vals[0]).upper() == "SI"

    tarjeta = st.container(border=True)   # se completa más abajo, cuando se conocen motivo y horario
    col_izq, col_der = st.columns(2)

    # ── 2. Fecha, horario del día y motivo ───────────────────
    with col_izq:
        fecha_permiso = st.date_input(
            "📅 Fecha del permiso", value=date.today(), max_value=date.today(),
            format="DD/MM/YYYY", key=f"fecha_{_n}",
        )

        # El fin de jornada lo confirma el guardia por permiso. Por defecto se
        # deduce de config_horarios (horario especial, excluidos, solo_legajos)
        # para la FECHA del permiso. San Juan: S/R bloquea la entrada y calcula
        # contra este horario. Bs. As.: S/R solo lo SUGIERE como hora de vuelta.
        oj = opciones_jornada(config_horarios, key_planta, fecha_permiso, legajo)
        op_red = (f"Horario reducido (hasta {oj['fin_reducido']:%H:%M})"
                  if oj["fin_reducido"] else None)
        op_nor = f"Horario normal (hasta {oj['fin_normal']:%H:%M})"
        op_otro = "Otro horario"
        opciones_j = [o for o in (op_red, op_nor, op_otro) if o]
        default_j = {"reducido": op_red, "normal": op_nor, "otro": op_otro}[oj["default"]]
        jornada = st.radio(
            "🕐 ¿Qué horario hace hoy esta persona?", opciones_j,
            index=opciones_j.index(default_j), horizontal=True,
            key=f"jornada_{key_planta}_{legajo}_{_n}_{fecha_permiso:%Y%m%d}",
            help="Por defecto se usa el horario cargado por RRHH. Cambialo si hoy esta persona "
                 "hace otro horario (ej: se quedó en horario normal).",
        )
        if jornada == op_red:
            fin_jornada = oj["fin_reducido"]
        elif jornada == op_nor:
            fin_jornada = oj["fin_normal"]
        else:
            fin_jornada = st.time_input(
                "Termina a las",
                value=oj["fin_auto"] if oj["default"] == "otro" else oj["fin_normal"],
                step=60, key=f"jornada_otro_{key_planta}_{legajo}_{_n}_{fecha_permiso:%Y%m%d}",
            )

        motivos = motivos_para_planta(key_planta)

        def _fmt_motivo(m: str) -> str:
            if m == "Otro":
                return m
            if puede_compensar_por_politica(m, key_planta, es_lider):
                return f"{m} — recupera horas"
            return f"{m} — no recupera"

        motivo_sel = st.selectbox(
            "📋 Motivo de la salida", motivos, index=None, format_func=_fmt_motivo,
            placeholder="Elegí el motivo…", key=f"motivo_{key_planta}_{_n}",
        )
        motivo_otro = ""
        if motivo_sel == "Otro":
            motivo_otro = st.text_input(
                "✏️ Escribí el motivo", placeholder="Ej: Trámite bancario especial",
                max_chars=80, key=f"motivo_otro_{key_planta}_{_n}",
            )
            _sug = sugerir_motivo(motivo_otro, motivos)
            if _sug:
                st.warning(f"¿Quisiste decir **{_sug}**? Si es eso, elegilo de la lista de motivos.")

    # ── 3. Política, tope y tarjeta de estado ────────────────
    est = estado_tope_persona(permisos_activos, legajo, fecha_permiso.year,
                              motivo_sel, key_planta, es_lider)
    puede_compensar = est["puede_compensar"]

    with tarjeta:
        st.subheader(f"✅ {nombre}")
        st.markdown(f"Legajo **{legajo}**" + (" · líder" if es_lider and es_sj else ""))
        st.markdown(f"🕐 Horario de hoy: **{jornada}**" +
                    (f" — termina a las {fin_jornada:%H:%M}" if jornada == op_otro else ""))
        if motivo_sel is None:
            st.markdown("💰 Elegí el motivo para saber si puede recuperar las horas.")
        elif not est["politica_ok"]:
            _pol = "San Juan (RR.HH. 020)" if es_sj else "Bs. As. (convenio 036)"
            st.markdown(
                f"💰 **No puede recuperar horas** por «{motivo_sel}»: no está contemplado en la "
                "política de su planta. Se guarda como 'no recupera'.",
                help=f"Política de {_pol}: solo algunos motivos permiten recuperar las horas.",
            )
        elif est["cupo_extra"]:
            if est["alcanzado"]:
                st.warning(
                    f"⚠️ {nombre} ya usó las {TOPE_EXTRA_FUERA_TOPE} h de cupo especial en "
                    f"{fecha_permiso.year}. Se guarda como 'no recupera'."
                )
            else:
                st.markdown(
                    f"💰 Puede recuperar horas. Cupo especial: le quedan "
                    f"**{fmt_horas(est['disponible'])}** de {TOPE_EXTRA_FUERA_TOPE} h en {fecha_permiso.year}.",
                    help="Este motivo tiene un cupo propio por año, aparte del máximo normal "
                         "(solo San Juan).",
                )
        elif est["alcanzado"]:
            st.warning(
                f"⚠️ {nombre} ya llegó al máximo de {est['tope']:.0f} h para recuperar en "
                f"{fecha_permiso.year} ({est['consumido']:.1f} h usadas). Se guarda como 'no recupera'."
            )
        else:
            st.markdown(
                f"💰 Puede recuperar horas. Le quedan **{fmt_horas(est['disponible'])}** para "
                f"recuperar en {fecha_permiso.year} (máximo {est['tope']:.0f} h por año).",
                help=("Política de Bs. As. (convenio 036): 10 h por año para todos."
                      if not es_sj else
                      "Política de San Juan (RR.HH. 020): 8 h por año, 16 h para líderes."),
            )
        if not es_sj:
            st.caption(f"Máximo {TOPE_HORAS_POR_PERMISO_BSAS} h por permiso.")

    # ── 4. Horas y compensación ──────────────────────────────
    with col_der:
        sin_retorno = st.checkbox(
            "🔴 No volvió", value=False, key=f"sr_{_n}",
            help="Marcalo solo si la persona ya terminó el turno sin volver. "
                 "Cargá los permisos al final del turno: si marcás 'No volvió' y después vuelve, "
                 "el permiso queda mal.",
        )
        hora_salida = st.time_input(
            "🚪 Hora en que salió", value=None, step=60, key=f"hora_sal_{_n}",
            help="Salió = cuándo se fue de la planta. Volvió = cuándo regresó.",
        )
        # San Juan: 'No volvió' bloquea el regreso y calcula contra el fin de
        # jornada. Bs. As.: solo lo propone, el campo sigue editable.
        sr_bloqueado = sin_retorno and es_sj
        sr_sugerido = sin_retorno and not es_sj
        if sr_bloqueado:
            etiqueta = f"🏁 Hora de vuelta (automática: fin de jornada {fin_jornada:%H:%M})"
            modo = "bloq"
        elif sr_sugerido:
            etiqueta = f"🏁 Hasta qué hora se cuenta (sugerido {fin_jornada:%H:%M} — no volvió)"
            modo = "sug"
        else:
            etiqueta = "🏁 Hora en que volvió"
            modo = "normal"
        clave_ent = f"hora_ent_{_n}_{modo}_{legajo}" + (f"_{fin_jornada:%H%M}" if modo != "normal" else "")
        hora_entrada = st.time_input(
            etiqueta, value=fin_jornada if sin_retorno else None, step=60,
            disabled=sr_bloqueado, key=clave_ent,
        )
        if sr_sugerido:
            st.caption("En Bs. As. se propone el fin de jornada. Si terminó a otra hora, cambiala.")

        if puede_compensar:
            compensa = st.radio(
                "💰 ¿Va a recuperar las horas otro día?", ["SI", "NO"],
                index=1 if motivo_sel == "Otro" else 0, horizontal=True,
                format_func=lambda v: "Sí, las recupera" if v == "SI" else "No",
                key=f"compensa_{key_planta}_{_n}_{motivo_sel}",
                help="Sí = se queda horas de más otro día para recuperarlas. "
                     "No = no se descuenta ni se recupera.",
            )
        else:
            compensa = "NO"
            st.markdown("💰 **No recupera las horas** (según el motivo o el máximo anual).")

    # ── 5. Validación y resumen en vivo ──────────────────────
    errores = []
    if motivo_sel is None:
        errores.append("Falta elegir el motivo.")
    if motivo_sel == "Otro" and not motivo_otro.strip():
        errores.append("Escribí el motivo de la salida.")
    errores += validar_permiso(nombre, guardia, sr_bloqueado, hora_salida, hora_entrada,
                               hora_fin_turno=None, sin_retorno_sugerido=sr_sugerido)
    errores += validar_jornada(hora_salida, hora_entrada, sr_bloqueado, fin_jornada,
                               sin_retorno_sugerido=sr_sugerido)

    horas_ok = hora_salida is not None and (sr_bloqueado or hora_entrada is not None)
    horas_invertidas = horas_ok and not sr_bloqueado and hora_entrada <= hora_salida
    mins = hrs = 0.0
    if horas_ok and not horas_invertidas:
        mins = minutos_entre(hora_salida, fin_jornada if sr_bloqueado else hora_entrada)
        hrs = redondear_horas(mins)
        if sr_bloqueado and compensa != "SI":
            hrs = 0.0
        if compensa == "SI" and excede_tope_por_permiso(hrs, key_planta):
            errores.append(
                f"Este permiso equivale a {fmt_horas(hrs)} y supera el máximo de "
                f"{TOPE_HORAS_POR_PERMISO_BSAS}h por permiso. Dividí el trámite o marcá que no recupera."
            )

    motivo_final = (motivo_otro.strip() if motivo_sel == "Otro" and motivo_otro.strip()
                    else (motivo_sel or ""))
    dup = permiso_duplicado(permisos_activos, legajo, fecha_permiso)

    with st.container(border=True, key="resumen_permiso"):
        if errores:
            st.markdown("**Para poder guardar falta resolver esto:**")
            for e in errores:
                st.warning(f"⚠️ {e}")
        else:
            if sin_retorno:
                vuelta = f"no volvió, se cuenta hasta {(fin_jornada if sr_bloqueado else hora_entrada):%H:%M}"
            else:
                vuelta = f"volvió {hora_entrada:%H:%M}"
            recupera = (f"**{int(hrs)} h a recuperar**" if compensa == "SI" else "no recupera")
            st.markdown(
                f"**Vas a guardar:** {nombre} ({legajo}) · {fecha_permiso:%d/%m/%Y} · "
                f"salió {hora_salida:%H:%M} → {vuelta} · {motivo_final} · "
                f"{fmt_dur(mins)} fuera · {recupera}"
            )
        if dup:
            st.warning(
                f"⚠️ Ya hay un permiso de esta persona el {fecha_permiso:%d/%m} "
                f"({dup['hora_salida']} → {dup['hora_entrada']}). Fijate que no sea el mismo."
            )

    guardar = st.button("💾 GUARDAR PERMISO", type="primary", use_container_width=True,
                        disabled=bool(errores), key="guardar_permiso")

    if guardar:
        # Defensa: el botón ya está deshabilitado con errores, pero se
        # re-valida con los valores de esta corrida antes de escribir.
        if errores:
            for e in errores:
                st.error(f"❌ {e}")
        else:
            try:
                guardar_permiso(gc, {
                    "id":                generar_id("P"),
                    "fecha":             fecha_permiso.strftime("%Y-%m-%d"),
                    "legajo":            legajo,
                    "nombre":            nombre,
                    "hora_salida":       hora_salida.strftime("%H:%M"),
                    "hora_entrada":      "S/R" if sr_bloqueado else hora_entrada.strftime("%H:%M"),
                    "sin_retorno":       "SI" if sin_retorno else "NO",
                    "motivo":            motivo_final,
                    "compensa":          compensa,
                    "minutos_reales":    round(mins, 1),
                    "horas_redondeadas": hrs,
                    "registrado_por":    guardia,
                    "planta":            key_planta,
                    "fin_jornada":       fin_jornada.strftime("%H:%M"),
                    "timestamp":         datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                })
            except Exception as e:
                st.error(f"❌ Error al guardar: {e}")
            else:
                _info = (f"Tiempo fuera: {fmt_dur(mins)} → **{int(hrs)}h a recuperar**"
                         if compensa == "SI"
                         else f"Tiempo fuera: {fmt_dur(mins)} — no recupera")
                st.session_state["_msg_guardado_guardia"] = (f"✅ Guardado — {nombre}", _info)
                st.session_state["_n_carga_guardia"] = _n + 1
                st.rerun()

    st.divider()
    _ultimos_cargados(permisos_activos)
