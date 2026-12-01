"""
Automação de login no Santander Net Empresa (PJ).

Etapa 1 — Home /empresas:
    Shadow DOM: preenche Agência + Conta → clica seta →

Etapa 2 — Tela de login (JSF PrimeFaces):
    Selenium direto: preenche Usuário + Senha → clica Entrar
    (sem CAPTCHA, sem teclado virtual obrigatório)
"""

import os
import time
import base64

from dotenv import load_dotenv
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import TimeoutException, NoSuchElementException, StaleElementReferenceException

load_dotenv()

SANTANDER_URL = os.getenv("SANTANDER_URL", "https://www.santander.com.br/empresas")
# Login novo (o botão "Acesse sua conta > Empresas" da home leva para cá — visto em 01/12/2026)
SANTANDER_IBE_URL = os.getenv("SANTANDER_IBE_URL", "https://pj.santandernetibe.com.br/ibeweb/")
TIMEOUT = 20
ESPERA_CHAVE = 15


# ── Driver ────────────────────────────────────────────────────────────

def criar_driver(headless: bool = False, download_dir: str | None = None) -> webdriver.Chrome:
    opcoes = Options()
    if headless:
        opcoes.add_argument("--headless=new")
    opcoes.add_argument("--no-sandbox")
    opcoes.add_argument("--disable-dev-shm-usage")
    opcoes.add_argument("--disable-blink-features=AutomationControlled")
    opcoes.add_experimental_option("excludeSwitches", ["enable-automation"])
    opcoes.add_experimental_option("useAutomationExtension", False)
    opcoes.add_argument("--window-size=1366,768")
    opcoes.add_argument("--start-maximized")

    # Configura pasta de download — sem diálogo "Salvar como"
    if download_dir:
        from pathlib import Path
        Path(download_dir).mkdir(parents=True, exist_ok=True)
        prefs = {
            "download.default_directory":     str(download_dir),
            "download.prompt_for_download":   False,
            "download.directory_upgrade":     True,
            "plugins.always_open_pdf_externally": True,
            "profile.default_content_setting_values.automatic_downloads": 1,
        }
        opcoes.add_experimental_option("prefs", prefs)

    # Selenium 4.6+ gerencia o ChromeDriver automaticamente — sem webdriver_manager
    driver = webdriver.Chrome(options=opcoes)
    driver.execute_script(
        "Object.defineProperty(navigator, 'webdriver', {get: () => undefined})"
    )
    return driver


def screenshot_base64(driver: webdriver.Chrome) -> str:
    png = driver.get_screenshot_as_png()
    return base64.b64encode(png).decode("utf-8")


# ── Empresa ───────────────────────────────────────────────────────────

class EmpresaSantander:
    """Dados de acesso Santander lidos da planilha (colunas I–M)."""

    def __init__(self, nome: str, usuario: str, senha: str, agencia: str, conta: str):
        self.nome    = nome
        self.usuario = usuario
        self.senha   = senha
        self.agencia = agencia
        self.conta   = conta   # C.C.

    def __repr__(self):
        return (
            f"EmpresaSantander(nome={self.nome!r}, "
            f"ag={self.agencia!r}, conta={self.conta!r})"
        )


# ── Helper Shadow DOM ─────────────────────────────────────────────────

def _preencher_angular(driver, campo, valor: str):
    """
    Preenche campo Angular (Shadow DOM) usando setter nativo + eventos,
    necessário para o formulário reativo reconhecer o valor digitado.
    """
    driver.execute_script(
        """
        var el  = arguments[0];
        var val = arguments[1];
        var setter = Object.getOwnPropertyDescriptor(
            window.HTMLInputElement.prototype, 'value').set;
        setter.call(el, val);
        el.dispatchEvent(new Event('input',  {bubbles: true}));
        el.dispatchEvent(new Event('change', {bubbles: true}));
        """,
        campo, valor,
    )
    time.sleep(0.3)


# ── Sessão ────────────────────────────────────────────────────────────

class SantanderSession:
    """
    Gerencia o login completo no Santander Empresas PJ:
      - Etapa 1: Agência + Conta no Shadow DOM da home
      - Etapa 2: Usuário + Senha na tela JSF
    """

    # Etapa 1 — Shadow DOM
    SHADOW_HOST = "wpc-mfe-home-header-element"
    SEL_AG      = 'input[formcontrolname="ag"]'
    SEL_CONTA   = 'input[formcontrolname="acc"]'
    SEL_BOTAO   = "button.login-icon"

    # Etapa 2 — Tela JSF (IDs com colon → usar By.ID)
    ID_USUARIO  = "formGeral:usuario"
    ID_SENHA    = "formGeral:senhaAcesso"
    ID_ENTRAR   = "btnLogin"             # input[type=button] onclick=onEnviar()
    ID_ENTRAR2  = "formGeral:btnEntrar"  # button JSF — fallback

    # Etapa 1 no site novo (01/12/2026): tela JSF do Internet Banking
    ID_AGENCIA_IBE = "formGeral:agencia"
    ID_CONTA_IBE   = "formGeral:conta"
    # Etapa 2 no site novo: dentro do iframe#iframe-element (tela Keycloak)
    ID_USUARIO_IBE = "username-valor-aberto"
    ID_SENHA_IBE   = "password-valor-aberto"
    ID_ACESSAR_IBE = "btn-acesso"

    def __init__(self, driver: webdriver.Chrome):
        self.driver = driver
        self.wait   = WebDriverWait(driver, TIMEOUT)

    # ── Etapa 1 ───────────────────────────────────────────────────────

    def _shadow_root(self):
        host = self.wait.until(
            EC.presence_of_element_located((By.CSS_SELECTOR, self.SHADOW_HOST))
        )
        return host.shadow_root  # Selenium 4+

    def abrir_site(self):
        print(f"  → Abrindo {SANTANDER_URL}")
        self.driver.get(SANTANDER_URL)
        time.sleep(3)

    def _aceitar_cookies(self):
        """Fecha o aviso de cookies ("Aceito"), que fica por cima dos campos."""
        try:
            for b in self.driver.find_elements(By.CSS_SELECTOR, 'button[data-testid="button"], button'):
                if b.text.strip().lower() == "aceito" and b.is_displayed():
                    self.driver.execute_script("arguments[0].click();", b)
                    print("  → Aviso de cookies fechado (Aceito)")
                    time.sleep(1)
                    return
        except Exception:
            pass

    def _preencher_agencia_conta_ibe(self, agencia: str, conta: str) -> bool:
        """Site novo (visto em 01/12/2026): a home não tem mais os campos; o login começa em
        pj.santandernetibe.com.br/ibeweb (tela JSF com Agência, Conta e Entrar)."""
        try:
            print(f"  → Abrindo {SANTANDER_IBE_URL}")
            self.driver.get(SANTANDER_IBE_URL)
            # /ibeweb/ redireciona para .../pages/login/login.xhtml: espera a página assentar,
            # senão o campo some no meio da digitação ("stale element")
            WebDriverWait(self.driver, TIMEOUT).until(lambda d: "login.xhtml" in d.current_url.lower())
            WebDriverWait(self.driver, TIMEOUT).until(
                lambda d: d.execute_script("return document.readyState") == "complete")
            self.wait.until(EC.element_to_be_clickable((By.ID, self.ID_AGENCIA_IBE)))
            time.sleep(2.0)
            self._aceitar_cookies()
            for tentativa in range(3):
                try:
                    campo_ag = self.wait.until(EC.element_to_be_clickable((By.ID, self.ID_AGENCIA_IBE)))
                    campo_ag.clear()
                    campo_ag.send_keys(agencia)
                    time.sleep(0.3)
                    campo_ct = self.wait.until(EC.element_to_be_clickable((By.ID, self.ID_CONTA_IBE)))
                    campo_ct.clear()
                    campo_ct.send_keys(conta)
                    time.sleep(0.5)
                    break
                except StaleElementReferenceException:
                    time.sleep(1.5)  # a página se redesenhou: pega os campos de novo
            else:
                raise TimeoutException("os campos de agência/conta se redesenharam 3 vezes")
            print(f"  → Agência: {agencia}")
            print(f"  → Conta: {conta}")
            print("  → Clicando Entrar (agência/conta)")
            self.wait.until(EC.element_to_be_clickable((By.ID, self.ID_ENTRAR2))).click()
            time.sleep(3)  # aguarda carregar a tela de usuário/senha
            return True
        except Exception as e:
            print(f"  ✗ Falha Ag/Conta: {str(e).splitlines()[0] if str(e) else e.__class__.__name__}")
            return False

    def _preencher_agencia_conta(self, agencia: str, conta: str) -> bool:
        # Site antigo (campos na home, dentro do Shadow DOM). Se a home não tiver mais esses
        # campos, usa a tela nova do Internet Banking.
        try:
            WebDriverWait(self.driver, 6).until(
                EC.presence_of_element_located((By.CSS_SELECTOR, self.SHADOW_HOST)))
        except TimeoutException:
            print("  → A home do Santander não tem mais os campos de agência/conta — usando a tela nova do Internet Banking")
            return self._preencher_agencia_conta_ibe(agencia, conta)
        try:
            sr = self._shadow_root()

            ag = sr.find_element(By.CSS_SELECTOR, self.SEL_AG)
            print(f"  → Agência: {agencia}")
            _preencher_angular(self.driver, ag, agencia)

            ct = sr.find_element(By.CSS_SELECTOR, self.SEL_CONTA)
            print(f"  → Conta: {conta}")
            _preencher_angular(self.driver, ct, conta)

            time.sleep(0.5)
            print("  → Clicando seta →")
            sr.find_element(By.CSS_SELECTOR, self.SEL_BOTAO).click()
            time.sleep(3)  # aguarda carregar a tela de login JSF
            return True

        except Exception as e:
            print(f"  ✗ Falha Ag/Conta: {e}")
            return False

    # ── Etapa 2 ───────────────────────────────────────────────────────

    def _esperar_chave_servidor(self, timeout: int = ESPERA_CHAVE) -> bool:
        """
        Espera o campo escondido 'chaveServer' ser preenchido pelo banco.
        É a chave usada para proteger a senha; se o Entrar for clicado antes
        dela chegar, o banco responde "Não foi possível realizar a transação".
        """
        try:
            WebDriverWait(self.driver, timeout).until(
                lambda d: d.execute_script(
                    "var e = document.getElementById('formGeral:chaveServer');return !!(e && e.value);"
                )
            )
            print("  → chave de segurança do banco recebida")
            return True
        except TimeoutException:
            print(f"  ⚠ chave de segurança do banco não chegou em {timeout}s — seguindo assim mesmo")
            return False

    def _preencher_usuario_senha_ibe(self, usuario: str, senha: str) -> bool:
        """Tela nova (01/12/2026): .../ang-ibe-login-v2/ — Usuário, Senha e "Acessar Conta" ficam
        dentro do iframe#iframe-element."""
        d = self.driver
        try:
            frame = self.wait.until(EC.presence_of_element_located((By.ID, "iframe-element")))
            d.switch_to.frame(frame)
            # IDs da tela (Keycloak) vistos em 01/12/2026. Atenção: há um campo de senha ESCONDIDO
            # (preventAutoFill) antes do verdadeiro — por isso sempre pelo id.
            campo_usuario = self.wait.until(EC.element_to_be_clickable((By.ID, self.ID_USUARIO_IBE)))
            time.sleep(1.5)
            print(f"  → Usuário: {usuario}")
            campo_usuario.click()
            campo_usuario.clear()
            campo_usuario.send_keys(usuario)
            time.sleep(0.5)
            campo_senha = self.wait.until(EC.element_to_be_clickable((By.ID, self.ID_SENHA_IBE)))
            print("  → Senha: ***")
            campo_senha.click()
            campo_senha.clear()
            campo_senha.send_keys(senha)
            time.sleep(0.8)
            botao = self.wait.until(EC.element_to_be_clickable((By.ID, self.ID_ACESSAR_IBE)))
            print("  → Clicando Acessar Conta")
            botao.click()
            d.switch_to.default_content()
            time.sleep(4)
            return True
        except (TimeoutException, NoSuchElementException) as e:
            try:
                d.switch_to.default_content()
            except Exception:
                pass
            print(f"  ✗ Falha usuário/senha (tela nova): {str(e).splitlines()[0] if str(e) else e.__class__.__name__}")
            self._guardar_tela("usuario_senha_tela_nova")
            return False

    def _preencher_usuario_senha(self, usuario: str, senha: str) -> bool:
        """
        Preenche Usuário e Senha na tela JSF.
        Aguarda a página carregar completamente antes de interagir.
        """
        # Tela nova (01/12/2026): os campos ficam num iframe da página ang-ibe-login-v2
        try:
            WebDriverWait(self.driver, 10).until(
                lambda d: "ang-ibe-login" in d.current_url.lower() or d.find_elements(By.ID, self.ID_USUARIO))
        except TimeoutException:
            pass
        if "ang-ibe-login" in self.driver.current_url.lower():
            return self._preencher_usuario_senha_ibe(usuario, senha)
        try:
            # Aguarda o campo usuário estar clicável e a página estabilizar
            campo_usuario = self.wait.until(
                EC.element_to_be_clickable((By.ID, self.ID_USUARIO))
            )
            time.sleep(1.5)  # aguarda carregamento completo dos handlers JS

            print(f"  → Usuário: {usuario}")
            campo_usuario.clear()
            campo_usuario.send_keys(usuario)
            time.sleep(0.5)

            chave_ok = self._esperar_chave_servidor()

            print("  → Senha: ***")
            campo_senha = self.driver.find_element(By.ID, self.ID_SENHA)
            campo_senha.clear()
            campo_senha.send_keys(senha)
            time.sleep(0.5)

            if not chave_ok:
                self._esperar_chave_servidor(3)

            print("  → Clicando Entrar")
            try:
                self.driver.find_element(By.ID, self.ID_ENTRAR).click()
            except NoSuchElementException:
                self.driver.find_element(By.ID, self.ID_ENTRAR2).click()
            time.sleep(3)

            return True

        except (TimeoutException, NoSuchElementException) as e:
            print(f"  ✗ Falha usuário/senha: {str(e).splitlines()[0] if str(e) else e.__class__.__name__}")
            self._guardar_tela("usuario_senha")
            return False

    def _guardar_tela(self, motivo: str) -> None:
        """Guarda print, endereço e a lista de campos da tela (sem valores) para diagnóstico."""
        try:
            import sys, json
            from datetime import datetime
            from pathlib import Path
            base = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path.cwd()
            pasta = base / "diagnostico_santander"
            pasta.mkdir(parents=True, exist_ok=True)
            nome = f"{datetime.now():%Y%m%d_%H%M%S}_{motivo}"
            self.driver.get_screenshot_as_file(str(pasta / f"{nome}.png"))
            campos = self.driver.execute_script("""
                var out = [];
                function busca(root, onde) {
                  root.querySelectorAll('*').forEach(function (e) {
                    if (e.shadowRoot) busca(e.shadowRoot, onde + e.tagName.toLowerCase() + ' >> ');
                    if (['INPUT','BUTTON','SELECT','IFRAME','A'].indexOf(e.tagName) >= 0)
                      out.push({onde: onde, tag: e.tagName, id: e.id, name: e.getAttribute('name'),
                                type: e.type, fc: e.getAttribute('formcontrolname'), ph: e.getAttribute('placeholder'),
                                aria: e.getAttribute('aria-label'), src: e.getAttribute('src'),
                                txt: (e.innerText || '').trim().slice(0, 40)});
                  });
                }
                busca(document, '');
                document.querySelectorAll('iframe').forEach(function (f, i) {
                  try { if (f.contentDocument) busca(f.contentDocument, 'iframe#' + (f.id || i) + ' >> '); }
                  catch (e) { out.push({onde: 'iframe#' + (f.id || i), tag: 'IFRAME-BLOQUEADO', src: f.src}); }
                });
                return out;""")
            (pasta / f"{nome}.json").write_text(
                json.dumps({"url": self.driver.current_url, "titulo": self.driver.title, "campos": campos},
                           ensure_ascii=False, indent=1), encoding="utf-8")
            print(f"    (foto e campos da tela salvos em diagnostico_santander\\{nome}.*)")
        except Exception:
            pass

    # ── Login completo ────────────────────────────────────────────────

    def login_completo(self, empresa: EmpresaSantander) -> bool:
        """
        Executa as duas etapas e retorna True se chegou na home bancária.
        """
        try:
            # Etapa 1
            self.abrir_site()
            if not self._preencher_agencia_conta(empresa.agencia, empresa.conta):
                return False

            # Etapa 2
            if not self._preencher_usuario_senha(empresa.usuario, empresa.senha):
                return False

            # Verifica se logou (URL ou elemento pós-login)
            logado = self._verificar_login()
            if logado:
                print(f"  ✓ Login confirmado: {empresa.nome}")
            else:
                print(f"  ✗ Login não confirmado: {empresa.nome}")
            return logado

        except TimeoutException as e:
            print(f"  ✗ Timeout {empresa.nome}: {e}")
            return False

    def _verificar_login(self) -> bool:
        """
        Verifica se o login foi bem-sucedido aguardando a URL mudar
        ou um elemento da home bancária aparecer.
        """
        try:
            # Aguarda a URL sair da tela de login
            # 30 s: no site novo, depois do "Acessar Conta" o banco passa por .../ang-ibe-login-v2/retorno
            WebDriverWait(self.driver, 30).until(
                lambda d: "login" not in d.current_url.lower()
                          and "empresas" not in d.current_url.lower()
            )
            return True
        except TimeoutException:
            # Verifica se há mensagem de erro na tela
            try:
                erro = self.driver.find_element(
                    By.CSS_SELECTOR, ".ui-messages-error, .msg-erro, #msgErro"
                )
                print(f"  ✗ Mensagem de erro: {erro.text}")
            except NoSuchElementException:
                pass
            self._guardar_tela("login_nao_confirmado")
            return False

    def logout(self):
        """Volta para a home para a próxima empresa."""
        try:
            self.driver.get(SANTANDER_URL)
            time.sleep(1)
        except Exception:
            pass
