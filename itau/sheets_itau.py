"""
Lê os dados do Itaú da aba "ACESSO SECUNDÁRIO - TODOS OS BANCOS".

Layout (Itaú fica nas colunas E–G, dados a partir da linha 3):
  E = EMPRESAS  (nome)
  F = USUÁRIO
  G = SENHA

Para ao encontrar linha com nome vazio ou ao passar da linha 17.
"""

import os
import sys
from pathlib import Path
from dataclasses import dataclass
from dotenv import load_dotenv
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from google.auth.transport.requests import Request
from googleapiclient.discovery import build

# Pasta do script (ou do .exe, quando empacotado)
_DIR = Path(sys.executable).parent if getattr(sys, 'frozen', False) else Path(__file__).parent
load_dotenv(_DIR / ".env")

SCOPES           = ["https://www.googleapis.com/auth/spreadsheets.readonly"]
TOKEN_FILE       = str(_DIR / "token.json")
CREDENTIALS_FILE = os.getenv("GOOGLE_OAUTH_CREDENTIALS_FILE", str(_DIR / "credentials.json"))
SPREADSHEET_ID   = os.getenv("SPREADSHEET_ID", "1gZUGKOk0VXw1KOb3Shx3MVQez53bGb1jvZCUHEheCeA")
SHEET_NAME       = os.getenv("SHEET_NAME", "ACESSO SECUNDÁRIO - TODOS OS BANCOS")

# Colunas Itaú: E=0, F=1, G=2  (dentro do slice da linha)
RANGE_ITAU = f"'{SHEET_NAME}'!E3:G17"

STATUS_INVALIDOS = {"ACESSO INVÁLIDO", "ACESSO BLOQUEADO", "SEM MOVIMENTAÇÃO", "ACESSO INVALIDO"}


@dataclass
class EmpresaItau:
    nome: str
    usuario: str
    senha: str

    def __str__(self):
        return f"{self.nome} (usuário: {self.usuario})"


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


def ler_empresas_itau() -> list[EmpresaItau]:
    """
    Lê o bloco Itaú da planilha (E3:G17) e retorna lista de EmpresaItau.
    Para ao encontrar a primeira linha com nome vazio.
    """
    creds   = _autenticar()
    service = build("sheets", "v4", credentials=creds)
    resultado = (
        service.spreadsheets()
        .values()
        .get(
            spreadsheetId=SPREADSHEET_ID,
            range=RANGE_ITAU,
            valueRenderOption="UNFORMATTED_VALUE",
        )
        .execute()
    )

    empresas: list[EmpresaItau] = []

    for i, linha in enumerate(resultado.get("values", []), start=3):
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

        empresas.append(
            EmpresaItau(nome=nome, usuario=usuario, senha=senha)
        )

    return empresas


if __name__ == "__main__":
    print("Lendo empresas Itaú...")
    lista = ler_empresas_itau()
    print(f"\n{len(lista)} empresa(s):\n")
    for e in lista:
        print(f"  - {e}")
