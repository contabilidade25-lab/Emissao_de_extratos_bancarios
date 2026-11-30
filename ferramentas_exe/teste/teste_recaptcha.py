"""Script de TESTE (não vai para os robôs): testa a espera pela pessoa no reCAPTCHA numa página falsa local."""
import sys, time
sys.stdout.reconfigure(encoding="utf-8")
from pathlib import Path
from types import SimpleNamespace
import bradesco_login as bl

pagina = Path(sys.executable).resolve().parent.parent.parent / "pagina" / "login.jsf.html"
emp = SimpleNamespace(nome="EMPRESA TESTE RECAPTCHA LTDA", usuario="x", senha="y")
driver = bl.criar_driver()
try:
    # 1) Pessoa marca o captcha e o site não segue sozinho: o robô deve clicar Avançar e voltar "ok"
    bl.ESPERA_PESSOA_RECAPTCHA = 60
    driver.get(pagina.as_uri() + "#pessoa")
    t = time.time()
    r1 = bl._aguardar_pessoa_no_recaptcha(driver, None, emp)
    print("CENARIO 1 (pessoa fez o login):", r1, "| url final:", driver.current_url.split("/")[-1], f"| {time.time()-t:.0f}s")

    # 2) Ninguém na máquina: deve voltar "sem_pessoa" depois da espera
    bl.ESPERA_PESSOA_RECAPTCHA = 8
    driver.get(pagina.as_uri())
    t = time.time()
    r2 = bl._aguardar_pessoa_no_recaptcha(driver, None, emp)
    print("CENARIO 2 (ninguém):", r2, f"| {time.time()-t:.0f}s")

    # 3) Sem captcha (já passou do login): "ok" na hora
    driver.get(pagina.with_name("home.html").as_uri())
    r3 = bl._aguardar_pessoa_no_recaptcha(driver, None, emp)
    print("CENARIO 3 (sem captcha):", r3)
finally:
    driver.quit()
