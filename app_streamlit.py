from __future__ import annotations

import streamlit as st

from autonomous_betting_agent.sidebar_nav import render_app_sidebar

TEXT = {
    'en': {
        'title': 'ABA Signal Pro',
        'caption': 'Powered by Reparodynamics',
        'body': 'Start a scan, then use the Core section in the sidebar to lock prices and review results.',
        'steps': 'Lock selections in Odds Lock Pro. Check records in Proof Center and Dashboard, then prepare a report in Report Studio.',
        'local': 'No API key is needed for local records or manual inputs. Live scans require a configured provider and a successful request.',
        'advanced': 'Find Learning Memory, storage and admin pages under Show advanced tools in the sidebar.',
        'predictor': 'Open Pro Predictor',
        'local_title': 'Work with your own data',
        'tools': (
            ('Compare odds', 'Enter prices or upload a CSV to check a market across sportsbooks.'),
            ('Manage subscribers', 'Set book access and limits, then preview individual reports.'),
            ('Review results', 'Check saved selections and the evidence behind your record.'),
        ),
    },
    'es': {
        'title': 'ABA Signal Pro',
        'caption': 'Impulsado por Reparodynamics',
        'body': 'Inicia un análisis y usa la sección Principal de la barra lateral para registrar cuotas y revisar resultados.',
        'steps': 'Registra selecciones en Odds Lock Pro. Verifica los datos en Centro de Prueba y Dashboard y prepara un informe en Report Studio.',
        'local': 'No necesitas una clave API para registros locales ni entradas manuales. Los análisis en vivo requieren un proveedor configurado y una consulta exitosa.',
        'advanced': 'Encuentra Memoria de Aprendizaje, almacenamiento y administración en Mostrar herramientas avanzadas en la barra lateral.',
        'predictor': 'Abrir Predictor Pro',
        'local_title': 'Trabaja con tus datos',
        'tools': (
            ('Comparar cuotas', 'Ingresa cuotas o sube un CSV para comparar las casas de apuestas.'),
            ('Administrar suscriptores', 'Define las casas y los límites de cada perfil y revisa sus informes.'),
            ('Revisar resultados', 'Revisa tus selecciones y consulta las pruebas de cada registro.'),
        ),
    },
}
SHORTCUTS = (
    ('market_optimizer', ':material/compare_arrows:'),
    ('subscriber_intelligence', ':material/group:'),
    ('proof_center', ':material/fact_check:'),
)

# Static half-pitch artwork. Only the start panel receives these styles.
HOME_CSS = """<style>
.st-key-aba_start {
    position:relative; isolation:isolate; overflow:hidden; border-radius:18px;
    background:linear-gradient(115deg,#102a22 20%,#15432f 95%); border:1px solid #406754;
    padding:clamp(1.4rem,3vw,2.5rem); gap: .65rem;
}
.st-key-aba_start::after {
    content:""; position:absolute; z-index:-1; right:-1%; width:41%; height:120%; top:-10%;
    background: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 350 310'%3E%3Cg fill='none' stroke='%239beab7' stroke-width='1.3' transform='rotate(-14 176 156)'%3E%3Cg opacity='.33'%3E%3Cpath d='M40 -30V340 M40 45H330V265H40 M330 87H249V223H330 M330 127H302V183H330 M249 122A38 38 0 0 0 249 188'/%3E%3Ccircle cx='40' cy='155' r='48'/%3E%3C/g%3E%3Cpath stroke-dasharray='5 5' d='M76 211Q159 229 173 104Q210 88 278 155'/%3E%3Cg fill='%23b9efc9'%3E%3Ccircle cx='76' cy='211' r='6'/%3E%3Ccircle cx='173' cy='104' r='6'/%3E%3Ccircle cx='278' cy='155' r='6'/%3E%3C/g%3E%3Ccircle cx='278' cy='155' r='12'/%3E%3Cpath stroke-width='2' d='M118 122l12 12m-12 0l12 -12M219 178l12 12m-12 0l12 -12M217 70l12 12m-12 0l12 -12'/%3E%3C/g%3E%3C/svg%3E") center/contain no-repeat;
}
.st-key-aba_start [data-testid="stCaptionContainer"] p { color:#b9efc9; font-weight:700;
    text-transform:uppercase; letter-spacing:.13em; font-size:.74rem; }
.st-key-aba_start h1 {font-size:clamp(2rem,4.5vw,4rem); padding:0 0 .48rem; }
.st-key-aba_start [data-testid="stAlertContainer"] { background:transparent; color:#eef7f4; padding:0; border:0; }
.st-key-aba_start [data-testid="stAlert"] {max-width:55ch; width:60%; margin-bottom:.7rem;}
.st-key-aba_start [data-testid="stPageLink"] a { width:fit-content; padding:.69rem 1.15rem;
    background:#b9efc9; color:#082017; border-radius:8px; }
.st-key-aba_start [data-testid="stPageLink"] a:hover {background:#ddffe5;}
.st-key-aba_start [data-testid="stPageLink"] a * {color:#082017 !important; font-weight:750;}
.st-key-aba_start [data-testid="stCaptionContainer"] {opacity:1;}
[data-testid="stMain"] .block-container:has(.st-key-aba_start) {padding-top:5rem;}
.st-key-aba_local button {min-height:48px; background:#142c23; color:#b9efc9; border-color:#406754;}
.st-key-aba_local button:hover {background:#21513a; color:#eef7f4;}
@media(max-width:960px){
    .st-key-aba_start::after {display:none;}
    .st-key-aba_start [data-testid="stAlert"] {width:100%;}
}
</style>"""


def render_home() -> None:
    """Render each Streamlit execution, independently of Python's module cache."""
    st.set_page_config(page_title='ABA Signal Pro', layout='wide', initial_sidebar_state='auto')
    language = render_app_sidebar('home', language_key='global_language', selector='radio')
    copy = TEXT[language]
    st.markdown(HOME_CSS, unsafe_allow_html=True)
    with st.container(key='aba_start'):
        st.caption(copy['caption'])
        st.title(copy['title'])
        st.info(copy['body'])
        st.page_link('pages/pro_predictor_volume.py', label=copy['predictor'], icon=':material/arrow_forward:')
    with st.container(key='aba_local'):
        st.subheader(copy['local_title'], anchor=False)
        for column, (page, icon), (label, description) in zip(st.columns(3), SHORTCUTS, copy['tools']):
            with column:
                if st.button(label, key=f'open_{page}', icon=icon, use_container_width=True):
                    st.switch_page(f'pages/{page}.py')
                st.caption(description)
    st.divider()
    st.caption(copy['steps'])
    st.caption(copy['local'])
    st.caption(copy['advanced'])


if __name__ == '__main__':
    render_home()
