"""
Ponto de entrada — Itaú Empresas PJ.

Fluxo completo:
  1. Lê empresas da planilha Google Sheets (colunas E–G, aba ACESSO SECUNDÁRIO)
  2. Cria pastas Downloads/ITAU/{empresa}/ para todas as empresas
  3. Para cada empresa:
       Login (código do operador + teclado virtual)
       Extrato CC  → PDF + OFX
       Aplicações Automáticas → PDF (pula se empresa não tiver)
       Tudo salvo em Downloads/ITAU/{empresa}/

Cancelamento: pressione ESC × 3 rápido a qualquer momento para parar.

Drive (v3): antes de entrar no banco confere as pastas do cliente no BPO e no PJ;
depois de baixar, sobe os extratos do mês para '6-BPO… / EMPRESA / ITAU', leva para
a pasta do cliente em '2-PJ COM ASSESSORIA MENSAL' (…/ MOV. FINANCEIRO E EXTRATOS BANCÁRIOS /
MM-AAAA), tira do BPO e anota no 'Relatório de envios de extratos.docx'.
"""

import sys
import time
import threading
from pathlib import Path
from dotenv import load_dotenv

_DIR = Path(sys.executable).parent if getattr(sys, 'frozen', False) else Path(__file__).parent
sys.path.insert(0, str(_DIR))
load_dotenv(_DIR / ".env")

from selenium.common.exceptions import InvalidSessionIdException

from notificacao import notificar_resumo
from itau_login import criar_driver, ItauSession
from sheets_itau import ler_empresas_itau
from itau_extrato_gravado import extrato_gravado, _mes_anterior
from drive_upload import criar_service

DOWNLOADS = Path.home() / "Downloads"
BANCO_DIR = DOWNLOADS / "ITAU"
# Empresa: BANCO_DIR / emp.nome = Downloads/ITAU/{empresa}/


# ── Google Drive: pastas dos clientes (PJ) e do BPO ──────────────────


# Raízes onde ficam as pastas dos clientes (o cliente é procurado em todas)
PASTA_CLIENTES_ID = "1xUGif81oJyCC5FAiHZcRq-5_4QHLi8Vr"
NOME_PJ = "2-PJ COM ASSESSORIA MENSAL"
RAIZES_PJ = [
    (PASTA_CLIENTES_ID, NOME_PJ),
    ("0AMcMmXbGbN3oUk9PVA", "2-PJ COM ASSESSORIA MENSAL-IMUNE"),
]
# Drives compartilhados por faixa de ano (EX-AAAA fica no drive da faixa do ano)
RAIZES_POR_ANO = [
    (2001, 2005, "0AILMc82YYIAVUk9PVA", "2-PJ COM ASSESSORIA MENSAL 2001 A 2005"),
    (2006, 2010, "0AEirxgB4yfj5Uk9PVA", "2-PJ COM ASSESSORIA MENSAL 2006 A 2010"),
    (2011, 2015, "0ALeMK7G5ydc1Uk9PVA", "2-PJ COM ASSESSORIA MENSAL 2011 A 2015"),
    (2016, 2020, "0AAz8kqIRkh-2Uk9PVA", "2-PJ COM ASSESSORIA MENSAL 2016 A 2020"),
    (2021, 2022, "0ALLiBs8UErVDUk9PVA", "2-PJ COM ASSESSORIA MENSAL 2021 A 2022"),
    (2023, 2024, "0AAyxqW_GaJViUk9PVA", "2-PJ COM ASSESSORIA MENSAL 2023 A 2024"),
    (2025, 2026, "0AEX2w00f6Gz-Uk9PVA", "2-PJ COM ASSESSORIA MENSAL 2025 A 2026"),
]
PASTA_BPO_ID = "1DWuN3LZKQUtkyFTF0Sa1H-JHfLtbxweN"
NOME_BPO = "6-BPO FINANCEIRO EXTRATOS BANCÁRIOS DOS CLIENTES"
BANCO_NOME = "ITAU"
REGISTRO_NOME = "Relatório de envios de extratos - ITAU.docx"
REGISTRO_NOME_ANTIGO = "REGISTRO DE ENVIOS AO PJ.docx"
ARQ_EXCECOES = "pastas_drive.json"
_FOLDER = "application/vnd.google-apps.folder"
_EXTRA_DRIVE = dict(supportsAllDrives=True, includeItemsFromAllDrives=True)
_IGNORAR = {"A", "E", "S", "DA", "DE", "DO", "EM", "ME", "SA", "SS", "DAS", "DOS", "EPP", "MEI", "SOC",
            "LTDA", "EIRELI", "SOCIEDADE"}


def _chave(texto: str) -> str:
    import unicodedata
    t = unicodedata.normalize("NFKD", texto.upper())
    return "".join(c for c in t if not unicodedata.combining(c))


def _palavras(texto: str):
    import re
    return [w for w in re.split(r"[^A-Z0-9]+", _chave(texto)) if w]


def _sem_espaco(texto: str) -> str:
    return "".join(_palavras(texto))


def _q(valor: str) -> str:
    return valor.replace("\\", "\\\\").replace("'", "\\'")


def _drive_subpastas(svc, pid):
    itens, tok = [], None
    while True:
        r = svc.files().list(q=f"'{_q(pid)}' in parents and mimeType='{_FOLDER}' and trashed=false",
                             fields="nextPageToken, files(id,name)", pageSize=1000,
                             pageToken=tok, **_EXTRA_DRIVE).execute()
        itens += r.get("files", [])
        tok = r.get("nextPageToken")
        if not tok:
            return itens


def _nucleo_pasta(nome: str) -> str:
    """Tira o grupo do início ('LP - ', 'SN - '...) e o contato do fim (' - SRA. GERLANE')."""
    import re
    n = _chave(nome.strip())
    m = re.match(r"^\s*([A-Z0-9.]{1,10})\s*-\s*(.*)$", n)
    corpo = m.group(2) if m else n
    partes = [p for p in re.split(r"\s+-\s+", corpo) if p.strip()]
    return partes[0] if partes else corpo


def _cobertura(empresa: str, pasta: str):
    """(quanto do nome da PASTA bate com a empresa, quanto do nome da EMPRESA bate com a pasta)."""
    casa = lambda p, e: e == p or (len(p) >= 3 and e.startswith(p))
    te = [w for w in _palavras(empresa) if w not in _IGNORAR]
    tp = [w for w in _palavras(_nucleo_pasta(pasta)) if w not in _IGNORAR]
    if not te or not tp:
        return 0.0, 0.0
    junto_p, junto_e = "".join(tp), "".join(te)
    if junto_p == junto_e or (len(junto_p) >= 6 and junto_e.startswith(junto_p)):
        return 1.0, len(junto_p) / len(junto_e)
    if not casa(tp[0], te[0]):
        return 0.0, 0.0
    usados, acertos = set(), 0
    for w in tp:
        for j, e in enumerate(te):
            if j not in usados and casa(w, e):
                usados.add(j)
                acertos += 1
                break
    return acertos / len(tp), len(usados) / len(te)


def _pontuar(empresa: str, pasta: str) -> float:
    return _cobertura(empresa, pasta)[0]


EXCECOES_PADRAO = {
    "ASSOCIAÇÃO MÉDICA DO AMAZONAS": "ISENTO - AMA-ASS. MÉD. DO AMAZ",
}


def _carregar_excecoes() -> dict:
    """Exceções embutidas + as do arquivo opcional pastas_drive.json (o arquivo tem prioridade)."""
    import json
    excecoes = {_sem_espaco(k): v for k, v in EXCECOES_PADRAO.items()}
    arq = _DIR / ARQ_EXCECOES
    if not arq.exists():
        return excecoes
    try:
        dados = json.loads(arq.read_text(encoding="utf-8"))
        excecoes.update({_sem_espaco(k): v for k, v in dados.items()})
    except Exception as e:
        print(f"  ⚠ Não consegui ler {ARQ_EXCECOES}: {e}")
    return excecoes


def _pasta_cliente(empresa_nome: str, pastas: list, excecoes: dict):
    """Escolhe a pasta do cliente. Só aceita se houver UMA pasta claramente correspondente."""
    alvo = excecoes.get(_sem_espaco(empresa_nome))
    if alvo:
        achou = [p for p in pastas if _sem_espaco(p["name"]) == _sem_espaco(alvo)]
        if len(achou) == 1:
            return achou[0], "lista de exceções"
        return None, f"pasta '{alvo}' (lista de exceções) não existe"
    notas = sorted(((_cobertura(empresa_nome, p["name"]), p) for p in pastas),
                   key=lambda x: x[0], reverse=True)
    notas = [n for n in notas if n[0][0] > 0]
    if not notas or notas[0][0][0] < 0.6:
        return None, "nenhuma pasta com nome correspondente"
    (pc1, ec1), melhor = notas[0]
    for (pc2, ec2), outra in notas[1:]:
        if pc2 > pc1 - 0.25 and ec2 >= ec1 - 0.15:
            return None, f"mais de uma pasta parecida ({melhor['name']} | {outra['name']})"
    return melhor, "automático"


def _caminho_extratos(svc, cliente_id: str, aaaa: str):
    """Segue EX-AAAA / DEPTO BPO FINANCEIRO / CONTAS A PAGAR / ...EXTRATOS BANCÁRIOS.
    Retorna (id_da_pasta_de_extratos, caminho) ou (None, motivo)."""
    regras = [
        ("EX-" + aaaa, lambda k: k == "EX" + aaaa),
        ("DEPTO BPO FINANCEIRO", lambda k: k.startswith("DEPTOBPOFINANCEIRO") or k.startswith("DPTOBPOFINANCEIRO")),
        ("CONTAS A PAGAR", lambda k: k.startswith("CONTASAPAGAR")),
        ("MOV. FINANCEIRO E EXTRATOS BANCÁRIOS", lambda k: "EXTRATOSBANCARIOS" in k or "EXTRATOBANCARIO" in k),
    ]
    pid, caminho = cliente_id, []
    for i, (rotulo, regra) in enumerate(regras):
        subs = _drive_subpastas(svc, pid)
        hits = [s for s in subs if regra(_sem_espaco(s["name"]))]
        if not hits and i <= 1:
            # EX-AAAA / DEPTO podem estar um nível abaixo (ex.: dentro de MATRIZ / FILIAL)
            netos = [(s, n) for s in subs for n in _drive_subpastas(svc, s["id"]) if regra(_sem_espaco(n["name"]))]
            if len(netos) > 1:
                matriz = [(s, n) for s, n in netos if "MATRIZ" in _sem_espaco(s["name"])]
                if len(matriz) == 1:
                    netos = matriz
            if len(netos) == 1:
                s, n = netos[0]
                caminho += [s["name"], n["name"]]
                pid = n["id"]
                continue
            if len(netos) > 1:
                return None, f"'{rotulo}' existe em mais de um lugar (" + " | ".join(s["name"] for s, _ in netos) + ")"
        if not hits:
            return None, f"falta a pasta '{rotulo}' em '{' / '.join(caminho) or 'pasta do cliente'}'"
        if len(hits) > 1:
            return None, f"mais de uma pasta '{rotulo}' (" + " | ".join(h["name"] for h in hits) + ")"
        caminho.append(hits[0]["name"])
        pid = hits[0]["id"]
    return pid, " / ".join(caminho)

def _pasta_bpo(empresa_nome: str, pastas_bpo: list, svc, nome_pj: str = ""):
    # ajuste-direto-pj-v1: sem pasta no BPO — o envio vai direto para o PJ
    return "SEM-BPO", nome_pj + " / " + BANCO_NOME


def _localizar_destinos(svc, empresas, aaaa: str) -> dict:
    # ajuste-direto-pj-v1: usa a busca original e troca o destino do relatório (fica na pasta do PJ)
    def _localizar_destinos(svc, empresas, aaaa):
        """Para cada empresa: dict(pj_id, pj_desc, bpo_id, bpo_desc) ou dict(pj_id=None, motivo).
        O cliente é escolhido na lista completa (drive da faixa do ano + RAIZES_PJ); depois vale a primeira
        pasta com esse nome, nessa ordem, em que o caminho EX-AAAA / ... existir."""
        raizes = [(rid, nome) for ini, fim, rid, nome in RAIZES_POR_ANO if ini <= int(aaaa) <= fim] + RAIZES_PJ
        pastas = []
        for raiz_id, raiz_nome in raizes:
            try:
                for p in _drive_subpastas(svc, raiz_id):
                    p["_raiz"] = raiz_nome
                    pastas.append(p)
            except Exception as e:
                print(f"  ⚠ Não consegui ler '{raiz_nome}' no Drive ({e.__class__.__name__}) — clientes de lá serão pulados")
        # nomes repetidos (mesmo cliente em mais de uma raiz) contam uma vez só na escolha
        unicas = {}
        for p in pastas:
            unicas.setdefault(_sem_espaco(p["name"]), p)
        pastas_bpo = _drive_subpastas(svc, PASTA_BPO_ID)
        excecoes = _carregar_excecoes()
        destinos = {}
        for emp in empresas:
            pasta, como = _pasta_cliente(emp.nome, list(unicas.values()), excecoes)
            if pasta is None:
                destinos[emp.nome] = dict(pj_id=None, motivo=f"PJ: {como}")
                continue
            bpo_id, bpo_info = _pasta_bpo(emp.nome, pastas_bpo, svc, pasta["name"])
            if bpo_id is None:
                destinos[emp.nome] = dict(pj_id=None, motivo=f"BPO: {bpo_info}")
                continue
            motivo = None
            for cand in [p for p in pastas if _sem_espaco(p["name"]) == _sem_espaco(pasta["name"])]:
                pid, info = _caminho_extratos(svc, cand["id"], aaaa)
                if pid is None:
                    motivo = motivo or f"PJ: {cand.get('_raiz', NOME_PJ)} / {cand['name']}: {info}"
                    continue
                destinos[emp.nome] = dict(pj_id=pid, pj_desc=f"{cand.get('_raiz', NOME_PJ)} / {cand['name']} / {info}",
                                          bpo_id=bpo_id, bpo_desc=f"{NOME_BPO} / {bpo_info}")
                break
            else:
                destinos[emp.nome] = dict(pj_id=None, motivo=motivo)
        return destinos

    destinos = _localizar_destinos(svc, empresas, aaaa)
    for d in destinos.values():
        if isinstance(d, dict) and d.get("bpo_id") == "SEM-BPO":
            if d.get("pj_id"):
                d["bpo_id"] = "SEM-BPO:" + d["pj_id"]
            d["bpo_desc"] = "Relatório na pasta de extratos do PJ / " + d.get("bpo_desc", "").split(" / ", 1)[-1]
    return destinos


def _conferir_destinos(svc, empresas, aaaa: str, tentativas: int = 3):
    """_localizar_destinos com novas tentativas se a conexão cair. Retorna (destinos, svc ou None)."""
    for n in range(1, tentativas + 1):
        try:
            return _localizar_destinos(svc, empresas, aaaa), svc
        except Exception as e:
            if n == tentativas:
                print(f"  ⚠ Erro ao consultar o Drive ({e}) — uploads serão pulados.")
                return {}, None
            print(f"  ⚠ Falha ao consultar o Drive ({e.__class__.__name__}) — tentando de novo em {10 * n}s...")
            time.sleep(10 * n)


def _pasta_mes(svc, extratos_id: str, mm: str, aaaa: str) -> str:
    """Pasta MM-AAAA dentro da pasta de extratos; cria se não existir."""
    nome = f"{mm}-{aaaa}"
    for s in _drive_subpastas(svc, extratos_id):
        if _sem_espaco(s["name"]) == _sem_espaco(nome):
            return s["id"]
    meta = {"name": nome, "mimeType": _FOLDER, "parents": [extratos_id]}
    pid = svc.files().create(body=meta, fields="id", supportsAllDrives=True).execute()["id"]
    print(f"    + pasta criada no Drive: {nome}")
    return pid


def _md5(caminho: Path) -> str:
    import hashlib
    h = hashlib.md5()
    with open(caminho, "rb") as f:
        for bloco in iter(lambda: f.read(1 << 20), b""):
            h.update(bloco)
    return h.hexdigest()


def _media(caminho: Path):
    from googleapiclient.http import MediaFileUpload
    mime = {".pdf": "application/pdf", ".txt": "text/plain", ".png": "image/png",
            ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            }.get(caminho.suffix.lower(), "application/octet-stream")
    return MediaFileUpload(str(caminho), mimetype=mime, resumable=False)


def _arquivo_na_pasta(svc, nome: str, parent_id: str):
    r = svc.files().list(q=f"name='{_q(nome)}' and '{_q(parent_id)}' in parents and trashed=false",
                         fields="files(id,md5Checksum,size)", **_EXTRA_DRIVE).execute()
    arqs = r.get("files", [])
    return arqs[0] if arqs else None


def _subir_bpo(svc, caminho: Path, bpo_id: str) -> str:
    # ajuste-direto-pj-v1: sem BPO não há o que subir
    if str(bpo_id).startswith("SEM-BPO"):
        return None

    def _subir_bpo(svc, caminho, bpo_id):
        """Sobe o arquivo para o BPO (igual: mantém; diferente: atualiza). Retorna o id no BPO."""
        existe = _arquivo_na_pasta(svc, caminho.name, bpo_id)
        if existe:
            if existe.get("md5Checksum") != _md5(caminho):
                svc.files().update(fileId=existe["id"], media_body=_media(caminho), supportsAllDrives=True).execute()
            return existe["id"]
        return svc.files().create(body={"name": caminho.name, "parents": [bpo_id]}, media_body=_media(caminho),
                                  fields="id", supportsAllDrives=True).execute()["id"]

    return _subir_bpo(svc, caminho, bpo_id)


def _bpo_para_pj(svc, caminho: Path, bpo_file_id: str, bpo_id: str, pj_mes_id: str) -> str:
    # ajuste-direto-pj-v1: sem BPO o arquivo vai direto para o PJ
    if not str(bpo_id).startswith("SEM-BPO"):
        def _bpo_para_pj(svc, caminho, bpo_file_id, bpo_id, pj_mes_id):
            """Leva o arquivo do BPO para o PJ e tira do BPO. Retorna a ação, para o registro."""
            no_pj = _arquivo_na_pasta(svc, caminho.name, pj_mes_id)
            if no_pj is None:
                # cria no PJ a partir do arquivo local e confere se ficou idêntico antes de tirar do BPO
                novo = svc.files().create(body={"name": caminho.name, "parents": [pj_mes_id]}, media_body=_media(caminho),
                                          fields="id,md5Checksum", supportsAllDrives=True).execute()
                if novo.get("md5Checksum") != _md5(caminho):
                    raise RuntimeError(f"o arquivo criado no PJ não ficou idêntico: {caminho.name} (mantido no BPO)")
                svc.files().update(fileId=bpo_file_id, body={"trashed": True}, supportsAllDrives=True).execute()
                return "ENVIADO AO PJ (cópia do BPO foi para a lixeira)"
            if no_pj.get("md5Checksum") == _md5(caminho):
                svc.files().update(fileId=bpo_file_id, body={"trashed": True}, supportsAllDrives=True).execute()
                return "JÁ EXISTIA IGUAL NO PJ (cópia do BPO foi para a lixeira)"
            # diferente: atualiza o conteúdo (o Drive guarda a versão anterior)
            svc.files().update(fileId=no_pj["id"], media_body=_media(caminho), supportsAllDrives=True).execute()
            svc.files().update(fileId=bpo_file_id, body={"trashed": True}, supportsAllDrives=True).execute()
            return "SUBSTITUÍDO NO PJ (versão anterior fica no histórico do Drive)"

        return _bpo_para_pj(svc, caminho, bpo_file_id, bpo_id, pj_mes_id)
    no_pj = _arquivo_na_pasta(svc, caminho.name, pj_mes_id)
    if no_pj is None:
        novo = svc.files().create(body={"name": caminho.name, "parents": [pj_mes_id]},
                                  media_body=_media(caminho), fields="id,md5Checksum",
                                  supportsAllDrives=True).execute()
        if novo.get("md5Checksum") != _md5(caminho):
            raise RuntimeError("o arquivo criado no PJ não ficou idêntico: " + caminho.name)
        return "ENVIADO AO PJ"
    if no_pj.get("md5Checksum") == _md5(caminho):
        return "JÁ EXISTIA IGUAL NO PJ"
    svc.files().update(fileId=no_pj["id"], media_body=_media(caminho),
                       supportsAllDrives=True).execute()
    return "SUBSTITUÍDO NO PJ (versão anterior fica no histórico do Drive)"

# ── Registro Word (.docx) dos envios ao PJ ───────────────────────────

def _w_t(texto, negrito=False, cor=None, tam=None, italico=False):
    from xml.sax.saxutils import escape
    rpr = ("<w:b/>" if negrito else "") + ("<w:i/>" if italico else "")
    rpr += f'<w:color w:val="{cor}"/>' if cor else ""
    rpr += f'<w:sz w:val="{tam}"/><w:szCs w:val="{tam}"/>' if tam else ""
    return f'<w:r><w:rPr>{rpr}</w:rPr><w:t xml:space="preserve">{escape(texto)}</w:t></w:r>'


def _w_p(runs, antes=0, depois=80):
    return f'<w:p><w:pPr><w:spacing w:before="{antes}" w:after="{depois}"/></w:pPr>{runs}</w:p>'


def _w_link(rid, texto):
    from xml.sax.saxutils import escape
    return (f'<w:hyperlink r:id="{rid}"><w:r><w:rPr><w:color w:val="0563C1"/><w:u w:val="single"/></w:rPr><w:t xml:space="preserve">'
            f'{escape(texto)}</w:t></w:r></w:hyperlink>')


def _w_tabela(linhas, larguras):
    borda = "<w:tblBorders>" + "".join(f'<w:{x} w:val="single" w:sz="4" w:color="BFBFBF"/>'
                                       for x in ("top", "left", "bottom", "right", "insideH", "insideV")) + "</w:tblBorders>"
    grid = "".join(f'<w:gridCol w:w="{w}"/>' for w in larguras)

    def cel(conteudo, w, fundo):
        shd = f'<w:shd w:val="clear" w:color="auto" w:fill="{fundo}"/>' if fundo else ""
        return (f'<w:tc><w:tcPr><w:tcW w:w="{w}" w:type="dxa"/>{shd}<w:tcMar><w:top w:w="60" w:type="dxa"/><w:bottom w:w="60" w:type="dxa"/></w:tcMar></w:tcPr>'
                f'{conteudo}</w:tc>')

    return (f'<w:tbl><w:tblPr><w:tblW w:w="{sum(larguras)}" w:type="dxa"/>{borda}<w:tblLayout w:type="fixed"/></w:tblPr><w:tblGrid>'
            f'{grid}</w:tblGrid>'
            + "".join("<w:tr>" + "".join(cel(c, w, f) for (c, f), w in zip(l, larguras)) + "</w:tr>" for l in linhas)
            + "</w:tbl>")


_MESES_REG = ["Janeiro", "Fevereiro", "Março", "Abril", "Maio", "Junho",
              "Julho", "Agosto", "Setembro", "Outubro", "Novembro", "Dezembro"]


def _inicio_do_mes() -> float:
    """Início (timestamp) do dia 1º do mês atual. Os extratos do mês anterior são gerados a partir dessa data;
    um arquivo "MM - ..." salvo antes disso é de outro ano e não pode ser enviado nem contado."""
    from datetime import datetime
    return datetime.now().replace(day=1, hour=0, minute=0, second=0, microsecond=0).timestamp()


def _ordem_periodo(periodo: str):
    """'Setembro/2026' -> (2026, 9), para ordenar os meses (mais recente primeiro)."""
    try:
        mes, ano = periodo.split("/")
        return int(ano), _MESES_REG.index(mes.strip()) + 1
    except Exception:
        return 0, 0

def _gerar_registro_docx(empresa: str, banco: str, envios: list, pendencias: list = None) -> bytes:
    """envios: [{data, hora, periodo, caminho:[...], link, arquivos:[{nome, situacao}]}]
    pendencias: [{periodo, data, hora, situacao, faltou, motivo}] — no máximo uma por mês (a mais recente).
    O documento é organizado por mês (mais recente no topo): situação do mês, pendência e envios."""
    import io, json, zipfile
    from xml.sax.saxutils import escape
    pendencias = pendencias or []
    AZUL, CINZA, VERDE, AMARELO, CLARO = "1F4E79", "595959", "E2EFDA", "FFF2CC", "F2F2F2"
    VERMELHO_CLARO = "FCE4D6"
    # "do <empresa> - <banco>": nome do banco como aparece para o cliente; "PJ <cliente>": as duas
    # últimas pastas do caminho do envio mais recente (o cliente e a pasta do mês)
    banco_fmt = {"SANTANDER": "Santander", "BRADESCO": "Bradesco", "CAIXA ECONÔMICA": "Caixa Econômica",
                 "ITAU": "Itaú", "SICREDI": "Sicredi"}.get(banco, banco.title())
    ultimo = envios[-1]["caminho"] if envios and envios[-1].get("caminho") else []
    destino_pj = " - ".join(ultimo[-2:]) if len(ultimo) >= 2 else "do cliente"
    rels, corpo = [], [
        _w_p(_w_t(NOME_REGISTRO, True, AZUL, 36), depois=40),
        _w_p(_w_t(f"{empresa}  ·  {banco}", True, CINZA, 26), depois=40),
        _w_p(_w_t(f"Extratos levados da pasta do {empresa} - {banco_fmt} para a pasta do cliente no PJ "
                  f"{destino_pj}. Só são anotados os envios em que algo mudou (arquivo novo ou substituído). "
                  "Erros ficam anotados no mês até uma nova execução concluir o mês.",
                  italico=True, cor=CINZA, tam=18), depois=240),
    ]
    periodos = sorted({e.get("periodo", "") for e in envios} | {p["periodo"] for p in pendencias},
                      key=_ordem_periodo, reverse=True)
    i = 0
    for periodo in periodos:
        pend = [p for p in pendencias if p["periodo"] == periodo]
        envs = [e for e in envios if e.get("periodo", "") == periodo]
        if pend:
            nao_feito = pend[0]["situacao"].startswith("Não")
            status, cor = ("Pendente: não feito", "C00000") if nao_feito else ("Pendente: incompleto", "BF8F00")
        else:
            status, cor = "Concluído", "375623"
        corpo.append(_w_p(_w_t(periodo or "Período não informado", True, AZUL, 30) + _w_t(f"   —   {status}", True, cor, 24),
                          antes=240, depois=120))
        if pend:
            p = pend[0]
            cab = lambda txt: (_w_p(_w_t(txt, True, "FFFFFF", 19), depois=0), "C00000" if nao_feito else "BF8F00")
            fundo = VERMELHO_CLARO if nao_feito else AMARELO
            val = lambda txt: (_w_p(_w_t(txt, tam=19), depois=0), fundo)
            corpo.append(_w_p(_w_t("Erro / pendência (última execução)", True, cor, 22), depois=60))
            corpo.append(_w_tabela([[cab("Execução"), cab("Situação"), cab("O que faltou"), cab("Motivo")],
                                    [val(f"{p['data']} {p['hora']}"), val(p["situacao"]), val(p["faltou"]),
                                     val(p["motivo"])]], [1700, 1300, 2300, 3700]))
            corpo.append(_w_p("", depois=200))
        if envs:
            corpo.append(_w_p(_w_t("Envios ao PJ", True, "375623", 22), depois=60))
        for env in reversed(envs):
            rid = f"rLink{i}"
            i += 1
            rels.append(f'<Relationship Id="{rid}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink" Target="'
                        f'{escape(env["link"])}" TargetMode="External"/>')
            corpo.append(_w_p(_w_t(f"Envio de {env['data']} às {env['hora']}", True, AZUL, 26), antes=120, depois=100))
            caminho = "".join(_w_p(_w_t(("› " if j else "") + parte, tam=19), depois=0)
                              for j, parte in enumerate(env["caminho"]))
            rot = lambda txt: (_w_p(_w_t(txt, True, tam=19), depois=0), CLARO)
            corpo.append(_w_tabela([
                [rot("Período do extrato"), (_w_p(_w_t(env["periodo"], tam=19), depois=0), None)],
                [rot("Pasta no PJ"), (caminho, None)],
                [rot("Link"), (_w_p(_w_link(rid, f"Abrir a pasta {env['caminho'][-1]} no Google Drive"), depois=0), None)],
            ], [2300, 6700]))
            corpo.append(_w_p("", depois=60))
            linhas = [[(_w_p(_w_t("Arquivo", True, "FFFFFF", 19), depois=0), AZUL),
                       (_w_p(_w_t("Situação", True, "FFFFFF", 19), depois=0), AZUL)]]
            for a in env["arquivos"]:
                linhas.append([(_w_p(_w_t(a["nome"], tam=19), depois=0), None),
                               (_w_p(_w_t(a["situacao"], tam=19), depois=0),
                                VERDE if a["situacao"].startswith("Enviado") else AMARELO)])
            corpo.append(_w_tabela(linhas, [6300, 2700]))
            corpo.append(_w_p("", depois=360))
    return _empacotar_docx(corpo, rels, {"registro.json": json.dumps(
        {"empresa": empresa, "banco": banco, "envios": envios, "pendencias": pendencias}, ensure_ascii=False, indent=1)})

def _empacotar_docx(corpo: list, rels: list, extras: dict = None) -> bytes:
    """Monta o .docx (sem bibliotecas externas) a partir dos parágrafos/tabelas e dos links."""
    import io, zipfile
    ns = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
          'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"')
    doc = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document {ns}><w:body>' + "".join(corpo)
           + '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1134" w:right="1134" w:bottom="1134" w:left="1134" w:header="567" w:footer="567" w:gutter="0"/></w:sectPr></w:body></w:document>')
    pkg = "http://schemas.openxmlformats.org/package/2006"
    off = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    ct = "application/vnd.openxmlformats-officedocument.wordprocessingml"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml",
                   f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Types xmlns="{pkg}/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Default Extension="json" ContentType="application/json"/><Override PartName="/word/document.xml" ContentType="'
                   f'{ct}.document.main+xml"/><Override PartName="/word/styles.xml" ContentType="{ct}.styles+xml"/></Types>')
        z.writestr("_rels/.rels", f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="{pkg}/relationships"><Relationship Id="rId1" Type="'
                   f'{off}/officeDocument" Target="word/document.xml"/></Relationships>')
        z.writestr("word/_rels/document.xml.rels",
                   f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="{pkg}/relationships"><Relationship Id="rStyles" Type="'
                   f'{off}/styles" Target="styles.xml"/>' + "".join(rels) + "</Relationships>")
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml",
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:cs="Calibri"/><w:sz w:val="20"/><w:lang w:val="pt-BR"/></w:rPr></w:rPrDefault></w:docDefaults></w:styles>')
        for nome, conteudo in (extras or {}).items():
            z.writestr(nome, conteudo)
    return buf.getvalue()


def _ler_envios_docx(conteudo: bytes) -> list:
    return _ler_registro_docx(conteudo)[0]


def _ler_registro_docx(conteudo: bytes):
    """(envios, pendencias) do registro: usa o registro.json embutido; se ele sumiu (ex.: o documento foi
    editado e salvo pelo Google Drive), reconstrói lendo as tabelas do próprio documento."""
    import io, json, re, zipfile
    import xml.etree.ElementTree as ET
    try:
        z = zipfile.ZipFile(io.BytesIO(conteudo))
    except Exception:
        return [], []
    with z:
        if "registro.json" in z.namelist():
            try:
                d = json.loads(z.read("registro.json").decode("utf-8"))
                return d.get("envios", []), d.get("pendencias", [])
            except Exception:
                pass
        try:
            doc = ET.fromstring(z.read("word/document.xml"))
            rels = {}
            if "word/_rels/document.xml.rels" in z.namelist():
                for r in ET.fromstring(z.read("word/_rels/document.xml.rels")):
                    rels[r.get("Id")] = r.get("Target")
        except Exception:
            return [], []
    W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
    texto = lambda el: "".join(t.text or "" for t in el.iter(W + "t"))
    corpo = doc.find(W + "body")
    if corpo is None:
        return [], []
    envios, pendencias, atual, mes = [], [], None, ""
    for el in corpo:
        if el.tag == W + "p":
            t = texto(el)
            mm = re.match(r"\s*((?:%s)/\d{4})" % "|".join(_MESES_REG), t)
            if mm:
                mes, atual = mm.group(1), None
            m = re.match(r"\s*Envio de (\d{2}/\d{2}/\d{4}) às (\d{2}:\d{2})", t)
            if m:
                atual = {"data": m.group(1), "hora": m.group(2), "periodo": mes, "caminho": [], "link": "",
                         "arquivos": []}
                envios.append(atual)
        elif el.tag == W + "tbl" and atual is None:
            linhas = [[texto(c).strip() for c in tr.findall(W + "tc")] for tr in el.iter(W + "tr")]
            if len(linhas) >= 2 and linhas[0][:2] == ["Execução", "Situação"] and len(linhas[1]) >= 4:
                ex = linhas[1][0].split()
                pendencias.append({"periodo": mes, "data": ex[0] if ex else "", "hora": ex[1] if len(ex) > 1 else "",
                                   "situacao": linhas[1][1], "faltou": linhas[1][2], "motivo": linhas[1][3]})
        elif el.tag == W + "tbl" and atual is not None:
            for tr in el.iter(W + "tr"):
                cels = tr.findall(W + "tc")
                if len(cels) < 2:
                    continue
                rot, val = texto(cels[0]).strip(), cels[1]
                if rot == "Período do extrato":
                    atual["periodo"] = texto(val).strip()
                elif rot == "Pasta no PJ":
                    atual["caminho"] = [texto(p).strip().lstrip("›").strip()
                                        for p in val.iter(W + "p") if texto(p).strip()]
                elif rot == "Link":
                    h = val.find(".//" + W + "hyperlink")
                    if h is not None:
                        atual["link"] = rels.get(h.get(R + "id"), "")
                elif rot == "Arquivo":
                    continue
                elif rot:
                    atual["arquivos"].append({"nome": rot, "situacao": texto(val).strip()})
    envios.reverse()
    return envios, pendencias

def _registrar(svc, bpo_id: str, empresa: str, envio: dict = None, periodo: str = None, pendencia: dict = None):
    # ajuste-direto-pj-v1: sem BPO o registro fica na pasta de extratos do PJ ("SEM-BPO:<id da pasta>").
    if str(bpo_id).startswith("SEM-BPO"):
        if not str(bpo_id).startswith("SEM-BPO:"):
            return None
        bpo_id = str(bpo_id)[len("SEM-BPO:"):]
    def _registrar(svc, bpo_id, empresa, envio, periodo, pendencia):
        """Atualiza o 'Relatório de envios de extratos.docx' da pasta do BPO (um por empresa, acumulativo):
        envio -> acrescenta o envio;  periodo -> a pendência daquele mês passa a ser 'pendencia'
        (None = mês concluído: o erro anotado antes sai do registro). Só grava se algo mudou."""
        import tempfile
        existe = _arquivo_na_pasta(svc, REGISTRO_NOME, bpo_id)
        if not existe:
            antigo = _arquivo_na_pasta(svc, REGISTRO_NOME_ANTIGO, bpo_id)
            if antigo:
                svc.files().update(fileId=antigo["id"], body={"name": REGISTRO_NOME}, supportsAllDrives=True).execute()
                existe = antigo
        envios, pendencias = [], []
        if existe:
            envios, pendencias = _ler_registro_docx(
                svc.files().get_media(fileId=existe["id"], supportsAllDrives=True).execute())
        mudou = False
        if envio:
            envios.append(envio)
            mudou = True
        if periodo is not None:
            novas = [p for p in pendencias if p["periodo"] != periodo] + ([pendencia] if pendencia else [])
            chave = lambda lst: sorted(lst, key=lambda p: _ordem_periodo(p["periodo"]))
            mudou |= chave(novas) != chave(pendencias)
            pendencias = novas
        if not mudou:
            return False
        tmp = Path(tempfile.gettempdir()) / REGISTRO_NOME
        tmp.write_bytes(_gerar_registro_docx(empresa, BANCO_NOME, envios, pendencias))
        try:
            if existe:
                svc.files().update(fileId=existe["id"], media_body=_media(tmp), supportsAllDrives=True).execute()
            else:
                svc.files().create(body={"name": REGISTRO_NOME, "parents": [bpo_id]}, media_body=_media(tmp),
                                   fields="id", supportsAllDrives=True).execute()
        finally:
            try:
                tmp.unlink()
            except OSError:
                pass
        return True

    return _registrar(svc, bpo_id, empresa, envio, periodo, pendencia)

# (padrão no que saiu na tela, motivo legível) — o primeiro que aparecer vale
_MOTIVOS = [
    ('Senha de acesso bloqueada', 'senha bloqueada no banco (cadastrar novo usuário)'), ('Guardião não respondeu', 'o Guardião Itaú não respondeu (fechar o robô e o Chrome e rodar o Itaú de novo; se continuar, reiniciar o computador)'),
    ('iToken|#30horas|dispositivo de segurança', 'o banco pediu iToken / dispositivo de segurança'), ('Conta requer verificação|verificação/bloqueio', 'o banco pediu verificação (iToken / dispositivo de segurança)'),
    ('BLOQUEOU o acesso desta rede|Access Denied', 'o banco bloqueou o acesso desta rede (Access Denied)'), ('recusou o acesso|Não foi possível realizar a transação', 'o banco recusou o acesso ("Não foi possível realizar a transação")'),
    (r'reCAPTCHA falhou \d+x', 'o reCAPTCHA não foi resolvido'), ('Sessão encerrada persistente|Sessão encerrada após', 'o banco encerrou a sessão'),
    ('Login não confirmado|Falha no login', 'o login não foi confirmado (conferir usuário/senha da planilha)'), ('Cancelado|ESC×3', 'execução cancelada (ESC)'),
    ('Página de Aplicações não carregou', 'aplicações: a página do banco não carregou'), ('WinError 3|caminho especificado', 'o Windows não aceitou o caminho do arquivo (caminho longo demais)'),
    (r'Arquivo \.pdf não chegou|PDF/OFX do extrato CC não chegou', 'o banco não entregou o arquivo do extrato'), (r'Arquivo \.ofx não chegou', 'o banco não entregou o OFX'),
    ('Falha ao enviar', 'falha ao enviar ao Drive (conexão)'), (r'Erro[^:\n]*: Message:\s*$|TimeoutException', 'a página do banco demorou ou mudou (tempo esgotado)'),
]

_REL = {"atual": None, "linhas": {}, "inicio": {}}

class _CapturaTela:
    """Repete na tela tudo o que o robô escreve e guarda as linhas de cada empresa (para o relatório)."""
    def __init__(self, original):
        self._orig = original

    def write(self, s):
        if _REL["atual"] is not None:
            _REL["linhas"].setdefault(_REL["atual"], []).append(s)
        return self._orig.write(s)

    def flush(self):
        return self._orig.flush()

    def __getattr__(self, nome):
        return getattr(self._orig, nome)


if not isinstance(sys.stdout, _CapturaTela):
    sys.stdout = _CapturaTela(sys.stdout)
_REL["atual"] = "__inicio__"

def _ignoradas_planilha() -> dict:
    """{empresa: status} das linhas "[IGNORADO] Linha N: 'EMPRESA' — (status: )STATUS" da leitura da planilha."""
    import re
    texto = "".join(_REL["linhas"].get("__inicio__", []))
    return {m.group(1).strip(): m.group(2).strip()
            for m in re.finditer(r"\[IGNORADO\] Linha \d+: '([^']+)' — (?:status: )?([^\r\n]+)", texto)}


def _rel_comeca(nome: str, inicio: float):
    """Marca o início do processamento de uma empresa (a partir daqui o que sai na tela é dela)."""
    if not isinstance(sys.stdout, _CapturaTela):
        sys.stdout = _CapturaTela(sys.stdout)
    _REL["atual"] = nome
    _REL["inicio"].setdefault(nome, inicio)


def _motivo(texto: str, padrao_extra: str = "") -> str:
    import re
    for pad, txt in _MOTIVOS:
        if (not padrao_extra or re.search(padrao_extra, pad)) and re.search(pad, texto, re.MULTILINE):
            return txt
    erros = [l.strip(" ✗⚠") for l in texto.splitlines() if "✗" in l and l.strip(" ✗")]
    return erros[-1][:160] if erros else "motivo não identificado (ver a janela do robô)"


def _situacao_empresa(nome: str, empresa_dir: Path, mm: str, envio_ativo: bool):
    """(situacao, resumo do que foi feito, o que faltou, motivo) de uma empresa processada."""
    import re
    texto = "".join(_REL["linhas"].get(nome, []))
    # só a última tentativa conta para o motivo
    ultima = re.split(r"↻ |entrando de novo para tentar mais uma vez|tentando de novo em", texto)[-1]
    # arquivos do mês gravados nesta execução
    desde = min(_REL["inicio"].get(nome, 0) - 5, _inicio_do_mes())
    arqs = []
    try:
        arqs = [p for p in empresa_dir.rglob("*") if p.is_file() and p.name.startswith(f"{mm} - ")
                and p.stat().st_mtime >= desde]
    except Exception:
        pass

    tipo = lambda p: p.name.upper()
    cc = [p for p in arqs if re.match(r"\d\d - EXTRATOS? BANC[AÁ]RIOS? CC", tipo(p))]
    cc_pdf = any(p.suffix.lower() == ".pdf" for p in cc)
    cc_ofx = any(p.suffix.lower() == ".ofx" for p in cc)
    inv = [p for p in arqs if re.match(r"\d\d - EXTRATOS? INVESTIMENTOS? - (?!\(SEM INVESTIMENTO\))", tipo(p))]
    sem_lanc = "sem lançamentos" in texto.lower()
    logou = bool(re.search("Login OK|Login confirmado", texto))
    if not logou:
        m = _motivo(ultima)
        if m.startswith("motivo não identificado"):
            m = "o login não foi confirmado (conferir usuário/senha da planilha)"
        return "Não feito", "", "tudo (não entrou no banco)", m
    faltou, motivos = [], []
    if not cc_pdf and not sem_lanc:
        faltou.append("extrato CC (PDF)")
    if not cc_ofx and not sem_lanc:
        faltou.append("extrato CC (OFX)")
    if faltou:
        motivos.append(_motivo(ultima))

    sem_inv = bool(re.search("'Saldo / Extrato' não encontrado|sem 'Investimentos'|Sem 'Aplicações", ultima))
    if re.search("Erro Invest|Página de Aplicações não carregou", ultima):
        faltou.append("investimentos")
        motivos.append(_motivo(ultima, "Aplica|WinError|Message"))
    enviou = re.search("ENVIADO AO PJ|SUBSTITUÍDO NO PJ|JÁ EXISTIA IGUAL|Nada mudou no PJ", ultima)
    if arqs and envio_ativo and not enviou:
        faltou.append("envio ao PJ")
        motivos.append(_motivo(ultima, "Falha ao enviar"))
    feito = []
    if cc_pdf or cc_ofx:
        feito.append("CC (" + "+".join(x for x, ok in (("PDF", cc_pdf), ("OFX", cc_ofx)) if ok) + ")")
    elif sem_lanc:
        foto = any("SEM MOVIMENTAÇÃO" in tipo(p) or "SEM MOVIMENTACAO" in tipo(p) for p in arqs)
        feito.append("CC sem lançamentos no mês" + (" (foto da tela salva)" if foto else ""))
    if inv:
        feito.append(f"{len(inv)} investimento(s)")
    elif sem_inv or any("(SEM INVESTIMENTO)" in tipo(p) for p in arqs):
        feito.append("sem investimento")
    if envio_ativo and enviou:
        feito.append("enviado ao PJ")
    if not faltou:
        return "Concluído", ", ".join(feito), "", ""
    motivo = "; ".join(dict.fromkeys(motivos))
    return ("Incompleto" if arqs else "Não feito"), ", ".join(feito), ", ".join(faltou), motivo


def _relatorio_final(svc, empresas, banco_dir: Path, mm: str, aaaa: str, destinos: dict, sem_pasta: list):
    """Mostra o relatório da execução e anota/limpa a pendência do mês no registro Word de cada empresa."""
    from datetime import datetime
    _REL["atual"] = None
    agora = datetime.now()
    periodo = f"{_MESES_REG[int(mm) - 1]}/{aaaa}"
    grupos = {"Concluído": [], "Incompleto": [], "Não feito": []}
    for emp in empresas:
        nome = emp.nome
        dest = destinos.get(nome, {})
        if nome in sem_pasta:
            grupos["Não feito"].append((nome, "", "tudo", f"pasta do cliente não encontrada no Drive ({dest.get('motivo', '?')})"))
            continue
        if nome not in _REL["inicio"]:
            grupos["Não feito"].append((nome, "", "tudo", "não processada (a execução parou antes desta empresa)"))
            continue
        sit, feito, faltou, motivo = _situacao_empresa(nome, banco_dir / nome, mm, svc is not None and bool(dest.get("pj_id")))
        grupos[sit].append((nome, feito, faltou, motivo))
        if svc is not None and dest.get("bpo_id"):
            pend = None if sit == "Concluído" else {"periodo": periodo, "data": f"{agora:%d/%m/%Y}", "hora": f"{agora:%H:%M}",
                                                    "situacao": sit, "faltou": faltou, "motivo": motivo}
            try:
                _registrar(svc, dest["bpo_id"], dest["bpo_desc"].split(" / ")[1], periodo=periodo, pendencia=pend)
            except Exception as e:
                print(f"  ⚠ Não consegui atualizar o registro de '{nome}': {e}")

    print("\n" + "=" * 60)
    print(f"RELATÓRIO DA EXECUÇÃO — {BANCO_NOME} — {agora:%d/%m/%Y %H:%M} (extratos {mm}-{aaaa})")
    print("=" * 60)

    for sit, icone in (("Concluído", "✓ CONCLUÍDAS"), ("Incompleto", "⚠ INCOMPLETAS"), ("Não feito", "✗ NÃO FEITAS")):
        print(f"\n{icone} ({len(grupos[sit])})")
        for nome, feito, faltou, motivo in grupos[sit]:
            print(f"   • {nome}" + (f" — {feito}" if feito else ""))
            if faltou and sit == "Incompleto":
                print(f"       Faltou: {faltou}")
            if motivo:
                print(f"       Motivo: {motivo}")
    if svc is not None:
        print(f"\n(Pendências anotadas no '{REGISTRO_NOME}' de cada empresa, na pasta de extratos do PJ; meses concluídos tiveram o erro anterior removido.)")

    try:
        _salvar_resultado_execucao(grupos, mm, aaaa, agora)
    except Exception as e:
        print(f"  ⚠ Não consegui guardar o resultado para o relatório geral: {e}")
    return grupos


def _salvar_resultado_execucao(grupos: dict, mm: str, aaaa: str, agora):
    """Guarda o resultado desta execução em '<pasta dos robôs>/relatorios_execucao/AAAA-MM/<BANCO>.json',
    usado no relatório geral do mês. Empresa por empresa, a execução mais recente substitui a anterior."""
    import json
    pasta = _DIR.parent / "relatorios_execucao" / f"{aaaa}-{mm}"
    pasta.mkdir(parents=True, exist_ok=True)
    arq = pasta / f"{BANCO_NOME}.json"
    dados = {"banco": BANCO_NOME, "periodo": f"{_MESES_REG[int(mm) - 1]}/{aaaa}", "empresas": {}}
    if arq.exists():
        try:
            antigo = json.loads(arq.read_text(encoding="utf-8"))
            dados["empresas"] = antigo.get("empresas", {})
            if "ignoradas" in antigo:
                dados["ignoradas"] = antigo["ignoradas"]
        except Exception:
            pass
    for sit, lista in grupos.items():
        for nome, feito, faltou, motivo in lista:
            dados["empresas"][nome] = {"situacao": sit, "feito": feito, "faltou": faltou, "motivo": motivo,
                                       "quando": f"{agora:%d/%m/%Y %H:%M}"}
    ignoradas = _ignoradas_planilha()
    if ignoradas or "--todas" in sys.argv:
        dados["ignoradas"] = ignoradas
    dados["atualizado"] = f"{agora:%d/%m/%Y %H:%M}"
    arq.write_text(json.dumps(dados, ensure_ascii=False, indent=1), encoding="utf-8")


def _subpasta_pj(svc, parent_id: str, nome: str) -> str:
    """Subpasta dentro da pasta do mês no PJ (cria se não existir)."""
    for s in _drive_subpastas(svc, parent_id):
        if _sem_espaco(s["name"]) == _sem_espaco(nome):
            return s["id"]
    pid = svc.files().create(body={"name": nome, "mimeType": _FOLDER, "parents": [parent_id]},
                             fields="id", supportsAllDrives=True).execute()["id"]
    print(f"    + subpasta criada no Drive: {nome}")
    return pid


def _enviar_extratos_cliente(svc, empresa_dir: Path, dest: dict, mm: str, aaaa: str, desde: float):
    """BPO → PJ, um arquivo por vez: sobe para o BPO, leva para o PJ (mantendo subpastas dentro
    da pasta do mês), tira do BPO; no fim anota o envio no registro Word (só se algo mudou)."""
    from datetime import datetime
    arquivos = sorted(p for p in empresa_dir.rglob("*")
                      if p.is_file() and p.name.startswith(f"{mm} - ")
                      and p.suffix.lower() in (".pdf", ".ofx", ".txt", ".png")
                      and p.stat().st_mtime >= min(desde - 5, _inicio_do_mes()))
    if not arquivos:
        print("  ⚠ Nenhum extrato deste mês para enviar ao Drive")
        return
    pj_mes = _pasta_mes(svc, dest["pj_id"], mm, aaaa)
    destino_txt = f"{dest['pj_desc']} / {mm}-{aaaa}"
    link = f"https://drive.google.com/drive/folders/{pj_mes}"
    print(f"  → Envio direto ao PJ · {dest['bpo_desc']}")
    print(f"  → Enviando ao PJ: {destino_txt}")
    mudancas, pastas = [], {(): pj_mes}
    for arq in arquivos:
        rel = arq.parent.relative_to(empresa_dir).parts
        for n in range(1, len(rel) + 1):
            if rel[:n] not in pastas:
                pastas[rel[:n]] = _subpasta_pj(svc, pastas[rel[:n - 1]], rel[n - 1])
        bpo_file = _subir_bpo(svc, arq, dest["bpo_id"])
        acao = _bpo_para_pj(svc, arq, bpo_file, dest["bpo_id"], pastas[rel])
        nome_exib = " / ".join(rel + (arq.name,))
        print(f"      • {nome_exib}: {acao}")
        if acao.startswith("ENVIADO"):
            mudancas.append({"nome": nome_exib, "situacao": "Enviado ao PJ"})
        elif acao.startswith("SUBSTITUÍDO"):
            mudancas.append({"nome": nome_exib,
                             "situacao": "Substituído no PJ (a versão anterior fica no histórico do Drive)"})
    if not mudancas:
        print("  → Nada mudou no PJ — registro não alterado")
        return
    agora = datetime.now()
    meses = ["Janeiro", "Fevereiro", "Março", "Abril", "Maio", "Junho",
             "Julho", "Agosto", "Setembro", "Outubro", "Novembro", "Dezembro"]
    envio = {"data": f"{agora:%d/%m/%Y}", "hora": f"{agora:%H:%M}", "periodo": f"{meses[int(mm) - 1]}/{aaaa}",
             "caminho": destino_txt.split(" / "), "link": link, "arquivos": mudancas}
    _registrar(svc, dest["bpo_id"], dest["bpo_desc"].split(" / ")[1], envio)
    print(f"  → Relatório de envios atualizado no PJ: {REGISTRO_NOME}")


def _enviar_com_retentativa(svc, empresa_dir: Path, dest: dict, mm: str, aaaa: str, desde: float, nome: str,
                            tentativas: int = 3):
    """Envio ao Drive com novas tentativas se a conexão cair (repetir não duplica: o que já foi fica igual)."""
    for n in range(1, tentativas + 1):
        try:
            _enviar_extratos_cliente(svc, empresa_dir, dest, mm, aaaa, desde)
            return
        except Exception as e:
            if n == tentativas:
                print(f"  ⚠ Falha ao enviar '{nome}' pro Drive: {e}")
                return
            print(f"  ⚠ Falha ao enviar pro Drive ({e.__class__.__name__}) — tentando de novo em {10 * n}s...")
            time.sleep(10 * n)


def _mes_anterior_drive():
    """(MM, AAAA) do mês anterior — período dos extratos."""
    from datetime import date
    hoje = date.today()
    ano, mes = (hoje.year - 1, 12) if hoje.month == 1 else (hoje.year, hoje.month - 1)
    return f"{mes:02d}", str(ano)


# ── Login: novas tentativas quando o banco pede iToken/verificação ───

TENTATIVAS_ITOKEN = 3
_login_itau_original = ItauSession.login_completo


def _login_itau_com_novas_tentativas(self, empresa, *args, **kwargs):
    for n in range(1, TENTATIVAS_ITOKEN + 1):
        if _login_itau_original(self, empresa, *args, **kwargs):
            return True
        try:
            url = self.driver.current_url
            texto = self.driver.execute_script("return document.body ? document.body.innerText : ''") or ""
        except Exception:
            url, texto = "", ""
        # Guardião travado: a página fica em "Aguarde o conteúdo ser carregado" sem pedir iToken
        if ("30horas" in url and "Aguarde o conteúdo ser carregado" in texto
                and "iToken" not in texto):
            print("  ⚠ O Guardião não respondeu (página 'Aguarde o conteúdo ser carregado')")
            if n < TENTATIVAS_ITOKEN:
                print("  ↻ Esperando 60s para o Guardião se recuperar...")
                time.sleep(60)
        if n == TENTATIVAS_ITOKEN or not any(k in url for k in ("30horas", "verificac", "bloqueado", "blocked")):
            return False
        print(f"  ↻ O banco pediu iToken/verificação — nova tentativa {n + 1}/{TENTATIVAS_ITOKEN} em 30s...")
        try:
            self.logout()
        except Exception:
            pass
        time.sleep(30)
    return False


ItauSession.login_completo = _login_itau_com_novas_tentativas


def _limpar_ofx_itau(empresa_dir, mm: str, desde: float):
    """O OFX que o robô baixa do Itaú traz linhas de saldo como se fossem créditos ("SALDO ANTERIOR",
    "SALDO TOTAL DISPONÍVEL DIA", "SALDO MOVIMENTAÇÃO CONTA", "SALDO APLIC. AUT." — 64 no de set/2026 da AGRAPET).
    Os OFX que a equipe baixava à mão não têm essas linhas, e o sistema contábil as leria como entradas de dinheiro."""
    import re
    for arq in Path(empresa_dir).rglob(f"{mm} - *.ofx"):
        if arq.stat().st_mtime < min(desde - 5, _inicio_do_mes()):
            continue
        t = arq.read_bytes().decode("latin-1")
        n = 0

        def tira(m):
            nonlocal n
            if re.search(r"<MEMO>\s*SALDO (ANTERIOR|TOTAL DISPON|MOVIMENTA|APLIC)", m.group(0)):
                n += 1
                return ""
            return m.group(0)
        novo = re.sub(r"[ \t]*<STMTTRN>.*?</STMTTRN>[ \t]*\r?\n?", tira, t, flags=re.S)
        if not n:
            continue
        arq.write_bytes(novo.encode("latin-1"))
        print(f"  → OFX: {n} linha(s) de saldo retirada(s) (não são lançamentos) — {arq.name}")


# ── Listener ESC × 3 ─────────────────────────────────────────────────

def _iniciar_cancelamento(stop_event: threading.Event):
    try:
        from pynput import keyboard as kb
        esc_times = []

        def on_press(key):
            nonlocal esc_times
            if key == kb.Key.esc:
                agora = time.time()
                esc_times = [t for t in esc_times if agora - t < 1.2]
                esc_times.append(agora)
                if len(esc_times) >= 3:
                    stop_event.set()
                    return False

        listener = kb.Listener(on_press=on_press)
        listener.start()
        stop_event.wait()
        try:
            listener.stop()
        except Exception:
            pass
    except ImportError:
        pass


# ── Seleção de empresas ───────────────────────────────────────────────

def _selecionar_empresas(empresas):
    print("\nEmpresas disponíveis:\n")
    for i, e in enumerate(empresas):
        print(f"  [{i:>2}] {e.nome}")
    print("\nDigite os índices (ex: 0,3,5 ou 2-7 ou mix 0,2-5,9)")
    escolha = input("Enter = todas: ").strip()
    if not escolha:
        return list(empresas)
    import re as _re
    escolha = _re.sub(r"[^\d,\-]", "", escolha)
    selecionados = set()
    for parte in escolha.split(","):
        parte = parte.strip()
        if not parte:
            continue
        if "-" in parte:
            a, b = parte.split("-", 1)
            try:
                selecionados.update(range(int(a), int(b) + 1))
            except ValueError:
                print(f"  Ignorado (inválido): '{parte}'")
        elif parte.isdigit():
            selecionados.add(int(parte))
        else:
            print(f"  Ignorado (inválido): '{parte}'")
    resultado = [empresas[i] for i in sorted(selecionados) if 0 <= i < len(empresas)]
    if not resultado:
        print("Nenhuma empresa selecionada — saindo.")
        sys.exit(0)
    return resultado


# ── Main ──────────────────────────────────────────────────────────────

def main():
    # ajuste-direto-pj-v1: sem pastas no BPO (vai direto ao PJ) e registro na pasta de extratos do PJ.
    # O 'main' original fica aqui dentro e é chamado no fim.
    g = globals()
    g["_AJUSTE"] = "ajuste-direto-pj-v1"
    _orig_sub = g["_drive_subpastas"]

    def _drive_subpastas(svc, pid):
        if pid == PASTA_BPO_ID:
            return []
        return _orig_sub(svc, pid)
    g["_drive_subpastas"] = _drive_subpastas

    class _SemDrive(Exception):
        pass

    def _relatorio_sem_drive():
        raise _SemDrive("")
    g["_relatorio_sem_drive"] = _relatorio_sem_drive
    g["NOME_REGISTRO"] = "EXTRATOS BANCÁRIOS DOS CLIENTES"

    def main():
        print("=" * 60)
        print("EMISSÃO DE EXTRATOS — ITAÚ EMPRESAS PJ")
        print("  CC (PDF + OFX) + Aplicações Automáticas (PDF) — por empresa")
        print("Pressione  ESC × 3  a qualquer momento para cancelar.")
        print("=" * 60)

        print("\n[1/3] Lendo empresas da planilha Google Sheets...")
        try:
            empresas = ler_empresas_itau()
        except FileNotFoundError as e:
            print(f"\nERRO: {e}")
            sys.exit(1)

        if not empresas:
            print("Nenhuma empresa válida encontrada.")
            sys.exit(0)

        print(f"\n{len(empresas)} empresa(s) encontrada(s).")

        # ── Modo de execução ──────────────────────────────────────────
        print("\nModo de execução:")
        print("  [1] Processar TODAS as empresas")
        print("  [2] Selecionar empresas específicas")
        if "--todas" in sys.argv:
            print("\nEscolha [1/2] (Enter = 1): 1  (automático — execução agendada)")
            modo = "1"
        else:
            modo = input("\nEscolha [1/2] (Enter = 1): ").strip()
        if modo == "2":
            empresas = _selecionar_empresas(empresas)

        print(f"\n{len(empresas)} empresa(s) para processar.\n")

        # ── Cria pastas antes de começar ──────────────────────────────
        print("[2/3] Criando pastas de destino...")
        BANCO_DIR.mkdir(parents=True, exist_ok=True)
        for emp in empresas:
            pasta = BANCO_DIR / emp.nome
            if not pasta.exists():
                pasta.mkdir(parents=True, exist_ok=True)
                print(f"  + Criada: {pasta}")
            else:
                print(f"  ✓ Já existe: {pasta}")
        print()

        stop_event = threading.Event()
        threading.Thread(target=_iniciar_cancelamento, args=(stop_event,),
                         daemon=True).start()

        mm, _, _ = _mes_anterior()

        # Drive: período dos extratos (mês anterior)
        mm_drive, aaaa_drive = _mes_anterior_drive()
        try:
            drive_service = criar_service()
        except Exception as e:
            print(f"  ⚠ Não foi possível conectar ao Google Drive ({e}) — uploads serão pulados.")
            drive_service = None

        # Confere as pastas dos clientes no Drive antes de entrar no banco
        destinos = {}
        sem_pasta_drive = []
        if drive_service is not None:
            print(f"Conferindo as pastas dos clientes no Drive (extratos {mm_drive}-{aaaa_drive})...")
            destinos, drive_service = _conferir_destinos(drive_service, empresas, aaaa_drive)
            for emp in empresas:
                if drive_service is None:
                    break
                d = destinos.get(emp.nome, dict(pj_id=None, motivo="?"))
                if d["pj_id"]:
                    print(f"  ✓ {emp.nome}\n      Relat → {d['bpo_desc']}\n      PJ  → {d['pj_desc']} / {mm_drive}-{aaaa_drive}")
                else:
                    print(f"  ✗ {emp.nome}\n      → pasta do cliente não encontrada no Drive ({d['motivo']})")
            print()
            if drive_service is not None:
                sem_pasta_drive = [e.nome for e in empresas if not destinos.get(e.nome, {}).get("pj_id")]
                if len(empresas) == 1 and sem_pasta_drive:
                    print(f"✗ Cliente não encontrado no Drive: {empresas[0].nome}")
                    sys.exit(0)

        driver = criar_driver(download_dir=str(BANCO_DIR))
        resultados = {"ok": [], "verificacao": [], "erro_login": [], "erro_extrato": []}
        sessao = ItauSession(driver)

        # ── Processamento ────────────────────────────────────────────
        print("[3/3] Iniciando processamento...\n")

        try:
            for i, empresa in enumerate(empresas, start=1):

                if stop_event.is_set():
                    print("\n⛔  Cancelado (ESC×3). Encerrando...")
                    break

                print(f"\n[{i}/{len(empresas)}] {empresa.nome}")
                print("-" * 50)
                if empresa.nome in sem_pasta_drive:
                    print("  ✗ Pasta do cliente não encontrada no Drive — pulando para a próxima")
                    continue
                inicio = time.time()
                _rel_comeca(empresa.nome, inicio)

                # ── Login ────────────────────────────────────────────
                logado = sessao.login_completo(empresa)
                if not logado:
                    # Detecta tela de verificação (iToken etc.)
                    try:
                        url_atual = driver.current_url
                    except Exception:
                        url_atual = ""
                    if any(k in url_atual for k in ("30horas", "verificac", "bloqueado", "blocked")):
                        print("  ⚠ Conta requer verificação — pulando")
                        resultados["verificacao"].append(empresa.nome)
                    else:
                        resultados["erro_login"].append(empresa.nome)
                    sessao.logout()
                    continue
                print("  ✓ Login OK")

                if stop_event.is_set():
                    print("\n⛔  Cancelado após login.")
                    break

                empresa_dir = BANCO_DIR / empresa.nome
                exc_holder = [None]

                def _rodar(emp=empresa, edir=empresa_dir):
                    for _tent in (1, 2):
                        try:
                            extrato_gravado(
                                driver=driver,
                                empresa_nome=emp.nome,
                                mm=mm,
                                output_dir=edir,
                                download_dir=BANCO_DIR,
                            )
                            exc_holder[0] = None
                            return
                        except Exception as e:
                            exc_holder[0] = e
                            if _tent == 2 or stop_event.is_set():
                                return
                            print(f"  ⚠ Erro no extrato ({e.__class__.__name__}) — entrando de novo para tentar mais uma vez...")
                            try:
                                sessao.logout()
                            except Exception:
                                pass
                            if not sessao.login_completo(emp):
                                return

                t = threading.Thread(target=_rodar, daemon=True)
                t.start()

                while t.is_alive():
                    if stop_event.is_set():
                        print("\n⛔  ESC×3 — interrompendo...")
                        try:
                            driver.quit()
                        except Exception:
                            pass
                        t.join(timeout=3)
                        sys.exit(0)
                    time.sleep(0.2)

                if exc_holder[0]:
                    err_msg = str(exc_holder[0])
                    print(f"  ✗ Erro: {err_msg}")
                    if isinstance(exc_holder[0], InvalidSessionIdException) or \
                            "invalid session id" in err_msg.lower():
                        print("  ⚠ Chrome travou (sessão inválida) — recriando navegador...")
                        resultados["erro_extrato"].append(empresa.nome)
                        try:
                            driver.quit()
                        except Exception:
                            pass
                        time.sleep(2)
                        driver = criar_driver(download_dir=str(BANCO_DIR))
                        sessao = ItauSession(driver)
                        continue
                    if any(k in err_msg.lower() for k in ("bloqueado", "verificac", "blocked", "30horas")):
                        print("  ⚠ Classificado como verificação/bloqueio")
                        resultados["verificacao"].append(empresa.nome)
                    else:
                        resultados["erro_extrato"].append(empresa.nome)
                else:
                    resultados["ok"].append(empresa.nome)
                    print(f"  → Extratos em: {empresa_dir}")
                _limpar_ofx_itau(empresa_dir, mm_drive, inicio)

                if drive_service is not None and destinos.get(empresa.nome, {}).get("pj_id"):
                    _enviar_com_retentativa(drive_service, empresa_dir, destinos.get(empresa.nome, {}),
                                            mm_drive, aaaa_drive, inicio, empresa.nome)

                try:
                    sessao.logout()
                except InvalidSessionIdException:
                    print("  ⚠ Sessão morreu no logout — recriando navegador...")
                    try:
                        driver.quit()
                    except Exception:
                        pass
                    time.sleep(2)
                    driver = criar_driver(download_dir=str(BANCO_DIR))
                    sessao = ItauSession(driver)

        finally:
            try:
                driver.quit()
            except Exception:
                pass

        # ── Relatório da execução ────────────────────────────────────
        try:
            _relatorio_final(drive_service, empresas, BANCO_DIR, mm_drive, aaaa_drive, destinos, sem_pasta_drive)
        except Exception as e:
            print(f"  ⚠ Não consegui montar o relatório da execução: {e}")

        # ── Resumo ───────────────────────────────────────────────────
        print("\n" + "=" * 60)
        print("RESUMO FINAL")
        print("=" * 60)
        print(f"  OK              : {len(resultados['ok'])}")
        print(f"  Verificação/Blo.: {len(resultados['verificacao'])}")
        print(f"  Erro login      : {len(resultados['erro_login'])}")
        print(f"  Erro extrato    : {len(resultados['erro_extrato'])}")
        if sem_pasta_drive:
            print(f"  Sem pasta no Drive: {len(sem_pasta_drive)}")
        for cat, lst in [("VERIFICAÇÃO / BLOQUEIO", resultados["verificacao"]),
                         ("ERRO LOGIN", resultados["erro_login"]),
                         ("ERRO EXTRATO", resultados["erro_extrato"]),
                         ("SEM PASTA DO CLIENTE NO DRIVE", sem_pasta_drive)]:
            if not lst:
                continue
            print(f"\n{cat}:")
            for n in lst:
                print(f"  - {n}")
        print(f"\nExtratos em: {BANCO_DIR}")
        print("=" * 60)

        notificar_resumo("ITAÚ", resultados)

    return main()


if __name__ == "__main__":
    main()
