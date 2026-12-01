"""
Lê os dados da Caixa Econômica da aba "ACESSO SECUNDÁRIO - TODOS OS BANCOS".

Layout (Caixa fica nas colunas I–K; desde 01/12/2026 o bloco é achado pelo título
"CAIXA ECONÔMICA" na coluna I, não mais pela linha 15):
  I = EMPRESAS  (nome)
  J = USUÁRIO
  K = SENHA

Linhas 13-14 são cabeçalhos — ignora.
Para quando encontra linha com nome vazio.
"""

import os
import sys
from pathlib import Path
from dotenv import load_dotenv
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from google.auth.transport.requests import Request
from googleapiclient.discovery import build

from caixa_login import EmpresaCaixa

_DIR          = Path(sys.executable).parent if getattr(sys, 'frozen', False) else Path(__file__).parent
_CREDS_DIR    = _DIR if getattr(sys, 'frozen', False) else _DIR.parent / "bradesco"
load_dotenv(_DIR / ".env")

SCOPES           = ["https://www.googleapis.com/auth/spreadsheets.readonly"]
TOKEN_FILE       = str(_CREDS_DIR / "token.json")
CREDENTIALS_FILE = os.getenv("GOOGLE_OAUTH_CREDENTIALS_FILE", str(_CREDS_DIR / "credentials.json"))
SPREADSHEET_ID   = os.getenv("SPREADSHEET_ID", "1gZUGKOk0VXw1KOb3Shx3MVQez53bGb1jvZCUHEheCeA")
SHEET_NAME       = os.getenv("SHEET_NAME", "ACESSO SECUNDÁRIO - TODOS OS BANCOS")

# Dados Caixa: linha 15 em diante (13=header seção, 14=header colunas, 15+ dados)
RANGE_CAIXA = f"'{SHEET_NAME}'!I15:K"

STATUS_INVALIDOS = {"ACESSO INVÁLIDO", "ACESSO BLOQUEADO", "SEM MOVIMENTAÇÃO", "ACESSO INVALIDO"}


def _autenticar() -> Credentials:
    creds = None
    if os.path.exists(TOKEN_FILE):
        creds = Credentials.from_authorized_user_file(TOKEN_FILE, SCOPES)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            if not os.path.exists(CREDENTIALS_FILE):
                raise FileNotFoundError(
                    f"Arquivo '{CREDENTIALS_FILE}' não encontrado.\n"
                    "Gere o OAuth2 no Google Cloud Console."
                )
            flow = InstalledAppFlow.from_client_secrets_file(CREDENTIALS_FILE, SCOPES)
            creds = flow.run_local_server(port=0)
        with open(TOKEN_FILE, "w") as f:
            f.write(creds.to_json())
    return creds


def _sem_acento(texto: str) -> str:
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFKD", str(texto)) if not unicodedata.combining(c)).strip().upper()


def _ler_bloco(service, titulo: str, n_colunas: int):
    """Acha o bloco do banco pelo TÍTULO na coluna I (ex.: "CAIXA ECONÔMICA"), e não por linha fixa:
    em 01/12/2026 a planilha tinha mudado e a linha fixa caía num espaço vazio ("Nenhuma empresa
    válida"). Os dados começam na linha seguinte ao cabeçalho "EMPRESAS" do bloco.
    Retorna (linhas a partir da 1ª empresa, número da 1ª linha)."""
    ultima_col = chr(ord("I") + n_colunas - 1)
    resultado = (
        service.spreadsheets()
        .values()
        .get(
            spreadsheetId=SPREADSHEET_ID,
            range=f"'{SHEET_NAME}'!I1:{ultima_col}200",
            valueRenderOption="UNFORMATTED_VALUE",
        )
        .execute()
    )
    todas = resultado.get("values", [])
    inicio = None
    for idx, linha in enumerate(todas):
        if linha and _sem_acento(linha[0]).startswith(titulo):
            inicio = idx + 1
            # pula o cabeçalho "EMPRESAS" (e linhas vazias logo depois do título)
            while inicio < len(todas) and (not todas[inicio] or _sem_acento(todas[inicio][0]) in ("", "EMPRESAS")):
                inicio += 1
            break
    if inicio is None:
        print(f"  ⚠ Bloco '{titulo}' não encontrado na coluna I da aba '{SHEET_NAME}'")
        return [], 1
    return todas[inicio:], inicio + 1


def ler_empresas_caixa() -> list[EmpresaCaixa]:
    """
    Lê o bloco Caixa da planilha e retorna lista de EmpresaCaixa.
    Para ao encontrar a primeira linha com nome vazio.
    """
    creds   = _autenticar()
    service = build("sheets", "v4", credentials=creds)
    linhas, primeira = _ler_bloco(service, "CAIXA", 3)

    empresas: list[EmpresaCaixa] = []

    for i, linha in enumerate(linhas, start=primeira):
        while len(linha) < 3:
            linha.append("")

        nome, usuario, senha = [str(c).strip() for c in linha[:3]]

        if not nome:
            break

        if usuario.upper() in STATUS_INVALIDOS:
            print(f"  [IGNORADO] Linha {i}: {nome!r} — {usuario}")
            continue

        if not usuario or not senha:
            print(f"  [IGNORADO] Linha {i}: {nome!r} — usuário/senha incompletos")
            continue

        empresas.append(EmpresaCaixa(nome=nome, usuario=usuario, senha=senha))

    return empresas


if __name__ == "__main__":
    print("Lendo empresas Caixa...")
    lista = ler_empresas_caixa()
    print(f"\n{len(lista)} empresa(s):\n")
    for e in lista:
        print(f"  - {e}")
