"""
Login Bradesco Net Empresa PJ.

Fluxo:
  1. Abre https://www.ne12.bradesconetempresa.b.br/ibpjlogin/login.jsf
  2. Seleciona radio "Usuário e Senha" (rdoTipoAcesso02)
  3. Preenche usuário  (identificationForm:txtUsuario)
  4. Preenche senha    (identificationForm:txtSenha)
  5. Clica Avançar    (identificationForm:botaoAvancar)
  6. Se o reCAPTCHA ("Não sou um robô") aparecer, o robô NÃO resolve sozinho:
     avisa por notificação (com o nome da empresa) e espera uma pessoa fazer o login no Chrome
  7. Confirma login pela mudança de URL

Reconstruído em 30/11/2026 a partir do bradesco.exe (o código-fonte original não existia mais).
As funções criar_driver, verificar_sessao_encerrada, _verificar_login e logout têm o mesmo
bytecode do original. Mudou: saiu a resolução automática do reCAPTCHA (Claude Vision) e entrou
_aguardar_pessoa_no_recaptcha.
"""

import os
import time
from pathlib import Path
from dotenv import load_dotenv
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import TimeoutException, NoSuchElementException, StaleElementReferenceException

from sheets_reader import Empresa
from notificacao import notificar_login

load_dotenv()

BRADESCO_URL = os.getenv("BRADESCO_URL", "https://www.ne12.bradesconetempresa.b.br/ibpjlogin/login.jsf")
TIMEOUT = 25

# Quanto tempo o robô espera uma pessoa fazer o login quando o reCAPTCHA aparece
ESPERA_PESSOA_RECAPTCHA = 300  # segundos (5 min)


def criar_driver(headless: bool = False, download_dir: str | None = None) -> webdriver.Chrome:
    opcoes = Options()
    if headless:
        opcoes.add_argument("--headless=new")
    opcoes.add_argument("--no-sandbox")
    opcoes.add_argument("--disable-dev-shm-usage")
    opcoes.add_argument("--disable-blink-features=AutomationControlled")
    opcoes.add_experimental_option("excludeSwitches", ["enable-automation"])
    opcoes.add_experimental_option("useAutomationExtension", False)
    opcoes.add_experimental_option("detach", True)
    opcoes.add_argument("--window-size=1366,768")
    opcoes.add_argument("--start-maximized")

    if download_dir:
        Path(download_dir).mkdir(parents=True, exist_ok=True)
        prefs = {
            "download.default_directory": str(download_dir),
            "download.prompt_for_download": False,
            "download.directory_upgrade": True,
            "plugins.always_open_pdf_externally": True,
            "profile.default_content_setting_values.automatic_downloads": 1,
        }
    else:
        prefs = {
            "download.prompt_for_download": False,
            "download.directory_upgrade": True,
            "plugins.always_open_pdf_externally": True,
            "profile.default_content_setting_values.automatic_downloads": 1,
        }
    opcoes.add_experimental_option("prefs", prefs)

    driver = webdriver.Chrome(options=opcoes)
    driver.execute_script(
        "Object.defineProperty(navigator, 'webdriver', {get: () => undefined})"
    )
    return driver


def verificar_sessao_encerrada(driver: webdriver.Chrome) -> bool:
    """
Retorna True se o modal 'Sessão encerrada' estiver visível.
Fecha o modal clicando em btnFecharModal antes de retornar.
"""
    try:
        modal = driver.find_element(By.ID, "modalLogin")
        if modal.is_displayed():
            print("  ⚠  Modal 'Sessão encerrada' detectado — fechando")
            try:
                driver.find_element(By.ID, "btnFecharModal").click()
                time.sleep(1.0)
            except Exception:
                pass
            return True
    except NoSuchElementException:
        pass
    return False


# ---------------------------------------------------------------------------
# reCAPTCHA: quem resolve é uma pessoa (pedido de 30/11/2026)
# ---------------------------------------------------------------------------
SEL_RECAPTCHA = 'iframe[src*="recaptcha"][src*="anchor"]'


SEL_MENU_LOGADO = "a.topmenu_S"  # o mesmo que _verificar_login usa para confirmar o login


def _logado(driver: webdriver.Chrome) -> bool:
    """Login concluído = o menu principal do Net Empresa apareceu (só a mudança de URL não basta:
    teste real de 01/12/2026 — a URL sai de login.jsf antes do reCAPTCHA)."""
    try:
        return bool(driver.find_elements(By.CSS_SELECTOR, SEL_MENU_LOGADO))
    except Exception:
        return False


def _tem_recaptcha(driver: webdriver.Chrome) -> bool:
    """Como o robô original: basta o iframe do reCAPTCHA EXISTIR na página (ele nem sempre conta
    como "visível" para o Selenium)."""
    try:
        if driver.find_elements(By.CSS_SELECTOR, SEL_RECAPTCHA):
            return True
        for frame in driver.find_elements(By.CSS_SELECTOR, "iframe, frame"):
            try:
                driver.switch_to.frame(frame)
                achou = bool(driver.find_elements(By.CSS_SELECTOR, SEL_RECAPTCHA))
            finally:
                driver.switch_to.default_content()
            if achou:
                return True
        return False
    except Exception:
        try:
            driver.switch_to.default_content()
        except Exception:
            pass
        return False


def _acesso_bloqueado(driver: webdriver.Chrome) -> bool:
    """Aviso do Bradesco "Por segurança, seu acesso foi bloqueado" (teste real de 01/12/2026)."""
    try:
        texto = driver.find_element(By.TAG_NAME, "body").text.lower()
        return "acesso foi bloqueado" in texto or "acesso bloqueado" in texto
    except Exception:
        return False


def _guardar_tela(driver: webdriver.Chrome, empresa: Empresa, motivo: str) -> None:
    """Guarda print e endereço da página quando o login fica num estado inesperado."""
    try:
        import sys
        from datetime import datetime
        base = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path.cwd()
        pasta = base / "diagnostico_bradesco"
        pasta.mkdir(parents=True, exist_ok=True)
        nome = "".join(c if c.isalnum() else "_" for c in empresa.nome)[:40]
        arq = pasta / f"{datetime.now():%Y%m%d_%H%M%S}_{nome}_{motivo}.png"
        driver.get_screenshot_as_file(str(arq))
        print(f"    (foto da tela salva: {arq.name} | página: {driver.current_url[:120]})")
    except Exception:
        pass


def _recaptcha_marcado(driver: webdriver.Chrome) -> bool:
    """O Google preenche o campo g-recaptcha-response quando a pessoa passa no "Não sou um robô"."""
    try:
        return bool(driver.execute_script(
            "var c = document.querySelectorAll('textarea[name=\"g-recaptcha-response\"]');"
            "for (var i = 0; i < c.length; i++) { if (c[i].value) return true; } return false;"))
    except Exception:
        return False


def _trazer_chrome_para_frente(driver: webdriver.Chrome) -> None:
    try:
        driver.switch_to.window(driver.current_window_handle)
        driver.minimize_window()
        driver.maximize_window()
    except Exception:
        pass


def _aguardar_pessoa_no_recaptcha(driver: webdriver.Chrome, wait: WebDriverWait, empresa: Empresa) -> str:
    """
Depois do Avançar. Retorna:
  "ok"      — passou do login (sem reCAPTCHA, ou a pessoa fez o login)
  "sem_pessoa" — o reCAPTCHA apareceu e ninguém fez o login no tempo de espera
  "falhou"  — não apareceu nem o reCAPTCHA nem a página seguinte
O robô não clica no "Não sou um robô" nem resolve as imagens.
"""
    try:
        WebDriverWait(driver, TIMEOUT).until(lambda d: _logado(d) or _tem_recaptcha(d) or _acesso_bloqueado(d))
    except TimeoutException:
        print("  ✗ Depois do Avançar não apareceu nem o reCAPTCHA nem o menu do banco")
        _guardar_tela(driver, empresa, "sem_recaptcha_nem_menu")
        return "falhou"
    if _logado(driver):
        return "ok"
    if _acesso_bloqueado(driver):
        print("  ✗ Senha de acesso bloqueada: o Bradesco bloqueou o acesso (falar com o gerente) — nada de novas tentativas")
        _guardar_tela(driver, empresa, "acesso_bloqueado")
        return "bloqueado"

    minutos = ESPERA_PESSOA_RECAPTCHA // 60
    print(f"  ⚠  reCAPTCHA na tela — aguardando uma pessoa fazer o login no Chrome (até {minutos} min)")
    notificar_login("BRADESCO", empresa.nome,
                    f"Marque 'Não sou um robô' no Chrome e conclua o login. "
                    f"O robô espera até {minutos} min e depois continua sozinho.")
    _trazer_chrome_para_frente(driver)

    limite = time.time() + ESPERA_PESSOA_RECAPTCHA
    clicou_avancar = False
    while time.time() < limite:
        if _logado(driver):
            print("  ✓ Login feito pela pessoa")
            return "ok"
        if _recaptcha_marcado(driver) and not clicou_avancar:
            # O Bradesco costuma seguir sozinho; se em 3 s não seguiu, o robô aperta o Avançar
            time.sleep(3.0)
            if _logado(driver):
                print("  ✓ Login feito pela pessoa")
                return "ok"
            try:
                botao = driver.find_element(By.ID, "identificationForm:botaoAvancar")
                if botao.is_displayed():
                    driver.execute_script("arguments[0].click();", botao)
                    print("  → \"Não sou um robô\" marcado — Avançar clicado")
            except Exception:
                pass
            clicou_avancar = True
        time.sleep(1.0)

    if _logado(driver):
        return "ok"
    print(f"  ✗ reCAPTCHA: ninguém fez o login em {minutos} min — empresa pulada")
    _guardar_tela(driver, empresa, "sem_pessoa")
    return "sem_pessoa"


class BradescoSession:

    def __init__(self, driver: webdriver.Chrome):
        self.driver = driver
        self.wait = WebDriverWait(driver, TIMEOUT)

    def login_completo(self, empresa: Empresa, _tentativa: int = 1, _captcha_retry: int = 0) -> bool:
        try:
            print(f"  → Abrindo {BRADESCO_URL}" + (f" (tentativa {_tentativa})" if _tentativa > 1 else ""))
            self.driver.get(BRADESCO_URL)
            time.sleep(3.0)

            radio = self.wait.until(
                EC.presence_of_element_located((By.ID, "rdoTipoAcesso02"))
            )
            if not radio.is_selected():
                self.driver.execute_script("arguments[0].click();", radio)
                print("  → Tipo acesso: Usuário e Senha")
                time.sleep(1.0)

            campo_user = self.wait.until(
                EC.element_to_be_clickable(
                    (By.ID, "identificationForm:txtUsuario")
                )
            )
            campo_user.clear()
            campo_user.send_keys(empresa.usuario)
            print(f"  → Usuário: {empresa.usuario}")
            time.sleep(0.3)

            campo_senha = self.driver.find_element(
                By.ID, "identificationForm:txtSenha"
            )
            campo_senha.clear()
            campo_senha.send_keys(empresa.senha)
            print("  → Senha: ***")
            time.sleep(0.3)

            try:
                chk = self.driver.find_element(By.ID, "chkRepetir")
                if not chk.is_selected():
                    self.driver.execute_script("arguments[0].click();", chk)
                    print("  → Lembrar acesso marcado")
                    time.sleep(0.5)
            except NoSuchElementException:
                pass

            avancar = self.wait.until(
                EC.element_to_be_clickable(
                    (By.ID, "identificationForm:botaoAvancar")
                )
            )
            self.driver.execute_script("arguments[0].click();", avancar)
            print("  → Avançar clicado")
            time.sleep(3.0)

            if verificar_sessao_encerrada(self.driver):
                if _tentativa < 2:
                    print("  → Retentando login após sessão encerrada...")
                    time.sleep(2.0)
                    return self.login_completo(empresa, _tentativa=2, _captcha_retry=_captcha_retry)
                print(f"  ✗ Sessão encerrada persistente: {empresa.nome}")
                return False

            situacao = _aguardar_pessoa_no_recaptcha(self.driver, self.wait, empresa)
            if situacao != "ok":
                # Não recomeça o login: várias tentativas seguidas sem concluir fazem o Bradesco
                # BLOQUEAR o acesso da empresa (aconteceu no teste real de 01/12/2026).
                # A empresa fica como erro de login e é rodada de novo à mão.
                if situacao == "falhou":
                    print(f"  ✗ Login não confirmado: {empresa.nome} (sem novas tentativas, para não bloquear o acesso)")
                return False
            time.sleep(0.5)

            if verificar_sessao_encerrada(self.driver):
                print(f"  ✗ Sessão encerrada após reCAPTCHA: {empresa.nome}")
                return False

            logado = self._verificar_login()
            if logado:
                print(f"  ✓ Login confirmado: {empresa.nome}")
            else:
                print(f"  ✗ Login não confirmado: {empresa.nome}")
            return logado

        except (TimeoutException, NoSuchElementException) as e:
            print(f"  ✗ Falha no login ({empresa.nome}): {e}")
            return False

    def _verificar_login(self) -> bool:
        """Confirma login: URL sai da página de login e menu principal aparece."""
        try:
            WebDriverWait(self.driver, 15).until(
                lambda d: "login.jsf" not in d.current_url.lower()
            )
            WebDriverWait(self.driver, 15).until(
                EC.presence_of_element_located((By.CSS_SELECTOR, "a.topmenu_S"))
            )
            return True
        except TimeoutException:
            try:
                erro = self.driver.find_element(
                    By.CSS_SELECTOR,
                    ".frmMsgErro, .msgErro, #msgErro, .alert-error"
                )
                if erro.is_displayed():
                    print(f"  ✗ Erro: {erro.text.strip()[:80]}")
            except NoSuchElementException:
                pass
            return False

    def logout(self):
        try:
            botao = self.driver.find_element(By.PARTIAL_LINK_TEXT, "Sair")
            botao.click()
            time.sleep(1)
        except Exception:
            pass
        try:
            self.driver.get(BRADESCO_URL)
            time.sleep(1)
        except Exception:
            pass
