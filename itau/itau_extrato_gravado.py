"""
Extrato Itaú Empresas — Conta Corrente (PDF + OFX) + Aplicações Automáticas (PDF).
Empresa já deve estar logada ao chamar extrato_gravado().

Fluxo CC:
  Menu Conta corrente → Ir para Conta corrente → Extrato detalhado
  → Mês anterior → Salvar em PDF → Salvar → Salvar em OFX → Sim, com saldo do dia

Fluxo Aplicações (opcional — pula se não existir):
  Menu Conta corrente → Ir para Conta corrente → Aplicações Automáticas
  → Posição Mensal Aplic Aut Mais → Extrato consolidado → Continuar
  → visualizar mês anterior → Baixar PDF (viewer Chrome)
"""

import time
import shutil
import calendar
from datetime import date
from pathlib import Path
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import TimeoutException, NoSuchElementException
from selenium.webdriver.common.action_chains import ActionChains


_MESES_PT = {
    1: "Janeiro", 2: "Fevereiro", 3: "Março", 4: "Abril",
    5: "Maio", 6: "Junho", 7: "Julho", 8: "Agosto",
    9: "Setembro", 10: "Outubro", 11: "Novembro", 12: "Dezembro",
}


def _mes_anterior():
    hoje = date.today()
    ano, mes = (hoje.year - 1, 12) if hoje.month == 1 else (hoje.year, hoje.month - 1)
    mm = f"{mes:02d}"
    return mm, mes, ano


def _renomear(download_dir: Path, output_dir: Path, nome: str, ext: str, timeout: int = 60):
    pastas = [download_dir, Path.home() / "Downloads"]
    prazo = time.time() + timeout
    while time.time() < prazo:
        for pasta in pastas:
            try:
                candidatos = [
                    f for f in pasta.iterdir()
                    if f.suffix.lower() == ext.lower()
                    and not f.name.endswith(".crdownload")
                    and not f.name.endswith(".tmp")
                    and time.time() - f.stat().st_mtime < 300
                ]
            except Exception:
                continue
            if not candidatos: continue
            arq = max(candidatos, key=lambda f: f.stat().st_mtime)
            destino = output_dir / f"{nome}{ext}"
            if destino.exists():
                destino.unlink()
            output_dir.mkdir(parents=True, exist_ok=True)
            shutil.move(str(arq), str(destino))
            print(f"  ✓ Salvo: {destino.name}")
            return
        time.sleep(0.8)
    print(f"  ✗ Arquivo {ext} não chegou em {timeout}s")


# ── Menu Conta corrente (shadow DOM) ─────────────────────────────────────────

_JS_SHADOW_CC = """
return (function() {
    // 1) Light DOM (Angular Emulated encapsulation — _ngcontent atribuido ao botao)
    var btn = document.querySelector('mf-frontmenu button[aria-label="Conta corrente"]');
    if (btn) return btn;
    // 2) Shadow root aberto (fallback)
    var host = document.querySelector('mf-frontmenu');
    if (!host || !host.shadowRoot) return null;
    function deep(root) {
        var el = root.querySelector('button[aria-label="Conta corrente"]');
        if (el) return el;
        var all = root.querySelectorAll('*');
        for (var i = 0; i < all.length; i++) {
            if (all[i].shadowRoot) {
                var f = deep(all[i].shadowRoot);
                if (f) return f;
            }
        }
        return null;
    }
    return deep(host.shadowRoot);
})()
"""


def _js_shadow_texto(texto: str) -> str:
    return f"""
return (function() {{
    // Light DOM primeiro
    var all = document.querySelectorAll('button,a');
    for (var i = 0; i < all.length; i++) {{
        if ((all[i].textContent || '').trim().indexOf({texto!r}) !== -1) return all[i];
    }}
    // Shadow root de mf-frontmenu
    var host = document.querySelector('mf-frontmenu');
    if (!host || !host.shadowRoot) return null;
    function deep(root) {{
        var els = root.querySelectorAll('button,a');
        for (var i = 0; i < els.length; i++) {{
            if ((els[i].textContent || '').trim().indexOf({texto!r}) !== -1) return els[i];
        }}
        var all2 = root.querySelectorAll('*');
        for (var i = 0; i < all2.length; i++) {{
            if (all2[i].shadowRoot) {{
                var f = deep(all2[i].shadowRoot);
                if (f) return f;
            }}
        }}
        return null;
    }}
    return deep(host.shadowRoot);
}})()
"""


_JS_DIAGNOSTICO = """
return (function() {
    try {
        var mfHost = document.querySelector('mf-frontmenu');
        var res = [
            'readyState=' + document.readyState,
            'url=' + location.href.substring(0, 80),
            'mf-frontmenu=' + (mfHost ? 'YES' : 'NO'),
            'mf-frontmenu.shadowRoot=' + (mfHost ? (mfHost.shadowRoot ? 'open' : 'null/closed') : 'N/A'),
            'btn_light=' + (document.querySelector('mf-frontmenu button[aria-label="Conta corrente"]') ? 'YES' : 'NO'),
            'btn_global=' + (document.querySelector('button[aria-label="Conta corrente"]') ? 'YES' : 'NO'),
        ];
        if (mfHost && mfHost.shadowRoot) {
            var btns = mfHost.shadowRoot.querySelectorAll('button');
            var labels = [];
            for (var i=0; i<btns.length; i++) {
                labels.push(btns[i].getAttribute('aria-label') || btns[i].textContent.trim().substring(0,30));
            }
            res.push('shadow_buttons: ' + JSON.stringify(labels));
        }
        return res;
    } catch(err) {
        return ['ERRO_JS: ' + err.message];
    }
})()
"""


def _interface_antiga(driver) -> bool:
    """Retorna True se o cliente usa a interface legada (internet4/5/6.itau.com.br)."""
    try:
        url = driver.current_url
        return any(h in url for h in ("internet4.", "internet5.", "internet6."))
    except Exception:
        return False


def _aguardar_home(driver, timeout: int = 25):
    """Aguarda home carregar — detecta automaticamente nova vs antiga interface."""
    print("  → Aguardando home do Itaú carregar...")
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            # Interface nova: mf-frontmenu
            if driver.execute_script("return !!document.querySelector('mf-frontmenu');"):
                time.sleep(0.5)
                return
            # Interface legada (internet4/5/6): menu-item-top
            if driver.execute_script("return !!document.querySelector('a.menu-item-top');"):
                print("  → Interface legada detectada (menu-item-top)")
                time.sleep(0.5)
                return
        except Exception:
            pass
        time.sleep(0.4)

    # Diagnóstico antes de falhar
    try:
        info = driver.execute_script(_JS_DIAGNOSTICO) or []
        print("  ⚠ Timeout — diagnóstico:")
        for linha in info:
            print(f"      {linha}")
    except Exception:
        pass
    raise TimeoutException(f"_aguardar_home: home não encontrada em {timeout}s")


def _clicar_conta_corrente(driver, wait):
    """Abre o menu Conta corrente e clica em 'Ir para Conta corrente'.
    Na interface legada (internet4/5/6) o menu é diferente — _navegar_conta_corrente cuida disso."""
    if _interface_antiga(driver):
        print("  → Interface legada — menu será tratado por _navegar_conta_corrente")
        return

    # 1) Abre o menu Conta corrente
    el = driver.execute_script(_JS_SHADOW_CC)
    if el:
        driver.execute_script("arguments[0].click();", el)
        print("  → Menu 'Conta corrente' aberto")
    else:
        # Diagnóstico
        info_sr = driver.execute_script("""
        return (function() {
            var h = document.querySelector('mf-frontmenu');
            if (!h) return 'mf-frontmenu ausente no light DOM';
            if (!h.shadowRoot) return 'mf-frontmenu encontrado, shadowRoot=null (fechado)';
            var btns = h.shadowRoot.querySelectorAll('button');
            var labels = [];
            for (var i=0; i<btns.length; i++) {
                labels.push(btns[i].getAttribute('aria-label') || btns[i].textContent.trim().substring(0,30));
            }
            return 'shadowRoot open, botoes: ' + JSON.stringify(labels);
        })()
        """)
        print(f"  ⚠ _JS_SHADOW_CC retornou null: {info_sr}")

        # Fallback: light DOM
        try:
            el = wait.until(EC.element_to_be_clickable(
                (By.CSS_SELECTOR, "button[aria-label='Conta corrente']")
            ))
            driver.execute_script("arguments[0].click();", el)
            print("  → Menu 'Conta corrente' aberto (light DOM fallback)")
        except TimeoutException:
            # Último recurso: clica no host mf-frontmenu
            host = driver.find_element(By.CSS_SELECTOR, "mf-frontmenu")
            driver.execute_script("arguments[0].click();", host)
            print("  → Clicou em mf-frontmenu (host fallback)")
    time.sleep(0.8)

    # 2) Ir para Conta corrente
    btn_ir = None
    for _ in range(12):
        btn_ir = driver.execute_script(_js_shadow_texto("Ir para Conta corrente"))
        if btn_ir:
            break
        time.sleep(0.5)
    if not btn_ir:
        try:
            btn_ir = WebDriverWait(driver, 8).until(EC.element_to_be_clickable(
                (By.XPATH, "//*[contains(normalize-space(.),'Ir para Conta corrente')]")
            ))
        except TimeoutException:
            pass

    if not btn_ir:
        raise NoSuchElementException("'Ir para Conta corrente' não encontrado")

    driver.execute_script("arguments[0].click();", btn_ir)
    print("  → 'Ir para Conta corrente' clicado")
    time.sleep(2.0)


# ── Convivência (iframe do extrato) ──────────────────────────────────────────

_JS_TODOS_IFRAMES = """
return (function() {
    var frames = [];
    // light DOM — inclui <iframe> E <frame> (frameset do sistema legado)
    var nl = document.querySelectorAll('iframe, frame');
    for (var i = 0; i < nl.length; i++) frames.push(nl[i]);
    // shadow roots — inclui <iframe> E <frame> dentro de shadow DOM
    var all = document.querySelectorAll('*');
    for (var i = 0; i < all.length; i++) {
        var sr = all[i].shadowRoot;
        if (!sr) continue;
        var si = sr.querySelectorAll('iframe, frame');
        for (var j = 0; j < si.length; j++) {
            if (frames.indexOf(si[j]) === -1) frames.push(si[j]);
        }
    }
    return frames;
})();
"""

_ALVO_CONVIVENCIA_PADRAO = [
    "voxel-select#select-periodo",
    "a[aria-label*='Extrato detalhado']",
    "a[aria-label*='Aplicações Automáticas']",
    "input#TipoExtConsolidado",
    "table#aba2",
]

# Alvos que existem tanto na interface nova quanto na legada
_ALVO_UNIVERSAL = [
    "table#aba2",
    "input#TipoExtConsolidado",
]


def _fechar_popups(driver):
    """Fecha modais e popups comuns do Itaú que bloqueiam o menu.
    Silencioso — pula se nada aparecer."""
    # Popup H2O (botão X)
    for sel in (
        "button.close-btn-H2O",
        "button[aria-label='Fechar (Esc)']",
        "button[onclick*='_closeModalH2o']",
    ):
        try:
            btns = driver.find_elements(By.CSS_SELECTOR, sel)
            for btn in btns:
                try:
                    driver.execute_script("arguments[0].click();", btn)
                    print("  → Popup H2O fechado")
                    time.sleep(0.5)
                except Exception:
                    pass
        except Exception:
            pass

    # Alert JS
    try:
        driver.switch_to.alert.dismiss()
        time.sleep(0.3)
    except Exception:
        pass


def _navegar_conta_corrente(driver):
    """Clica em 'conta corrente' → 'ir para a página de conta corrente' se existir.
    Alguns clientes precisam desse passo antes de acessar extrato/aplicações.
    Silencioso — pula se os elementos não estiverem presentes."""
    _fechar_popups(driver)
    try:
        menu = WebDriverWait(driver, 5).until(
            EC.element_to_be_clickable((By.CSS_SELECTOR, "a[aria-label='conta corrente'].menu-item-top"))
        )
        pass
    except TimeoutException:
        return

    # Não clica no menu (abre dropdown que some) — clica direto no link via JS
    # e espera a URL mudar
    url_antes = driver.current_url
    clicou = driver.execute_script("""
        var els = document.querySelectorAll('a');
        for (var i = 0; i < els.length; i++) {
            if (els[i].textContent.trim().toLowerCase().indexOf('ir para a p') !== -1) {
                els[i].click();
                return true;
            }
        }
        return false;
    """)
    if clicou:
        print("  → 'Ir para conta corrente' clicado (JS direto)")
        # Aguarda URL mudar
        deadline = time.time() + 8
        while time.time() < deadline:
            try:
                if driver.current_url != url_antes:
                    break
            except Exception:
                break
            time.sleep(0.4)
        time.sleep(1.5)
    else:
        print("  ⚠ Link 'ir para conta corrente' não encontrado")


def _aguardar_e_entrar_convivencia(driver, timeout: int = 25, alvo=None):
    """
    Aguarda o conteúdo de extrato aparecer e entra no iframe correto.
    Escaneia recursivamente iframes (inclusive shadow DOM) até 5 níveis.
    Retorna True se entrou em iframe, False se estava no frame correto (top-level).
    """
    ALVO = alvo if alvo is not None else _ALVO_CONVIVENCIA_PADRAO
    deadline = time.time() + timeout

    def _get_frames():
        try:
            return driver.execute_script(_JS_TODOS_IFRAMES) or []
        except Exception:
            try:
                return driver.find_elements(By.TAG_NAME, "iframe")
            except Exception:
                return []

    def _tem_alvo():
        for sel in ALVO:
            try:
                driver.find_element(By.CSS_SELECTOR, sel)
                return True
            except Exception:
                pass
        return False

    def _buscar_subframes(profundidade=5):
        """Entra em cada sub-iframe e testa. Retorna True com driver no frame correto."""
        if profundidade <= 0:
            return False
        frames = _get_frames()
        for idx in range(len(frames)):
            try:
                frames = _get_frames()
                if idx >= len(frames):
                    break
                driver.switch_to.frame(frames[idx])
                if _tem_alvo():
                    return True
                if _buscar_subframes(profundidade - 1):
                    return True
                driver.switch_to.parent_frame()
            except Exception:
                try:
                    driver.switch_to.parent_frame()
                except Exception:
                    try:
                        driver.switch_to.default_content()
                    except Exception:
                        pass
        return False

    while time.time() < deadline:
        try:
            driver.switch_to.default_content()
        except Exception:
            pass
        if _tem_alvo():
            return False
        if _buscar_subframes():
            return True
        time.sleep(0.5)
    raise TimeoutException(f"_aguardar_e_entrar_convivencia: extrato não carregou em {timeout}s")


def _encontrar_frame_com_texto(driver, texto, timeout=25):
    """
    Varre todos os iframes recursivamente (shadow DOM inclusive) até encontrar
    um frame cujo textContent contenha 'texto'. Driver fica posicionado nesse frame.
    Retorna True se entrou em iframe, False se estava no top-level.
    """
    deadline = time.time() + timeout
    _log_frames = []

    def _get_frames():
        try:
            return driver.execute_script(_JS_TODOS_IFRAMES) or []
        except Exception:
            try:
                return driver.find_elements(By.TAG_NAME, "iframe")
            except Exception:
                return []

    def _tem_texto():
        try:
            return bool(driver.execute_script(
                "return document.body ? document.body.textContent.indexOf(arguments[0]) >= 0 : false;",
                texto
            ))
        except Exception:
            return False

    def _url_curta():
        try:
            return driver.current_url[:70]
        except Exception:
            return "(?)"

    def _buscar(prof=5, caminho="top"):
        if prof <= 0:
            return False
        frames = _get_frames()
        _log_frames.append(f"    [{caminho}] {len(frames)} frame(s) encontrado(s)")
        for idx in range(len(frames)):
            try:
                frames = _get_frames()
                if idx >= len(frames):
                    break
                driver.switch_to.frame(frames[idx])
                url = _url_curta()
                tem = _tem_texto()
                _log_frames.append(f"      [{caminho}→{idx}] url={url}  texto={tem}")
                if tem:
                    return True
                if _buscar(prof - 1, f"{caminho}→{idx}"):
                    return True
                driver.switch_to.parent_frame()
            except Exception:
                try:
                    driver.switch_to.parent_frame()
                except Exception:
                    try:
                        driver.switch_to.default_content()
                    except Exception:
                        pass
        return False

    iteracao = 0
    while time.time() < deadline:
        _log_frames.clear()
        try:
            driver.switch_to.default_content()
        except Exception:
            pass
        if _tem_texto():
            return False
        if _buscar():
            return True
        iteracao += 1
        if iteracao == 1:
            print(f"  [diag] scan inicial — {len(_log_frames)} linha(s):")
            for ln in _log_frames[:20]:
                print(ln)
        time.sleep(0.5)

    print("  [diag] último scan antes de falhar:")
    for ln in _log_frames[:30]:
        print(ln)
    raise TimeoutException(f"Frame com texto '{texto}' não encontrado em {timeout}s")


def _selecionar_mes_anterior(driver, wait):
    """Garante que o select de período esteja em 'Mês anterior'."""
    combobox = wait.until(EC.element_to_be_clickable(
        (By.CSS_SELECTOR, "voxel-select#select-periodo div.voxel-select[role='combobox']")
    ))
    texto_atual = combobox.find_element(By.CLASS_NAME, "voxel-select__text").text.strip()
    if "Mês anterior" in texto_atual:
        print("  → Período já em 'Mês anterior'")
        return

    driver.execute_script("arguments[0].click();", combobox)
    time.sleep(0.8)

    opcao = wait.until(EC.element_to_be_clickable(
        (By.XPATH, "//*[contains(@class,'voxel-option') and contains(normalize-space(.),'Mês anterior')] | //*[@role='option' and contains(normalize-space(.),'Mês anterior')]")
    ))
    driver.execute_script("arguments[0].click();", opcao)
    print("  → 'Mês anterior' selecionado")
    time.sleep(1.0)


def _clicar_btn_layout(driver, wait, texto: str):
    """Clica em botão identificado pela classe nome-btn-layout."""
    el = wait.until(EC.element_to_be_clickable(
        (By.XPATH, f"//span[contains(@class,'nome-btn-layout') and normalize-space(.)='{texto}']")
    ))
    driver.execute_script("arguments[0].scrollIntoView(true);", el)
    driver.execute_script("arguments[0].click();", el)


def _tentar_download_direto(snap_antes: set, download_dir: Path, output_dir: Path,
                            nome: str, ext: str, timeout: int = 12) -> bool:
    """Aguarda arquivo NOVO com extensão específica. Retorna True se capturou."""
    pastas = [download_dir, Path.home() / "Downloads"]
    prazo = time.time() + timeout
    while time.time() < prazo:
        for pasta in pastas:
            try:
                novos = [
                    f for f in pasta.iterdir()
                    if f.name not in snap_antes
                    and f.suffix.lower() == ext.lower()
                    and not f.name.endswith(".crdownload")
                    and not f.name.endswith(".tmp")
                ]
            except Exception:
                continue
            if not novos: continue
            arq = max(novos, key=lambda f: f.stat().st_mtime)
            destino = output_dir / f"{nome}{ext}"
            if destino.exists():
                destino.unlink()
            output_dir.mkdir(parents=True, exist_ok=True)
            shutil.move(str(arq), str(destino))
            print(f"  ✓ Salvo: {destino.name}")
            return True
        time.sleep(0.8)
    return False


# ── Aba Solicitações (fallback) ──────────────────────────────────────────────

_JS_TEXTO_DEEP = """
(function(el) {
    function getText(node) {
        var t = node.textContent || '';
        if (node.shadowRoot) {
            node.shadowRoot.childNodes.forEach(function(c){ t += getText(c); });
        }
        return t;
    }
    return getText(el);
})(arguments[0]);
"""


def _texto_deep(driver, el) -> str:
    """Retorna textContent do elemento incluindo shadow DOM (componentes Voxel)."""
    try:
        return driver.execute_script(_JS_TEXTO_DEEP, el) or ""
    except Exception:
        return el.text or ""


def _linhas_solicitacoes(driver) -> list:
    """Retorna as <tr> da tabela de Solicitações."""
    for xpath in (
        "//table[.//th[contains(normalize-space(),'Tipo')]]//tbody/tr",
        "//table//tbody/tr[.//td]",
    ):
        try:
            rows = driver.find_elements(By.XPATH, xpath)
            if rows:
                return rows
        except Exception:
            pass
    return []


def _clicar_aba_solicitacoes(driver):
    """Clica na aba Solicitações (tenta vários padrões Voxel)."""
    for xpath in (
        "//*[normalize-space(text())='Solicitações' and (self::button or self::span or self::a or self::li)]",
        "//*[contains(normalize-space(text()),'Solicita')]",
        "//*[@role='tab' and contains(normalize-space(),'Solicita')]",
    ):
        try:
            el = WebDriverWait(driver, 4).until(EC.element_to_be_clickable((By.XPATH, xpath)))
            driver.execute_script("arguments[0].click();", el)
            print(f"  → Aba 'Solicitações' clicada ({xpath[:50]})")
            time.sleep(2.5)
            return True
        except TimeoutException:
            pass

    # Shadow DOM
    try:
        clicou = driver.execute_script("""
            function find(root) {
                var all = root.querySelectorAll('*');
                for (var i = 0; i < all.length; i++) {
                    var t = (all[i].textContent || '').trim();
                    if (t === 'Solicitações' || t === 'Solicitacoes') {
                        all[i].click(); return true;
                    }
                    if (all[i].shadowRoot) { if (find(all[i].shadowRoot)) return true; }
                }
                return false;
            }
            return find(document);
        """)
        if clicou:
            print("  → Aba 'Solicitações' clicada (JS shadow)")
            time.sleep(2.5)
            return True
    except Exception:
        pass
    print("  ⚠ Aba 'Solicitações' não encontrada — pode já estar selecionada")
    return False


def _clicar_atualizar(driver):
    try:
        el = WebDriverWait(driver, 3).until(
            EC.element_to_be_clickable((By.ID, "atualizar-historico"))
        )
        driver.execute_script("arguments[0].click();", el)
        print("  → 'Atualizar' clicado")
        time.sleep(1.0)
        return True
    except TimeoutException:
        pass

    for xpath in (
        "//button[@id='atualizar-historico']",
        "//span[contains(@class,'voxel-button-wrapper') and contains(normalize-space(),'Atualizar')]",
        "//button[contains(normalize-space(),'Atualizar')]",
    ):
        try:
            el = WebDriverWait(driver, 3).until(EC.element_to_be_clickable((By.XPATH, xpath)))
            driver.execute_script("arguments[0].click();", el)
            print("  → 'Atualizar' clicado")
            time.sleep(1.0)
            return True
        except TimeoutException:
            pass
    print("  ⚠ Botão 'Atualizar' não encontrado")
    return False


def _verificar_downloads_disco(snap_antes: set, download_dir: Path,
                               output_dir: Path, nome: str,
                               precisa_pdf: bool, precisa_ofx: bool):
    """Varre o disco por arquivos novos (últimos 2 min) que não estavam no snapshot."""
    pdf_ok = not precisa_pdf
    ofx_ok = not precisa_ofx
    limite_tempo = time.time() - 120
    pastas = [download_dir, Path.home() / "Downloads"]

    for pasta in pastas:
        try:
            for f in pasta.iterdir():
                if f.name in snap_antes:
                    continue
                if f.name.endswith((".crdownload", ".tmp")):
                    continue
                try:
                    if f.stat().st_mtime < limite_tempo:
                        continue
                except Exception:
                    continue
                ext = f.suffix.lower()
                if precisa_pdf and not pdf_ok and ext == ".pdf":
                    destino = output_dir / f"{nome}.pdf"
                    if destino.exists():
                        destino.unlink()
                    output_dir.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(f), str(destino))
                    print(f"  ✓ PDF encontrado no disco: {destino.name}")
                    pdf_ok = True
                elif precisa_ofx and not ofx_ok and ext == ".ofx":
                    destino = output_dir / f"{nome}.ofx"
                    if destino.exists():
                        destino.unlink()
                    output_dir.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(f), str(destino))
                    print(f"  ✓ OFX encontrado no disco: {destino.name}")
                    ofx_ok = True
        except Exception:
            pass

    return pdf_ok, ofx_ok


def _baixar_via_solicitacoes(driver, download_dir: Path, output_dir: Path,
                             nome: str, n_linhas_antes: int,
                             precisa_pdf: bool, precisa_ofx: bool,
                             snap_antes: set = None):
    """Fallback: clica Atualizar indefinidamente até baixar PDF e OFX."""
    # Verifica se os arquivos já existem no output_dir
    if precisa_pdf and (output_dir / f"{nome}.pdf").exists():
        print("  ✓ PDF já existe no disco — marcado como OK")
        precisa_pdf = False
    if precisa_ofx and (output_dir / f"{nome}.ofx").exists():
        print("  ✓ OFX já existe no disco — marcado como OK")
        precisa_ofx = False
    if not precisa_pdf and not precisa_ofx:
        return

    if snap_antes is None:
        snap_antes = _snapshot_downloads(download_dir)

    print("  → Fallback: aguardando Solicitações (sem limite de tempo)...")
    _clicar_aba_solicitacoes(driver)

    pdf_ok = not precisa_pdf
    ofx_ok = not precisa_ofx
    primeira = True
    tentativa = 0

    while not (pdf_ok and ofx_ok):
        # Clica Atualizar
        tentativa += 1
        _clicar_atualizar(driver)

        # A cada 2 tentativas, varre o disco
        if tentativa % 2 == 0:
            pdf_ok, ofx_ok = _verificar_downloads_disco(
                snap_antes, download_dir, output_dir, nome,
                precisa_pdf and not pdf_ok, precisa_ofx and not ofx_ok,
            )
            if pdf_ok and ofx_ok:
                print("  ✓ Downloads confirmados via varredura de disco")
                return

        rows = _linhas_solicitacoes(driver)
        novas = rows[:max(len(rows) - n_linhas_antes, 2)]

        if primeira:
            print(f"  [sol] {len(rows)} linha(s) total, {len(novas)} nova(s)")
            for r in novas[:4]:
                print(f"    texto: {_texto_deep(driver, r)[:120]!r}")
            primeira = False

        for row in novas:
            txt = _texto_deep(driver, row).upper()
            if "CONCLU" not in txt:
                continue

            tipo = "PDF" if "PDF" in txt else ("OFX" if "OFX" in txt else "")

            if tipo == "PDF" and not pdf_ok:
                snap = _snapshot_downloads(download_dir)
                if _clicar_download_solicitacao(driver, row):
                    pdf_ok = _tentar_download_direto(snap, download_dir, output_dir,
                                                     nome, ".pdf", timeout=15)
                    if not pdf_ok:
                        print("  ⚠ Clicou ↓ PDF mas arquivo não apareceu")
            elif tipo == "OFX" and not ofx_ok:
                snap = _snapshot_downloads(download_dir)
                if _clicar_download_solicitacao(driver, row):
                    ofx_ok = _tentar_download_direto(snap, download_dir, output_dir,
                                                     nome, ".ofx", timeout=15)
                    if not ofx_ok:
                        print("  ⚠ Clicou ↓ OFX mas arquivo não apareceu")

        if pdf_ok and ofx_ok:
            continue
        falta = []
        if not pdf_ok: falta.append("PDF")
        if not ofx_ok: falta.append("OFX")
        print(f"  → Tentativa {tentativa} — aguardando: {', '.join(falta)}")
        time.sleep(5.0)


def _clicar_download_solicitacao(driver, row) -> bool:
    """Clica no botão de download (↓) de uma linha da tabela Solicitações."""
    for xpath in (
        ".//*[@aria-label='Baixar' or @aria-label='baixar' or @aria-label='Download']",
        ".//button[last()]",
        ".//a[last()]",
    ):
        try:
            btns = row.find_elements(By.XPATH, xpath)
            for btn in btns:
                try:
                    driver.execute_script("arguments[0].click();", btn)
                    time.sleep(1.5)
                    return True
                except Exception:
                    pass
        except Exception:
            pass
    return False


def _extrato_cc(driver, wait, empresa_nome: str, mm: str, output_dir: Path, download_dir: Path):
    """Extrato Conta Corrente: PDF + OFX.

    Tenta download imediato (12s). Se falhar, aguarda via aba Solicitações.
    """
    print(f"\n  [CC] {empresa_nome}")

    _fechar_popups(driver)
    _navegar_conta_corrente(driver)
    em_iframe = _aguardar_e_entrar_convivencia(driver)

    el_ext = wait.until(EC.element_to_be_clickable(
        (By.CSS_SELECTOR, "a[aria-label*='Extrato detalhado']")
    ))
    driver.execute_script("arguments[0].click();", el_ext)
    print("  → 'Extrato detalhado' clicado")
    time.sleep(1.5)

    _selecionar_mes_anterior(driver, wait)
    time.sleep(1.0)

    # Snapshot antes de solicitar
    snap = _snapshot_downloads(download_dir)
    n_sol_antes = len(_linhas_solicitacoes(driver))

    # PDF
    _clicar_btn_layout(driver, wait, "Salvar em PDF")
    print("  → 'Salvar em PDF' clicado")
    time.sleep(1.5)
    try:
        chk = driver.find_element(By.CSS_SELECTOR, "input[formcontrolname='lancamentos']")
        if not chk.is_selected():
            driver.execute_script("arguments[0].click();", chk)
    except NoSuchElementException:
        pass
    time.sleep(0.5)
    btn_salvar = wait.until(EC.element_to_be_clickable(
        (By.XPATH, "//span[contains(@class,'span-button-modal') and normalize-space(.)='Salvar']")
    ))
    driver.execute_script("arguments[0].click();", btn_salvar)
    print("  → PDF solicitado")
    time.sleep(2.0)

    # OFX
    _clicar_btn_layout(driver, wait, "Salvar em OFX")
    print("  → 'Salvar em OFX' clicado")
    time.sleep(1.5)
    btn_sim = wait.until(EC.element_to_be_clickable(
        (By.XPATH, "//span[contains(@class,'voxel-button-wrapper') and contains(normalize-space(.),'Sim, com saldo do dia')]")
    ))
    driver.execute_script("arguments[0].click();", btn_sim)
    print("  → OFX solicitado")
    time.sleep(2.0)

    nome = f"{mm} - EXTRATOS BANCÁRIOS CC - ITAU - {empresa_nome}"

    # Tenta download imediato
    pdf_ok = _tentar_download_direto(snap, download_dir, output_dir, nome, ".pdf", timeout=5)
    ofx_ok = _tentar_download_direto(snap, download_dir, output_dir, nome, ".ofx", timeout=5)

    # Fallback via Solicitações
    if not (pdf_ok and ofx_ok):
        _baixar_via_solicitacoes(
            driver, download_dir, output_dir, nome,
            n_linhas_antes=n_sol_antes,
            precisa_pdf=not pdf_ok,
            precisa_ofx=not ofx_ok,
            snap_antes=snap,
        )

    print(f"  ✓ CC concluído: {empresa_nome}")

    if em_iframe:
        try:
            driver.switch_to.default_content()
        except Exception:
            pass


def _snapshot_downloads(download_dir: Path) -> set:
    """Retorna conjunto de nomes de arquivos atualmente na pasta de downloads."""
    pastas = [download_dir, Path.home() / "Downloads"]
    nomes = set()
    for pasta in pastas:
        try:
            nomes |= {f.name for f in pasta.iterdir()}
        except Exception:
            pass
    return nomes


def _aguardar_novo_arquivo(snapshot_antes: set, download_dir: Path, output_dir: Path,
                           nome: str, timeout: int = 30):
    """Aguarda qualquer arquivo novo aparecer em downloads, salva como {nome}.pdf."""
    pastas = [download_dir, Path.home() / "Downloads"]
    prazo = time.time() + timeout
    while time.time() < prazo:
        for pasta in pastas:
            try:
                novos = [
                    f for f in pasta.iterdir()
                    if f.name not in snapshot_antes
                    and not f.name.endswith(".crdownload")
                    and not f.name.endswith(".tmp")
                ]
            except Exception:
                continue
            if not novos: continue
            arq = max(novos, key=lambda f: f.stat().st_mtime)
            destino = output_dir / f"{nome}.pdf"
            if destino.exists():
                destino.unlink()
            output_dir.mkdir(parents=True, exist_ok=True)
            shutil.move(str(arq), str(destino))
            print(f"  ✓ Salvo: {destino.name}")
            return
        time.sleep(0.8)
    print(f"  ✗ Download não chegou em {timeout}s")


def _extrato_aplicacoes(driver, wait, empresa_nome: str, mm: str, mes_ant: int, ano_ant: int,
                        output_dir: Path, download_dir: Path):
    """Aplicações Automáticas (opcional). Pula silenciosamente se não existir."""
    print(f"\n  [APLICAÇÕES] {empresa_nome}")

    def _sair():
        try:
            driver.switch_to.default_content()
        except Exception:
            pass

    _navegar_conta_corrente(driver)
    _aguardar_e_entrar_convivencia(driver)

    try:
        el = WebDriverWait(driver, 8).until(EC.element_to_be_clickable(
            (By.CSS_SELECTOR, "a[aria-label*='Aplicações Automáticas']")
        ))
    except TimeoutException:
        print("  ⚠ Sem 'Aplicações Automáticas' — pulando")
        _sair()
        return

    driver.execute_script("arguments[0].click();", el)
    print("  → 'Aplicações Automáticas' clicado")
    time.sleep(8.0)

    # Página de aplicações (sistema legado, frames)
    _sair()
    try:
        _encontrar_frame_com_texto(driver, "Posição Mensal", timeout=25)
        print(f"  → Frame de aplicações: {driver.current_url[:80]}")
    except TimeoutException:
        print("  ⚠ Página de Aplicações não carregou em 25s — pulando")
        _sair()
        return

    # 1) Posição Mensal Aplic Aut Mais
    #    (pode ser link, td ou span dependendo do cliente)
    #    tenta vários padrões
    clicou_aba = False
    for xpath in [
        "//a[normalize-space(text())='Posição Mensal Aplic Aut Mais']",
        "//td[normalize-space(text())='Posição Mensal Aplic Aut Mais']",
        "//span[normalize-space(text())='Posição Mensal Aplic Aut Mais']",
        "//li[normalize-space(text())='Posição Mensal Aplic Aut Mais']",
        "//*[normalize-space(text())='Posição Mensal Aplic Aut Mais']",
    ]:
        try:
            el = WebDriverWait(driver, 4).until(EC.element_to_be_clickable((By.XPATH, xpath)))
            driver.execute_script("arguments[0].click();", el)
            print(f"  → 'Posição Mensal Aplic Aut Mais' clicado ({xpath[:40]})")
            time.sleep(1.5)
            clicou_aba = True
            break
        except TimeoutException:
            pass

    if not clicou_aba:
        print("  ⚠ 'Posição Mensal Aplic Aut Mais' não encontrado — prosseguindo")

    # 2) Extrato consolidado
    clicou_radio = False
    for xpath in [
        "//label[normalize-space(text())='Extrato consolidado']",
        "//input[@id='TipoExtConsolidado']",
        "//td[normalize-space(text())='Extrato consolidado']",
        "//*[normalize-space(text())='Extrato consolidado']",
    ]:
        try:
            el = WebDriverWait(driver, 4).until(EC.element_to_be_clickable((By.XPATH, xpath)))
            driver.execute_script("arguments[0].click();", el)
            print(f"  → 'Extrato consolidado' clicado ({xpath[:40]})")
            time.sleep(0.8)
            clicou_radio = True
            break
        except TimeoutException:
            pass

    if not clicou_radio:
        print("  ⚠ 'Extrato consolidado' não encontrado — pulando")
        _sair()
        return

    # 3) Continuar
    clicou_cont = False
    for xpath in [
        "//a[@id='continuar']",
        "//a[normalize-space(text())='Continuar']",
        "//button[normalize-space(text())='Continuar']",
        "//input[@value='Continuar']",
        "//img[@alt='Continuar']",
        "//a[contains(normalize-space(.), 'Continuar')]",
    ]:
        try:
            el = WebDriverWait(driver, 4).until(EC.element_to_be_clickable((By.XPATH, xpath)))
            driver.execute_script("arguments[0].click();", el)
            print(f"  → 'Continuar' clicado ({xpath[:40]})")
            time.sleep(5.0)
            clicou_cont = True
            break
        except TimeoutException:
            pass

    if not clicou_cont:
        print("  ⚠ 'Continuar' não encontrado — pulando")
        _sair()
        return

    # 4) visualizar do mês anterior
    mes_nome = _MESES_PT[mes_ant]
    print(f"  → Buscando visualizar de {mes_nome}/{ano_ant}...")

    # Aguarda links 'visualizar'
    links_vis = []
    for xpath_v in [
        "//a[@class='lnkpadrao01' and contains(normalize-space(.), 'visualizar')]",
        "//a[normalize-space(text())='visualizar']",
        "//a[normalize-space(.)='visualizar']",
        "//a[contains(normalize-space(.), 'visualizar')]",
    ]:
        try:
            WebDriverWait(driver, 15).until(
                EC.presence_of_element_located((By.XPATH, xpath_v))
            )
            links_vis = driver.find_elements(By.XPATH, xpath_v)
            if links_vis:
                print(f"  → {len(links_vis)} link(s) 'visualizar' encontrado(s)")
                break
        except TimeoutException:
            pass

    if not links_vis:
        print("  ⚠ Links 'visualizar' não apareceram — pulando")
        _sair()
        return

    # 2º link = mês anterior (1º = mês atual)
    link_mes = links_vis[1] if len(links_vis) >= 2 else links_vis[0]

    # Snapshot antes de clicar
    snap = _snapshot_downloads(download_dir)

    # Clica — pode abrir nova janela com o PDF
    janela_principal = driver.current_window_handle
    handles_antes = set(driver.window_handles)

    # Clique
    try:
        link_mes.click()
    except Exception:
        driver.execute_script("arguments[0].click();", link_mes)
    print(f"  → 'visualizar' #{1 if len(links_vis) >= 2 else 0} ({mes_nome}) clicado")

    # Aguarda download
    print("  → Aguardando download...")
    time.sleep(3.0)

    # Fecha janela nova, se abriu
    novas = set(driver.window_handles) - handles_antes
    if novas:
        nova_janela = novas.pop()
        try:
            driver.switch_to.window(nova_janela)
            time.sleep(1.5)
            if nova_janela in driver.window_handles:
                driver.close()
            driver.switch_to.window(janela_principal)
        except Exception:
            try:
                driver.switch_to.window(janela_principal)
            except Exception:
                pass

    # Renomeia
    nome_inv = f"{mm} - EXTRATO INVESTIMENTO - ITAU - {empresa_nome}"
    _aguardar_novo_arquivo(snap, download_dir, output_dir, nome_inv, timeout=30)
    print(f"  ✓ Aplicações concluído: {empresa_nome}")
    _sair()


def extrato_gravado(
    driver: webdriver.Chrome,
    empresa_nome: str,
    mm: str,
    output_dir: Path,
    download_dir: Path,
):
    """
    Executa CC + Aplicações para empresa já logada no Itaú Empresas.
    mm: mês de referência ('05', '12', etc.) — use _mes_anterior()[0] no main.
    """
    wait = WebDriverWait(driver, 20)
    output_dir.mkdir(parents=True, exist_ok=True)
    _, mes_ant, ano_ant = _mes_anterior()

    # Home
    print("  → Aguardando home do Itaú carregar...")
    _aguardar_home(driver)

    # Conta corrente
    _clicar_conta_corrente(driver, wait)
    _extrato_cc(driver, wait, empresa_nome, mm, output_dir, download_dir)

    # Volta ao top-level antes de Aplicações
    try:
        driver.switch_to.default_content()
    except Exception:
        pass

    # Aplicações
    _clicar_conta_corrente(driver, wait)
    _extrato_aplicacoes(driver, wait, empresa_nome, mm, mes_ant, ano_ant, output_dir, download_dir)
