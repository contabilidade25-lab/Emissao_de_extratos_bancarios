"""TESTE: só o cenário "ninguém na máquina", com registro da URL a cada segundo."""
import sys, time, threading
sys.stdout.reconfigure(encoding="utf-8")
from pathlib import Path
from types import SimpleNamespace
import bradesco_login as bl

pagina = Path(sys.executable).resolve().parent.parent.parent / "pagina" / "login.jsf.html"
emp = SimpleNamespace(nome="EMPRESA TESTE RECAPTCHA LTDA", usuario="x", senha="y")
driver = bl.criar_driver()
orig_saiu = bl._saiu_do_login
def saiu_log(d):
    r = orig_saiu(d)
    try:
        u = d.current_url
    except Exception as e:
        u = f"ERRO {e!r}"
    print(f"    [{time.strftime('%H:%M:%S')}] url={u[-40:]} saiu={r}")
    return r
bl._saiu_do_login = saiu_log
try:
    bl.ESPERA_PESSOA_RECAPTCHA = 8
    driver.get(pagina.as_uri() + "#semclique")
    print("url apos get:", driver.current_url[-40:])
    t = time.time()
    r2 = bl._aguardar_pessoa_no_recaptcha(driver, None, emp)
    print("CENARIO 2 (ninguém):", r2, f"| {time.time()-t:.0f}s")
    print("eventos:", driver.execute_script("var o={}; for (var i=0;i<localStorage.length;i++){var k=localStorage.key(i); o[k]=localStorage.getItem(k);} return o;"))
finally:
    driver.quit()
