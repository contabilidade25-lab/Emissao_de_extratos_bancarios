"""Script de TESTE (não vai para os robôs): roda dentro do .exe remontado, sem banco e sem Google."""
import sys, time

_REL = {"atual": None, "linhas": {}, "inicio": {}}

def _motivo(texto):
    erros = [l.strip(" ✗⚠") for l in texto.splitlines() if "✗" in l and l.strip().startswith("✗")]
    return erros[-1][:160] if erros else "motivo não identificado (ver a janela do robô)"

from notificacao import notificar_resumo
import bradesco_login  # confere que o módulo novo importa dentro do .exe

print("bradesco_login importado:", bradesco_login.ESPERA_PESSOA_RECAPTCHA, hasattr(bradesco_login, "_aguardar_pessoa_no_recaptcha"))
print("captcha automático removido:", not hasattr(bradesco_login, "_resolver_captcha_imagem"))

_REL["linhas"]["EMPRESA TESTE A LTDA"] = ["  → Abrindo ...\n", "  ✗ reCAPTCHA: ninguém fez o login em 5 min — empresa pulada\n"]
_REL["linhas"]["EMPRESA TESTE C ME"] = ["  → Baixando extrato\n", "  ✗ Extrato não baixou: tempo esgotado\n"]
notificar_resumo("BRADESCO (TESTE)", {"ok": ["EMPRESA TESTE B S/A", "EMPRESA $TESTE \"D\""],
                                      "erro_login": ["EMPRESA TESTE A LTDA"],
                                      "erro_extrato": ["EMPRESA TESTE C ME"]})
print("resumo enviado")
time.sleep(4)
_REL["atual"] = "EMPRESA TESTE E"
raise RuntimeError("erro simulado para testar o aviso de travamento")
