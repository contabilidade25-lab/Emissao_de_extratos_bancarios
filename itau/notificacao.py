"""
Notificações Toast do Windows para os scripts de emissão de extratos.
Usa winotify (pip install winotify).

Versão de 30/11/2026 (igual nos 5 robôs):
- notificar_resumo: a notificação do fim traz o NOME de cada empresa e a situação dela.
- Se houver empresa com erro, abre um Bloco de Notas com banco, empresa e motivo
  (o arquivo fica em <pasta dos robôs>/relatorios_erros/).
- Se o robô parar com um erro inesperado, também notifica e abre o Bloco de Notas.
- notificar_login: avisa que uma pessoa precisa fazer o login (ex.: reCAPTCHA do Bradesco).
"""

import subprocess
import sys
import threading
import traceback
from datetime import datetime
from pathlib import Path

from winotify import Notification, audio

APP_ID = "Extratos Bancarios"

# Rótulo de cada lista do dicionário "resultados" que o main.py monta
_SITUACOES = {
    "ok": "Concluída",
    "erro_login": "Erro no login",
    "erro_extrato": "Erro no extrato",
    "verificacao": "Verificação/bloqueio do banco",
}
_SITUACOES_OK = {"ok"}

_banco_atual = "ROBÔ DE EXTRATOS"
_ja_avisou_erro = False


def _texto_seguro(texto: str) -> str:
    """O winotify monta um script do PowerShell com o texto dentro de uma here-string "@ ... @":
    aspas duplas, $ e crase quebrariam o script (a notificação não apareceria)."""
    return (str(texto).replace("`", "'").replace("$", "`$").replace('"', "'")
            .replace("]]>", "] ]>"))


_contador = 0


def notificar(titulo: str, mensagem: str, arquivo: str | None = None) -> None:
    """Exibe uma notificação Toast na bandeja do Windows. Com arquivo, clicar nela abre o arquivo."""
    global _contador
    try:
        link = Path(arquivo).resolve().as_uri() if arquivo else ""
        toast = Notification(app_id=APP_ID, title=_texto_seguro(titulo)[:200],
                             msg=_texto_seguro(mensagem)[:900], duration="long", launch=link)
        # A "tag" do Windows aceita no máximo 64 caracteres (o winotify usa o título inteiro)
        _contador += 1
        toast.tag = f"extratos-{datetime.now():%H%M%S}-{_contador}"
        toast.set_audio(audio.Default, loop=False)
        toast.show()
    except Exception:
        pass


def notificar_login(banco: str, empresa: str, mensagem: str) -> None:
    """Uma pessoa precisa entrar no site do banco (ex.: reCAPTCHA)."""
    global _banco_atual
    _banco_atual = banco or _banco_atual
    notificar(f"{banco} — {empresa}: faça o login", mensagem)


# ---------------------------------------------------------------------------
# Pasta dos relatórios de erro e Bloco de Notas
# ---------------------------------------------------------------------------
def _pasta_erros() -> Path:
    if getattr(sys, "frozen", False):
        base = Path(sys.executable).resolve().parent.parent  # <pasta dos robôs>
    else:
        base = Path.cwd()
    pasta = base / "relatorios_erros"
    pasta.mkdir(parents=True, exist_ok=True)
    return pasta


def _gravar_e_abrir(banco: str, linhas: list[str]) -> str | None:
    try:
        nome = f"{datetime.now():%Y-%m-%d_%H%M%S}_{_nome_arquivo(banco)}.txt"
        arq = _pasta_erros() / nome
        arq.write_text("\n".join(linhas) + "\n", encoding="utf-8-sig")  # com BOM: acentos certos no Bloco de Notas
    except Exception:
        return None
    try:
        subprocess.Popen(["notepad.exe", str(arq)])
    except Exception:
        pass
    return str(arq)


def _nome_arquivo(texto: str) -> str:
    return "".join(c if c.isalnum() or c in " -_" else "_" for c in texto).strip() or "ROBO"


def _motivo_da_empresa(nome: str) -> str:
    """Motivo do erro a partir do que o robô escreveu na tela durante aquela empresa
    (o main.py guarda essas linhas em _REL["linhas"] e tem a função _motivo)."""
    try:
        principal = sys.modules.get("__main__")
        linhas = principal._REL["linhas"].get(nome, [])
        texto = "".join(linhas)
        if hasattr(principal, "_motivo"):
            return principal._motivo(texto)
        erros = [l.strip() for l in texto.splitlines() if "✗" in l]
        return erros[-1][:160] if erros else ""
    except Exception:
        return ""


def _linhas_da_empresa(nome: str, maximo: int = 25) -> list[str]:
    try:
        principal = sys.modules.get("__main__")
        texto = "".join(principal._REL["linhas"].get(nome, []))
        linhas = [l.rstrip() for l in texto.splitlines() if l.strip()]
        return linhas[-maximo:]
    except Exception:
        return []


# ---------------------------------------------------------------------------
# Resumo do fim da execução
# ---------------------------------------------------------------------------
def notificar_resumo(banco: str, resultados: dict) -> None:
    """Dispara notificação final com o resumo da execução: nome de cada empresa e situação.
    Se alguma empresa deu erro, abre o Bloco de Notas com os detalhes."""
    global _banco_atual, _ja_avisou_erro
    _banco_atual = banco or _banco_atual
    try:
        grupos = [(chave, list(nomes or [])) for chave, nomes in resultados.items()]
        total = sum(len(n) for _, n in grupos)
        erros = [(chave, n) for chave, n in grupos if chave not in _SITUACOES_OK and n]

        # Texto da notificação: uma linha por situação, com os nomes das empresas
        linhas_toast = []
        for chave, nomes in grupos:
            if not nomes:
                continue
            marca = "✓" if chave in _SITUACOES_OK else "✗"
            linhas_toast.append(f"{marca} {_SITUACOES.get(chave, chave)} ({len(nomes)}): {', '.join(nomes)}")
        if not linhas_toast:
            linhas_toast.append("Nenhuma empresa processada.")

        arquivo = None
        if erros:
            _ja_avisou_erro = True
            agora = datetime.now()
            rel = [
                f"ROBÔ DE EXTRATOS — {banco}",
                f"Execução de {agora:%d/%m/%Y} às {agora:%H:%M}",
                "=" * 60,
                f"Total de empresas: {total}",
            ]
            for chave, nomes in grupos:
                rel.append(f"{_SITUACOES.get(chave, chave)}: {len(nomes)}")
            rel.append("")
            rel.append("EMPRESAS COM PROBLEMA")
            rel.append("-" * 60)
            for chave, nomes in erros:
                for nome in nomes:
                    rel.append("")
                    rel.append(f"• {nome}")
                    rel.append(f"  Situação: {_SITUACOES.get(chave, chave)}")
                    motivo = _motivo_da_empresa(nome)
                    if motivo:
                        rel.append(f"  Motivo: {motivo}")
                    detalhe = _linhas_da_empresa(nome)
                    if detalhe:
                        rel.append("  O que o robô mostrou na tela (últimas linhas):")
                        rel.extend("     " + l for l in detalhe)
            ok = [n for chave, nomes in grupos if chave in _SITUACOES_OK for n in nomes]
            if ok:
                rel.append("")
                rel.append("EMPRESAS CONCLUÍDAS")
                rel.append("-" * 60)
                rel.extend(f"• {n}" for n in ok)
            rel.append("")
            rel.append("Rode de novo as empresas com problema (abrir o robô e escolher a opção 2).")
            arquivo = _gravar_e_abrir(banco, rel)
            linhas_toast.append("Detalhes no Bloco de Notas.")

        titulo = f"{banco} — " + ("Execução concluída COM ERROS" if erros else "Execução concluída")
        notificar(titulo, "\n".join(linhas_toast), arquivo)
    except Exception:
        # A notificação nunca pode derrubar o robô
        try:
            notificar(f"{banco} — Execução concluída", "Veja o relatório na janela do robô.")
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Erro inesperado (o robô parou no meio): notifica e abre o Bloco de Notas
# ---------------------------------------------------------------------------
def _banco_do_executavel() -> str:
    try:
        if getattr(sys, "frozen", False):
            return Path(sys.executable).stem.upper()
    except Exception:
        pass
    return _banco_atual


def avisar_erro_inesperado(tipo, valor, tb) -> None:
    global _ja_avisou_erro
    if tipo is not None and issubclass(tipo, (KeyboardInterrupt, SystemExit)):
        return
    try:
        banco = _banco_do_executavel()
        empresa = ""
        try:
            empresa = sys.modules["__main__"]._REL.get("atual") or ""
        except Exception:
            pass
        agora = datetime.now()
        rel = [
            f"ROBÔ DE EXTRATOS — {banco}",
            f"O robô PAROU com um erro em {agora:%d/%m/%Y} às {agora:%H:%M}",
            "=" * 60,
        ]
        if empresa and empresa != "__inicio__":
            rel.append(f"Empresa em andamento: {empresa}")
        rel.append(f"Erro: {tipo.__name__ if tipo else 'erro'}: {valor}")
        rel.append("")
        rel.append("Detalhe técnico:")
        rel.extend("".join(traceback.format_exception(tipo, valor, tb)).rstrip().splitlines())
        rel.append("")
        rel.append("As empresas que ficaram para trás devem ser rodadas de novo (abrir o robô e escolher a opção 2).")
        arquivo = _gravar_e_abrir(banco, rel)
        _ja_avisou_erro = True
        quem = f" na empresa {empresa}" if empresa and empresa != "__inicio__" else ""
        notificar(f"{banco} — O robô parou com erro",
                  f"Erro{quem}: {str(valor)[:150]}\nDetalhes no Bloco de Notas.", arquivo)
    except Exception:
        pass


def _gancho(tipo, valor, tb):
    avisar_erro_inesperado(tipo, valor, tb)
    _gancho_anterior(tipo, valor, tb)


def _gancho_thread(args):
    if args.exc_type is not None and not issubclass(args.exc_type, SystemExit):
        avisar_erro_inesperado(args.exc_type, args.exc_value, args.exc_traceback)
    _gancho_thread_anterior(args)


_gancho_anterior = sys.excepthook
_gancho_thread_anterior = threading.excepthook
sys.excepthook = _gancho
threading.excepthook = _gancho_thread
