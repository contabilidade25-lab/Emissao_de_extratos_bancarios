"""
Login no Itaú Empresas (código do operador + teclado virtual).

Na máquina da Samea usa Chrome com --remote-debugging-port para evitar iToken.
Nas demais máquinas usa webdriver.Chrome() normal.
"""

import os
import socket
import time
import subprocess
from pathlib import Path

from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait, Select
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import TimeoutException, NoSuchElementException

ITAU_URL   = "https://www.itau.com.br/empresas"
TIMEOUT    = 30
DEBUG_PORT = 9222

_USUARIO_WINDOWS  = os.environ.get("USERNAME", "").upper()
_USER_DATA_CHROME = os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\User Data")

_CHROME_PATHS = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
]


# ── Helpers do Chrome ─────────────────────────────────────────────────────────

def _porta_aberta(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(1)
        return s.connect_ex(("127.0.0.1", port)) == 0


def _detectar_chrome() -> str:
    for p in _CHROME_PATHS:
        if Path(p).exists():
            return p
    raise FileNotFoundError("Chrome não encontrado na máquina.")


def _matar_chrome():
    subprocess.run(["taskkill", "/F", "/IM", "chrome.exe"], capture_output=True)
    time.sleep(2.5)


def _limpar_sessao(profile: str = "Default"):
    root = Path(_USER_DATA_CHROME)
    for lock in ("SingletonLock", "SingletonCookie", "SingletonSocket"):
        f = root / lock
        if f.exists():
            try:
                f.unlink()
            except PermissionError:
                pass
    d = root / profile
    for nome in ("Last Session", "Last Tabs", "Current Session", "Current Tabs"):
        f = d / nome
        if f.exists():
            try:
                f.unlink()
            except PermissionError:
                pass


def _criar_driver_samea(download_dir: str | None, profile: str = "Default") -> webdriver.Chrome:
    """Chrome com --remote-debugging-port para evitar iToken (máquina Samea)."""
    chrome_exe = _detectar_chrome()

    if not _porta_aberta(DEBUG_PORT):
        _matar_chrome()
        _limpar_sessao(profile)
        args = [
            chrome_exe,
            f"--user-data-dir={_USER_DATA_CHROME}",
            f"--profile-directory={profile}",
            f"--remote-debugging-port={DEBUG_PORT}",
            "--no-first-run",
            "--no-default-browser-check",
            "--no-restore-last-session",
            "about:blank",
        ]
        subprocess.Popen(args)
        print(f"  → Chrome aberto com perfil '{profile}' + porta {DEBUG_PORT}")
        print("  → Aguardando porta...", end="", flush=True)
        for _ in range(40):
            if _porta_aberta(DEBUG_PORT):
                break
            time.sleep(0.5)
            print(".", end="", flush=True)
        else:
            raise RuntimeError("Chrome não abriu na porta 9222 em 20s.")
        print(" OK")
    else:
        print(f"  → Chrome já na porta {DEBUG_PORT}")

    prefs = {}
    if download_dir:
        Path(download_dir).mkdir(parents=True, exist_ok=True)
        prefs = {
            "download.default_directory": str(download_dir),
            "download.prompt_for_download": False,
            "download.directory_upgrade": True,
            "plugins.always_open_pdf_externally": True,
            "profile.default_content_setting_values.automatic_downloads": 1,
        }

    opts = Options()
    opts.add_experimental_option("debuggerAddress", f"127.0.0.1:{DEBUG_PORT}")
    if prefs:
        opts.add_experimental_option("prefs", prefs)

    driver = webdriver.Chrome(options=opts)
    driver.execute_script(
        "window.open('about:blank', '_blank');"
    )
    time.sleep(0.4)
    driver.switch_to.window(driver.window_handles[-1])
    return driver


def _criar_driver_normal(download_dir: str | None) -> webdriver.Chrome:
    """webdriver.Chrome() padrão para demais máquinas."""
    opts = Options()
    opts.add_argument("--disable-blink-features=AutomationControlled")
    opts.add_experimental_option("excludeSwitches", ["enable-automation"])
    opts.add_experimental_option("useAutomationExtension", False)
    opts.add_argument("--start-maximized")

    prefs = {
        "credentials_enable_service": False,
        "profile.password_manager_enabled": False,
        "safebrowsing.enabled": False,
        "safebrowsing_for_trusted_sources_enabled": False,
        "safebrowsing.disable_download_protection_for_test": True,
        "download.prompt_for_download": False,
        "download.directory_upgrade": True,
        "plugins.always_open_pdf_externally": True,
        "profile.default_content_setting_values.automatic_downloads": 1,
    }
    if download_dir:
        Path(download_dir).mkdir(parents=True, exist_ok=True)
        prefs["download.default_directory"] = str(download_dir)
    opts.add_experimental_option("prefs", prefs)
    opts.add_argument("--safebrowsing-disable-download-protection")
    opts.add_argument("--disable-features=SafeBrowsing")
    opts.add_argument("--disable-features=SafeBrowsingEnhancedProtection")
    opts.add_argument("--disable-features=InsecureDownloadWarnings")
    opts.add_argument("--disable-features=ExternalProtocolDialog")
    opts.add_argument("--disable-features=DownloadBubble")
    opts.add_argument("--disable-external-intent-requests")
    opts.add_argument("--no-pings")

    driver = webdriver.Chrome(options=opts)
    driver.execute_script(
        "Object.defineProperty(navigator, 'webdriver', {get: () => undefined})"
    )
    driver.maximize_window()
    if download_dir:
        driver.execute_cdp_cmd("Page.setDownloadBehavior", {
            "behavior": "allow",
            "downloadPath": str(download_dir),
        })
    return driver


def criar_driver(download_dir: str | None = None) -> webdriver.Chrome:
    """Cria driver Chrome padrão."""
    return _criar_driver_normal(download_dir)


# ── Teclado virtual ───────────────────────────────────────────────────────────

SENHA_ITAU_DIGITOS = 6


def _verificar_senha_antes_de_clicar(driver: webdriver.Chrome, senha: str) -> bool:
    """
    Antes de clicar qualquer tecla, verifica:
      1. A senha tem exatamente 6 dígitos
      2. Cada dígito aparece em pelo menos um par do teclado virtual
    Aborta sem clicar nada se qualquer verificação falhar.
    """
    senha = str(senha)
    if len(senha) != SENHA_ITAU_DIGITOS:
        print(f"  ✗ Senha tem {len(senha)} dígito(s), esperado {SENHA_ITAU_DIGITOS}. Login abortado.")
        return False

    botoes = driver.find_elements(By.CSS_SELECTOR, "a.tecla.left")
    disponiveis = set()
    for botao in botoes:
        texto = (botao.text or "").strip()
        for p in texto.split("ou"):
            disponiveis.add(p.strip())

    faltando = [d for d in senha if d not in disponiveis]
    if faltando:
        print(f"  ✗ Dígito(s) {faltando} não encontrado(s) no teclado. Disponíveis: {sorted(disponiveis)}. Login abortado.")
        return False

    return True


def _clicar_digito(driver: webdriver.Chrome, digito: str):
    botoes = driver.find_elements(By.CSS_SELECTOR, "a.tecla.left")
    for botao in botoes:
        texto = (botao.text or "").strip()
        pares = [p.strip() for p in texto.split("ou")]
        if digito in pares:
            botao.click()
            time.sleep(0.25)
            return
    raise NoSuchElementException(f"Dígito '{digito}' não encontrado no teclado virtual.")


# ── Sessão ────────────────────────────────────────────────────────────────────

class ItauSession:
    def __init__(self, driver: webdriver.Chrome):
        self.driver = driver
        self.wait   = WebDriverWait(driver, TIMEOUT)

    def login_completo(self, empresa) -> bool:
        """
        Executa login completo e retorna True se chegou na home bancária.
        empresa: objeto com .nome, .usuario, .senha
        """
        try:
            print(f"  → Abrindo {ITAU_URL}")
            self.driver.get(ITAU_URL)
            time.sleep(3.0)

            # 1. Mais Acessos
            self.wait.until(
                EC.element_to_be_clickable((By.ID, "open_modal_more_access"))
            ).click()
            print("  → 'Mais Acessos' clicado")
            time.sleep(1.5)

            # 2. Código do operador
            Select(self.wait.until(
                EC.presence_of_element_located((By.ID, "idl-more-access-select-login"))
            )).select_by_value("operator")
            print("  → 'Código do operador' selecionado")
            time.sleep(1.0)

            # 3. Operador
            campo = self.wait.until(
                EC.element_to_be_clickable((By.ID, "idl-more-access-input-operator"))
            )
            campo.clear()
            campo.send_keys(str(empresa.usuario))
            print(f"  → Operador: {empresa.usuario}")
            time.sleep(0.5)

            # 4. Acessar
            btn_ir = self.wait.until(EC.element_to_be_clickable(
                (By.XPATH,
                 "//span[contains(@class,'ids-main-button__content') and contains(normalize-space(.),'Acessar')]/..")
            ))
            self.driver.execute_script("arguments[0].click();", btn_ir)
            print("  → 'Acessar' clicado")
            time.sleep(2.0)

            # 5. Teclado virtual
            self.wait.until(
                EC.presence_of_element_located((By.CSS_SELECTOR, "a.tecla.left"))
            )
            print("  → Teclado virtual carregado")
            if not _verificar_senha_antes_de_clicar(self.driver, empresa.senha):
                return False
            print("  → Aguardando 7s antes de digitar a senha...")
            time.sleep(7.0)
            for digito in str(empresa.senha):
                _clicar_digito(self.driver, digito)
            time.sleep(0.5)

            # 6. Acessar (senha)
            self.driver.execute_script(
                "arguments[0].click();",
                self.wait.until(EC.element_to_be_clickable((By.ID, "acessar")))
            )
            print("  → 'acessar' clicado")
            time.sleep(4.0)

            # 7. Visão B + continuar (quando aparecer)
            try:
                radio = WebDriverWait(self.driver, 8).until(
                    EC.presence_of_element_located(
                        (By.CSS_SELECTOR, "input#tipoVisao[value='B']")
                    )
                )
                self.driver.execute_script("arguments[0].click();", radio)
                print("  → Visão 'B' selecionada")
                time.sleep(0.5)
                self.driver.execute_script(
                    "arguments[0].click();",
                    WebDriverWait(self.driver, 8).until(
                        EC.element_to_be_clickable(
                            (By.ID, "btn-habitilar-biometria-facial")
                        )
                    )
                )
                print("  → 'continuar' clicado")
                time.sleep(3.0)
            except TimeoutException:
                pass

            # 8. Confirma
            return self._verificar_login()

        except (TimeoutException, NoSuchElementException) as e:
            print(f"  ✗ Falha no login: {e}")
            return False

    def _verificar_login(self) -> bool:
        try:
            # Aceita cloud.itau.com.br ou qualquer página itau.com.br
            # que não seja a de login nem a de iToken (30horas)
            WebDriverWait(self.driver, 15).until(
                lambda d: (
                    ("cloud.itau.com.br" in d.current_url
                     or (
                         "itau.com.br" in d.current_url
                         and d.current_url.rstrip("/") != ITAU_URL.rstrip("/")
                         and "login" not in d.current_url.lower()
                     ))
                    and "30horas" not in d.current_url
                )
            )
            print(f"  ✓ Login confirmado — URL: {self.driver.current_url[:60]}")
            return True
        except TimeoutException:
            url = self.driver.current_url
            if "30horas" in url:
                print(f"  ⚠ iToken necessário — empresa pulada (URL: {url[:60]})")
            else:
                print(f"  ✗ Login não confirmado — URL: {url[:80]}")
            return False

    def logout(self):
        """Navega de volta à home para preparar o próximo login."""
        try:
            self.driver.get(ITAU_URL)
            time.sleep(2.0)
        except Exception:
            pass
