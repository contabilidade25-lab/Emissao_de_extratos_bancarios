"""
Ponto de entrada — Santander Net Empresa PJ.

Fluxo completo:
  1. Lê empresas da planilha Google Sheets (colunas I–M)
  2. Cria pastas Downloads/{empresa}/ para todas as empresas
  3. Para cada empresa:
       Login (Ag + Conta + Usuário + Senha)
       Extrato CC  → PDF + OFX
       Investimento → PDF (pula se empresa não tiver)
       Tudo salvo em Downloads/{empresa}/

Cancelamento: pressione ESC × 3 rápido a qualquer momento para parar.

Tentativas (v2): se o login, o extrato ou o download do PDF/OFX falhar, repete o
processo da empresa até 3 vezes (pausa de 30 s e 60 s, com um Chrome novo).
O aviso "Não foi possível realizar a transação" no login também é repetido
(até 3 vezes). Para tudo se o banco bloquear a rede ("Access Denied").

Drive (v3): os extratos do mês sobem para "6-BPO… / EMPRESA / SANTANDER", depois
são movidos para a pasta do cliente em "2-PJ COM ASSESSORIA MENSAL": cliente /
EX-AAAA / DEPTO BPO FINANCEIRO… / CONTAS A PAGAR / MOV. FINANCEIRO E EXTRATOS
BANCÁRIOS / MM-AAAA (cria só a pasta MM-AAAA) e saem do BPO; no BPO fica o
"REGISTRO DE ENVIOS AO PJ.txt" com o caminho e o link de destino. As pastas são
conferidas antes de entrar no banco; se faltarem, pula (em lote) ou encerra (uma
empresa só). Igual no PJ: não mexe; diferente: substitui.
"""

import sys
import os
import time
import threading
from pathlib import Path
from dotenv import load_dotenv

from notificacao import notificar_resumo

from santander_login           import criar_driver, SantanderSession
from sheets_santander          import ler_empresas_santander
from santander_extrato_gravado import extrato_gravado, _mes_anterior
import santander_extrato_gravado as _extrato_mod
from drive_upload               import criar_service

_DIR      = Path(sys.executable).parent if getattr(sys, 'frozen', False) else Path(__file__).parent
load_dotenv(_DIR / ".env")

DOWNLOADS  = Path.home() / "Downloads"           # raiz
BANCO_DIR  = DOWNLOADS / "SANTANDER"             # Downloads/SANTANDER/

TENTATIVAS = 3            # tentativas por empresa (login + extrato + download)
PAUSAS     = (30, 60)     # pausa antes da 2ª e da 3ª tentativa (segundos)
TENTATIVAS_DRIVE = 3      # tentativas de conferir as pastas no Drive


def _navegador_vivo(driver) -> bool:
    try:
        driver.current_url
        return True
    except Exception:
        return False


def _bloqueio_rede(driver) -> bool:
    """Página "Access Denied" do Akamai (bloqueio da rede pelo banco)."""
    try:
        src = driver.page_source
        return "Access Denied" in src and ("edgesuite" in src or "Reference #" in src)
    except Exception:
        return False


def _recusa_banco(driver) -> bool:
    """Aviso visível "Não foi possível realizar a transação"."""
    try:
        for el in driver.find_elements("xpath", "//*[contains(normalize-space(.),'Não foi possível realizar')]"):
            if el.is_displayed():
                return True
    except Exception:
        pass
    return False


def _cc_baixado(empresa_dir: Path, desde: float) -> bool:
    """PDF e OFX do extrato CC chegaram na pasta durante esta tentativa."""
    exts = set()
    try:
        for p in empresa_dir.iterdir():
            if p.is_file() and " CC " in p.name.upper() \
                    and p.stat().st_mtime >= desde - 5:
                exts.add(p.suffix.lower())
    except OSError:
        return False
    return ".pdf" in exts and ".ofx" in exts


def _esperar(segundos: float, stop_event: threading.Event):
    fim = time.time() + segundos
    while time.time() < fim and not stop_event.is_set():
        time.sleep(0.2)


PASTA_CLIENTES_ID = "1xUGif81oJyCC5FAiHZcRq-5_4QHLi8Vr"
NOME_PJ = "2-PJ COM ASSESSORIA MENSAL"

RAIZES_PJ = [(PASTA_CLIENTES_ID, NOME_PJ), ("0AMcMmXbGbN3oUk9PVA", "2-PJ COM ASSESSORIA MENSAL-IMUNE")]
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
BANCO_NOME = "SANTANDER"
REGISTRO_NOME = "Relatório de envios de extratos - SANTANDER.docx"
REGISTRO_NOME_ANTIGO = "REGISTRO DE ENVIOS AO PJ.docx"
ARQ_EXCECOES = "pastas_drive.json"
_FOLDER = "application/vnd.google-apps.folder"
_EXTRA_DRIVE = dict(supportsAllDrives=True, includeItemsFromAllDrives=True)
_IGNORAR = {"A", "E", "S", "DA", "DE", "DO", "EM", "ME", "SA", "SS", "DAS", "DOS", "EPP", "MEI", "SOC", "LTDA", "EIRELI", "SOCIEDADE"}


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
        r = svc.files().list(
            q=f"'{_q(pid)}' in parents and mimeType='{_FOLDER}' and trashed=false",
            fields="nextPageToken, files(id,name)", pageSize=1000, pageToken=tok, **_EXTRA_DRIVE,
        ).execute()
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


def _pontuar(empresa: str, pasta: str) -> float:
    casa = lambda p, e: e == p or (len(p) >= 3 and e.startswith(p))
    te = [w for w in _palavras(empresa) if w not in _IGNORAR]
    tp = [w for w in _palavras(_nucleo_pasta(pasta)) if w not in _IGNORAR]
    if not te or not tp or not casa(tp[0], te[0]):
        return 0.0
    usados, acertos = set(), 0
    for w in tp:
        for j, e in enumerate(te):
            if j not in usados and casa(w, e):
                usados.add(j)
                acertos += 1
                break
    return acertos / len(tp)


EXCECOES_PADRAO = {"ASSOCIAÇÃO MÉDICA DO AMAZONAS": "ISENTO - AMA-ASS. MÉD. DO AMAZ"}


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
    notas = sorted(((_pontuar(empresa_nome, p["name"]), p) for p in pastas),
                   key=lambda x: x[0], reverse=True)
    notas = [n for n in notas if n[0] > 0]
    if not notas or notas[0][0] < 0.6:
        return None, "nenhuma pasta com nome correspondente"
    if len(notas) > 1 and notas[1][0] > notas[0][0] - 0.25:
        return None, f"mais de uma pasta parecida ({notas[0][1]['name']} | {notas[1][1]['name']})"
    return notas[0][1], "automático"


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
            # a pasta pode estar um nível abaixo (ex.: uma pasta da MATRIZ / FILIAL)
            netos = [(s, n) for s in subs for n in _drive_subpastas(svc, s["id"]) if regra(_sem_espaco(n["name"]))]
            if len(netos) > 1:
                # mais de um: fica com o da MATRIZ, se for só um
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
    return "SEM-BPO", nome_pj + " / " + BANCO_NOME


def _localizar_destinos(svc, empresas, aaaa: str) -> dict:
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

    destinos = __import__("types").FunctionType(_localizar_destinos.__code__, globals())(svc, empresas, aaaa)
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
    def _subir_bpo(svc, caminho, bpo_id):
        """Sobe o arquivo para o BPO (igual: mantém; diferente: atualiza). Retorna o id no BPO."""
        existe = _arquivo_na_pasta(svc, caminho.name, bpo_id)
        if existe:
            if existe.get("md5Checksum") != _md5(caminho):
                svc.files().update(fileId=existe["id"], media_body=_media(caminho), supportsAllDrives=True).execute()
            return existe["id"]
        return svc.files().create(body={"name": caminho.name, "parents": [bpo_id]}, media_body=_media(caminho),
                                  fields="id", supportsAllDrives=True).execute()["id"]

    if str(bpo_id).startswith("SEM-BPO"):
        return None
    return __import__("types").FunctionType(_subir_bpo.__code__, globals())(svc, caminho, bpo_id)


def _bpo_para_pj(svc, caminho: Path, bpo_file_id: str, bpo_id: str, pj_mes_id: str) -> str:
    def _bpo_para_pj(svc, caminho, bpo_file_id, bpo_id, pj_mes_id):
        """Leva o arquivo do BPO para o PJ e tira do BPO. Retorna a ação, para o registro."""
        no_pj = _arquivo_na_pasta(svc, caminho.name, pj_mes_id)
        if no_pj is None:
            # cria no PJ uma cópia nova (o Drive não move entre drives compartilhados)
            novo = svc.files().create(body={"name": caminho.name, "parents": [pj_mes_id]}, media_body=_media(caminho),
                                      fields="id,md5Checksum", supportsAllDrives=True).execute()
            if novo.get("md5Checksum") != _md5(caminho):
                raise RuntimeError(f"o arquivo criado no PJ não ficou idêntico: {caminho.name} (mantido no BPO)")
            svc.files().update(fileId=bpo_file_id, body={"trashed": True}, supportsAllDrives=True).execute()
            return "ENVIADO AO PJ (cópia do BPO foi para a lixeira)"
        if no_pj.get("md5Checksum") == _md5(caminho):
            svc.files().update(fileId=bpo_file_id, body={"trashed": True}, supportsAllDrives=True).execute()
            return "JÁ EXISTIA IGUAL NO PJ (cópia do BPO foi para a lixeira)"
        # diferente: substitui o conteúdo no PJ
        svc.files().update(fileId=no_pj["id"], media_body=_media(caminho), supportsAllDrives=True).execute()
        svc.files().update(fileId=bpo_file_id, body={"trashed": True}, supportsAllDrives=True).execute()
        return "SUBSTITUÍDO NO PJ (versão anterior fica no histórico do Drive)"

    if not str(bpo_id).startswith("SEM-BPO"):
        return __import__("types").FunctionType(_bpo_para_pj.__code__, globals())(svc, caminho, bpo_file_id, bpo_id, pj_mes_id)
    no_pj = _arquivo_na_pasta(svc, caminho.name, pj_mes_id)
    if no_pj is None:
        novo = svc.files().create(body={"name": caminho.name, "parents": [pj_mes_id]}, media_body=_media(caminho),
                                  fields="id,md5Checksum", supportsAllDrives=True).execute()
        if novo.get("md5Checksum") != _md5(caminho):
            raise RuntimeError("o arquivo criado no PJ não ficou idêntico: " + caminho.name)
        return "ENVIADO AO PJ"
    if no_pj.get("md5Checksum") == _md5(caminho):
        return "JÁ EXISTIA IGUAL NO PJ"
    svc.files().update(fileId=no_pj["id"], media_body=_media(caminho), supportsAllDrives=True).execute()
    return "SUBSTITUÍDO NO PJ (versão anterior fica no histórico do Drive)"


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
    return (f'<w:hyperlink r:id="{rid}"><w:r><w:rPr><w:color w:val="0563C1"/><w:u w:val="single"/></w:rPr>'
            f'<w:t xml:space="preserve">{escape(texto)}</w:t></w:r></w:hyperlink>')


def _w_tabela(linhas, larguras):
    borda = "<w:tblBorders>" + "".join(f'<w:{x} w:val="single" w:sz="4" w:color="BFBFBF"/>'
                                       for x in ("top", "left", "bottom", "right", "insideH", "insideV")) + "</w:tblBorders>"
    grid = "".join(f'<w:gridCol w:w="{w}"/>' for w in larguras)

    def cel(conteudo, w, fundo):
        shd = f'<w:shd w:val="clear" w:color="auto" w:fill="{fundo}"/>' if fundo else ""
        return (f'<w:tc><w:tcPr><w:tcW w:w="{w}" w:type="dxa"/>{shd}<w:tcMar><w:top w:w="60" w:type="dxa"/>'
                f'<w:bottom w:w="60" w:type="dxa"/></w:tcMar></w:tcPr>{conteudo}</w:tc>')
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
        return (0, 0)


def _gerar_registro_docx(empresa: str, banco: str, envios: list, pendencias: list = None) -> bytes:
    """envios: [{data, hora, periodo, caminho:[...], link, arquivos:[{nome, situacao}]}]
    pendencias: [{periodo, data, hora, situacao, faltou, motivo}] — no máximo uma por mês (a mais recente).
    O documento é organizado por mês (mais recente no topo): situação do mês, pendência e envios."""
    import io, json, zipfile
    from xml.sax.saxutils import escape
    pendencias = pendencias or []
    AZUL, CINZA, VERDE, AMARELO, CLARO = "1F4E79", "595959", "E2EFDA", "FFF2CC", "F2F2F2"
    VERMELHO_CLARO = "FCE4D6"
    banco_fmt = {"SANTANDER": "Santander", "BRADESCO": "Bradesco", "CAIXA ECONÔMICA": "Caixa Econômica",
                 "ITAU": "Itaú", "SICREDI": "Sicredi"}.get(banco, banco.title())
    ultimo = envios[-1]["caminho"] if envios and envios[-1].get("caminho") else []
    destino_pj = " - ".join(ultimo[-2:]) if len(ultimo) >= 2 else "do cliente"
    rels, corpo = [], [
        _w_p(_w_t(NOME_REGISTRO, True, AZUL, 36), depois=40),
        _w_p(_w_t(f"{empresa}  ·  {banco}", True, CINZA, 26), depois=40),
        _w_p(_w_t(f"Extratos levados da pasta do {empresa} - {banco_fmt} para a pasta do cliente no PJ {destino_pj}. "
                  "Só são anotados os envios em que algo mudou (arquivo novo ou substituído). "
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
            corpo.append(_w_tabela([
                [cab("Execução"), cab("Situação"), cab("O que faltou"), cab("Motivo")],
                [val(f"{p['data']} {p['hora']}"), val(p["situacao"]), val(p["faltou"]), val(p["motivo"])],
            ], [1700, 1300, 2300, 3700]))
            corpo.append(_w_p("", depois=200))
        if envs:
            corpo.append(_w_p(_w_t("Envios ao PJ", True, "375623", 22), depois=60))
        for env in reversed(envs):
            rid = f"rLink{i}"
            i += 1
            rels.append(f'<Relationship Id="{rid}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink" '
                        f'Target="{escape(env["link"])}" TargetMode="External"/>')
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
           + '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1134" w:right="1134" w:bottom="1134" '
             'w:left="1134" w:header="567" w:footer="567" w:gutter="0"/></w:sectPr></w:body></w:document>')
    pkg = "http://schemas.openxmlformats.org/package/2006"
    off = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    ct = "application/vnd.openxmlformats-officedocument.wordprocessingml"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml",
                   f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Types xmlns="{pkg}/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="xml" ContentType="application/xml"/>'
                   '<Default Extension="json" ContentType="application/json"/>'
                   f'<Override PartName="/word/document.xml" ContentType="{ct}.document.main+xml"/>'
                   f'<Override PartName="/word/styles.xml" ContentType="{ct}.styles+xml"/></Types>')
        z.writestr("_rels/.rels", f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="{pkg}/relationships">'
                                  f'<Relationship Id="rId1" Type="{off}/officeDocument" Target="word/document.xml"/></Relationships>')
        z.writestr("word/_rels/document.xml.rels",
                   f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="{pkg}/relationships">'
                   f'<Relationship Id="rStyles" Type="{off}/styles" Target="styles.xml"/>' + "".join(rels) + "</Relationships>")
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml", '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:docDefaults><w:rPrDefault><w:rPr>'
                   '<w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:cs="Calibri"/><w:sz w:val="20"/><w:lang w:val="pt-BR"/>'
                   '</w:rPr></w:rPrDefault></w:docDefaults></w:styles>')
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
                atual = {"data": m.group(1), "hora": m.group(2), "periodo": mes,
                         "caminho": [], "link": "", "arquivos": []}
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
    def _registrar(svc, bpo_id, empresa, envio=None, periodo=None, pendencia=None):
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

    if str(bpo_id).startswith("SEM-BPO"):
        if not str(bpo_id).startswith("SEM-BPO:"):
            return None
        bpo_id = str(bpo_id)[len("SEM-BPO:"):]
    return __import__("types").FunctionType(_registrar.__code__, globals())(svc, bpo_id, empresa, envio, periodo, pendencia)


_MOTIVOS = [
    ("Senha de acesso bloqueada", "senha bloqueada no banco (cadastrar novo usuário)"),
    ("Guardião não respondeu", "o Guardião Itaú não respondeu (fechar o robô e o Chrome e rodar o Itaú de novo; se continuar, reiniciar o computador)"),
    ("iToken|#30horas|dispositivo de segurança", "o banco pediu iToken / dispositivo de segurança"),
    ("Conta requer verificação|verificação/bloqueio", "o banco pediu verificação (iToken / dispositivo de segurança)"),
    ("BLOQUEOU o acesso desta rede|Access Denied", "o banco bloqueou o acesso desta rede (Access Denied)"),
    ("recusou o acesso|Não foi possível realizar a transação", 'o banco recusou o acesso ("Não foi possível realizar a transação")'),
    (r"reCAPTCHA falhou \d+x", "o reCAPTCHA não foi resolvido"),
    ("Sessão encerrada persistente|Sessão encerrada após", "o banco encerrou a sessão"),
    ("Login não confirmado|Falha no login", "o login não foi confirmado (conferir usuário/senha da planilha)"),
    ("Cancelado|ESC×3", "execução cancelada (ESC)"),
    ("Página de Aplicações não carregou", "aplicações: a página do banco não carregou"),
    ("WinError 3|caminho especificado", "o Windows não aceitou o caminho do arquivo (caminho longo demais)"),
    (r"Arquivo \.pdf não chegou|PDF/OFX do extrato CC não chegou", "o banco não entregou o arquivo do extrato"),
    (r"Arquivo \.ofx não chegou", "o banco não entregou o OFX"),
    ("Falha ao enviar", "falha ao enviar ao Drive (conexão)"),
    (r"Erro[^:\n]*: Message:\s*$|TimeoutException", "a página do banco demorou ou mudou (tempo esgotado)"),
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
    # arquivos desta execução (e nunca de antes do mês atual)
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
    logou = bool(re.search(r"Login OK|Login confirmado", texto))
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
    # empresa sem investimento não é erro
    sem_inv = bool(re.search(r"'Saldo / Extrato' não encontrado|sem 'Investimentos'|Sem 'Aplicações", ultima))
    if re.search(r"Erro Invest|Página de Aplicações não carregou", ultima):
        faltou.append("investimentos")
        motivos.append(_motivo(ultima, "Aplica|WinError|Message"))
    enviou = re.search(r"ENVIADO AO PJ|SUBSTITUÍDO NO PJ|JÁ EXISTIA IGUAL|Nada mudou no PJ", ultima)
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
            pend = None if sit == "Concluído" else {
                "periodo": periodo, "data": f"{agora:%d/%m/%Y}", "hora": f"{agora:%H:%M}",
                "situacao": sit, "faltou": faltou, "motivo": motivo,
            }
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
        print(f"\n(Pendências anotadas no '{REGISTRO_NOME}' de cada empresa, na pasta de extratos do PJ; "
              "meses concluídos tiveram o erro anterior removido.)")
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


def _enviar_extratos_cliente(svc, empresa_dir: Path, dest: dict, mm: str, aaaa: str, desde: float):
    """BPO → PJ: sobe os extratos do mês para o BPO, leva para o PJ, tira do BPO e registra."""
    from datetime import datetime
    arquivos = [p for p in sorted(empresa_dir.iterdir())
                if p.is_file() and p.name.startswith(f"{mm} - ")
                and p.suffix.lower() in (".pdf", ".ofx", ".png")
                and p.stat().st_mtime >= min(desde - 5, _inicio_do_mes())]
    if not arquivos:
        print("  ⚠ Nenhum extrato deste mês para enviar ao Drive")
        return
    print(f"  → Envio direto ao PJ · {dest['bpo_desc']}")
    ids_bpo = {arq.name: _subir_bpo(svc, arq, dest["bpo_id"]) for arq in arquivos}
    pj_mes = _pasta_mes(svc, dest["pj_id"], mm, aaaa)
    destino_txt = f"{dest['pj_desc']} / {mm}-{aaaa}"
    link = f"https://drive.google.com/drive/folders/{pj_mes}"
    print(f"  → Enviando ao PJ: {destino_txt}")
    mudancas = []
    for arq in arquivos:
        acao = _bpo_para_pj(svc, arq, ids_bpo[arq.name], dest["bpo_id"], pj_mes)
        print(f"      • {arq.name}: {acao}")
        if acao.startswith("ENVIADO"):
            mudancas.append({"nome": arq.name, "situacao": "Enviado ao PJ"})
        elif acao.startswith("SUBSTITUÍDO"):
            mudancas.append({"nome": arq.name, "situacao": "Substituído no PJ (a versão anterior fica no histórico do Drive)"})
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


# ── Relatório geral do mês (os 5 bancos) ──────────────────────────────

BANCOS_RELATORIO = ["SANTANDER", "BRADESCO", "CAIXA ECONÔMICA", "ITAU", "SICREDI"]
NOMES_BANCO = {"SANTANDER": "Santander", "BRADESCO": "Bradesco", "CAIXA ECONÔMICA": "Caixa Econômica",
               "ITAU": "Itaú", "SICREDI": "Sicredi"}
PASTA_RELATORIOS = "RELATÓRIOS GERAIS DE ENVIOS"
EMAILS_RELATORIO = ["kasseus@akartos.com.br", "contabilidade34@akartos.com.br", "contabilidade25@akartos.com.br"]
TOKEN_GMAIL = "token_gmail.json"
CONTA_EMAIL = "contabilidade36@akartos.com.br"


def _dados_relatorio_geral(mm: str, aaaa: str) -> dict:
    """{banco: dados do .json daquele banco (ou None se o robô não rodou no mês)}"""
    import json
    pasta = _DIR.parent / "relatorios_execucao" / f"{aaaa}-{mm}"
    dados = {}
    for b in BANCOS_RELATORIO:
        arq = pasta / f"{b}.json"
        try:
            dados[b] = json.loads(arq.read_text(encoding="utf-8")) if arq.exists() else None
        except Exception:
            dados[b] = None
    return dados


def _docx_relatorio_geral(dados: dict, periodo: str, agora) -> bytes:
    AZUL, CINZA, VERDE, AMARELO, VERMELHO = "1F4E79", "595959", "E2EFDA", "FFF2CC", "FCE4D6"
    cab = lambda txt, cor=AZUL: (_w_p(_w_t(txt, True, "FFFFFF", 19), depois=0), cor)
    cel = lambda txt, fundo=None, neg=False: (_w_p(_w_t(txt, neg, tam=19), depois=0), fundo)
    corpo = [
        _w_p(_w_t(NOME_REGISTRO, True, AZUL, 36), depois=40),
        _w_p(_w_t(f"Relatório geral de envios  ·  {periodo}", True, CINZA, 26), depois=40),
        _w_p(_w_t(f"Emissão automática dos extratos de {periodo}, gerado em {agora:%d/%m/%Y às %H:%M}. "
                  "Concluída = extratos baixados e enviados ao PJ. Pendências: o que faltou e o motivo; "
                  "o detalhe de cada empresa fica no 'Relatório de envios de extratos' dela, na pasta de extratos do PJ.",
                  italico=True, cor=CINZA, tam=18), depois=240),
        _w_p(_w_t("Resumo por banco", True, AZUL, 26), depois=100),
    ]
    linhas = [[cab("Banco"), cab("Concluídas"), cab("Incompletas"), cab("Não feitas"), cab("Total")]]
    tot = [0, 0, 0]
    for b in BANCOS_RELATORIO:
        d = dados.get(b)
        if not d:
            linhas.append([cel(NOMES_BANCO[b], neg=True), cel("robô não executado no mês", AMARELO), cel(""), cel(""), cel("")])
            continue
        n = [sum(1 for e in d["empresas"].values() if e["situacao"] == s) for s in ("Concluído", "Incompleto", "Não feito")]
        tot = [a + c for a, c in zip(tot, n)]
        linhas.append([cel(NOMES_BANCO[b], neg=True), cel(str(n[0]), VERDE), cel(str(n[1]), AMARELO if n[1] else None),
                       cel(str(n[2]), VERMELHO if n[2] else None), cel(str(sum(n)))])
    linhas.append([cel("Total", neg=True), cel(str(tot[0]), VERDE, True), cel(str(tot[1]), None, True),
                   cel(str(tot[2]), None, True), cel(str(sum(tot)), None, True)])
    corpo.append(_w_tabela(linhas, [2600, 1600, 1600, 1600, 1600]))
    for b in BANCOS_RELATORIO:
        d = dados.get(b)
        corpo.append(_w_p(_w_t(NOMES_BANCO[b], True, AZUL, 28), antes=360, depois=80))
        if not d:
            corpo.append(_w_p(_w_t("O robô deste banco não foi executado neste mês.", italico=True, cor=CINZA, tam=19)))
            continue
        emp = d["empresas"]
        ok = sorted(n for n, e in emp.items() if e["situacao"] == "Concluído")
        pend = sorted((n, e) for n, e in emp.items() if e["situacao"] != "Concluído")
        corpo.append(_w_p(_w_t(f"Enviadas ao PJ ({len(ok)})", True, "375623", 22), depois=60))
        if ok:
            corpo.append(_w_tabela([[cab("Empresa", "375623"), cab("O que foi feito", "375623")]]
                                   + [[cel(n), cel(emp[n]["feito"])] for n in ok], [4300, 4700]))
        corpo.append(_w_p(_w_t(f"Pendentes ({len(pend)})", True, "C00000" if pend else CINZA, 22), antes=200, depois=60))
        if pend:
            corpo.append(_w_tabela([[cab("Empresa", "C00000"), cab("Situação", "C00000"), cab("O que faltou", "C00000"),
                                     cab("Motivo", "C00000")]]
                                   + [[cel(n), cel(e["situacao"], VERMELHO if e["situacao"] == "Não feito" else AMARELO),
                                       cel(e["faltou"] or "-"), cel(e["motivo"])] for n, e in pend],
                                   [2700, 1200, 1800, 3300]))
        else:
            corpo.append(_w_p(_w_t("Nenhuma pendência.", italico=True, cor=CINZA, tam=19)))
        ign = d.get("ignoradas") or {}
        if ign:
            corpo.append(_w_p(_w_t(f"Ignoradas pela planilha ({len(ign)}) — não foram ao banco por causa do status na planilha",
                                   True, CINZA, 22), antes=200, depois=60))
            corpo.append(_w_tabela([[cab("Empresa", CINZA), cab("Status na planilha", CINZA)]]
                                   + [[cel(n), cel(s)] for n, s in sorted(ign.items())], [5500, 3500]))
    return _empacotar_docx(corpo, [])


def _html_relatorio_geral(dados: dict, periodo: str, agora, link: str) -> str:
    from html import escape
    linhas, pend_html = [], []
    for b in BANCOS_RELATORIO:
        d = dados.get(b)
        if not d:
            linhas.append(f"<tr><td><b>{NOMES_BANCO[b]}</b></td><td colspan='3'>robô não executado no mês</td></tr>")
            continue
        emp = d["empresas"]
        n = [sum(1 for e in emp.values() if e["situacao"] == s) for s in ("Concluído", "Incompleto", "Não feito")]
        linhas.append(f"<tr><td><b>{NOMES_BANCO[b]}</b></td><td style='background:#E2EFDA'>{n[0]}</td>"
                      f"<td>{n[1]}</td><td>{n[2]}</td></tr>")
        pend = sorted((nm, e) for nm, e in emp.items() if e["situacao"] != "Concluído")
        ign = d.get("ignoradas") or {}
        if pend or ign:
            itens = "".join(f"<li><b>{escape(nm)}</b> — {escape(e['situacao'])}"
                            + (f"; faltou: {escape(e['faltou'])}" if e["situacao"] == "Incompleto" else "")
                            + f". Motivo: {escape(e['motivo'])}</li>" for nm, e in pend)
            itens += "".join(f"<li style='color:#595959'><b>{escape(nm)}</b> — ignorada pela planilha (status: {escape(s)})</li>"
                             for nm, s in sorted(ign.items()))
            pend_html.append(f"<p style='margin:10px 0 4px'><b>{NOMES_BANCO[b]}</b></p><ul style='margin:0'>{itens}</ul>")
    tabela = ("<table border='1' cellpadding='6' cellspacing='0' style='border-collapse:collapse;font-size:13px'>"
              "<tr style='background:#1F4E79;color:#fff'><th>Banco</th><th>Concluídas</th><th>Incompletas</th><th>Não feitas</th></tr>"
              + "".join(linhas) + "</table>")
    return (f"<div style='font-family:Calibri,Arial,sans-serif;font-size:14px'><p>Olá, equipe!</p>"
            f"<p>A <b>emissão automática dos extratos de {periodo}</b> foi feita em {agora:%d/%m/%Y às %H:%M}. "
            f"O relatório geral de envios foi emitido para vocês verificarem e ficarem cientes.</p>"
            f"{tabela}"
            + ("<p style='margin-top:16px'><b>Pendências</b> (rodar de novo à mão depois de resolver) e empresas ignoradas pela planilha:</p>"
               + "".join(pend_html) if pend_html else "<p style='margin-top:16px'>Nenhuma pendência neste mês.</p>")
            + (f"<p style='margin-top:16px'>Relatório completo (também em anexo): <a href='{link}'>abrir no Google Drive</a></p>" if link else "")
            + "<p style='color:#595959;font-size:12px'>Mensagem enviada automaticamente pelo robô de emissão dos extratos.</p></div>")


def _enviar_email(assunto: str, html: str, anexo_nome: str, anexo: bytes, destinos: list):
    """Envia pelo Gmail da conta autorizada em token_gmail.json (contabilidade36)."""
    import base64
    if not (_DIR / TOKEN_GMAIL).exists():
        raise RuntimeError("falta autorizar o envio de e-mail — rodar 'autorizar_email.bat' na pasta dos robôs")
    from email.message import EmailMessage
    from google.oauth2.credentials import Credentials
    from google.auth.transport.requests import Request
    from googleapiclient.discovery import build
    cred = Credentials.from_authorized_user_file(str(_DIR / TOKEN_GMAIL), ["https://www.googleapis.com/auth/gmail.send"])
    if not cred.valid:
        cred.refresh(Request())
        (_DIR / TOKEN_GMAIL).write_text(cred.to_json(), encoding="utf-8")
    msg = EmailMessage()
    msg["To"] = ", ".join(destinos)
    msg["Subject"] = assunto
    msg.set_content("Abra este e-mail em um leitor com suporte a HTML para ver o relatório.")
    msg.add_alternative(html, subtype="html")
    msg.add_attachment(anexo, maintype="application",
                       subtype="vnd.openxmlformats-officedocument.wordprocessingml.document", filename=anexo_nome)
    gmail = build("gmail", "v1", credentials=cred, cache_discovery=False)
    gmail.users().messages().send(userId="me", body={"raw": base64.urlsafe_b64encode(msg.as_bytes()).decode()}).execute()


def _autorizar_email():
    """Uma vez só, na máquina do agendamento: abre o Google para a conta contabilidade36 permitir o envio
    de e-mail, salva token_gmail.json ao lado do santander.exe e manda um e-mail de teste para ela mesma."""
    from google_auth_oauthlib.flow import InstalledAppFlow
    print("=" * 60)
    print("AUTORIZAR O ENVIO DO RELATÓRIO GERAL POR E-MAIL")
    print("=" * 60)
    print("Vai abrir o navegador: entre com contabilidade36@akartos.com.br e clique em Permitir.")
    flow = InstalledAppFlow.from_client_secrets_file(str(_DIR / "credentials.json"),
                                                     ["https://www.googleapis.com/auth/gmail.send"])
    try:
        cred = flow.run_local_server(port=0, login_hint=CONTA_EMAIL, prompt="consent",
                                     authorization_prompt_message="", timeout_seconds=600,
                                     success_message="Autorizado! Pode fechar esta aba e voltar para a janela do robô.")
    except Exception as e:
        print(f"✗ A autorização não foi concluída: {e}")
        return
    (_DIR / TOKEN_GMAIL).write_text(cred.to_json(), encoding="utf-8")
    print(f"✓ Autorização salva em {TOKEN_GMAIL}")
    try:
        _enviar_email("Teste — relatório geral de envios dos extratos",
                      "<p>Este é um teste: o robô de emissão dos extratos já consegue enviar o relatório geral por e-mail.</p>",
                      "teste.txt", "Teste do robô de extratos.".encode("utf-8"), [CONTA_EMAIL])
        print("✓ E-mail de teste enviado para a própria conta — confira a caixa de entrada.")
    except Exception as e:
        print(f"✗ A autorização foi salva, mas o e-mail de teste falhou: {e}")
        print("  (se a mensagem fala em 'Gmail API' desativada, o administrador do Google precisa ativá-la no projeto)")


def _relatorio_geral():
    """Junta o resultado dos 5 bancos do mês, salva o Word no Drive e envia o e-mail para a equipe."""
    import io
    from datetime import date, datetime
    from googleapiclient.http import MediaIoBaseUpload
    hoje = date.today()
    ano, mes = (hoje.year - 1, 12) if hoje.month == 1 else (hoje.year, hoje.month - 1)
    mm, aaaa = f"{mes:02d}", str(ano)
    periodo, agora = f"{_MESES_REG[mes - 1]}/{aaaa}", datetime.now()
    print("=" * 60)
    print(f"RELATÓRIO GERAL DE ENVIOS — {periodo}")
    print("=" * 60)
    dados = _dados_relatorio_geral(mm, aaaa)
    for b in BANCOS_RELATORIO:
        d = dados[b]
        print(f"  {NOMES_BANCO[b]:16} " + ("não executado no mês" if not d else
                                            " | ".join(f"{s}: {sum(1 for e in d['empresas'].values() if e['situacao'] == s)}"
                                                       for s in ("Concluído", "Incompleto", "Não feito"))))
    docx = _docx_relatorio_geral(dados, periodo, agora)
    nome = f"Relatório geral de envios - {mm}-{aaaa}.docx"
    local = _DIR.parent / "relatorios_execucao" / f"{aaaa}-{mm}"
    local.mkdir(parents=True, exist_ok=True)
    (local / nome).write_bytes(docx)
    link = ""
    try:
        svc = _relatorio_sem_drive()
        pasta = [p for p in _drive_subpastas(svc, PASTA_BPO_ID) if p["name"] == PASTA_RELATORIOS]
        pasta_id = pasta[0]["id"] if pasta else svc.files().create(
            body={"name": PASTA_RELATORIOS, "mimeType": _FOLDER, "parents": [PASTA_BPO_ID]},
            fields="id", supportsAllDrives=True).execute()["id"]
        media = MediaIoBaseUpload(io.BytesIO(docx), mimetype="application/vnd.openxmlformats-officedocument.wordprocessingml.document")
        existe = _arquivo_na_pasta(svc, nome, pasta_id)
        fid = (svc.files().update(fileId=existe["id"], media_body=media, supportsAllDrives=True).execute()["id"] if existe
               else svc.files().create(body={"name": nome, "parents": [pasta_id]}, media_body=media,
                                       fields="id", supportsAllDrives=True).execute()["id"])
        link = f"https://drive.google.com/file/d/{fid}/view"
        print(f"  ✓ Relatório salvo no Drive: {NOME_BPO} / {PASTA_RELATORIOS} / {nome}")
    except Exception as e:
        print(f"  • Relatório geral não é mais salvo no Drive (fica em relatorios_execucao e vai por e-mail){e}")
    destinos = EMAILS_RELATORIO
    lista = _DIR.parent / "emails_relatorio.txt"
    if lista.exists():
        destinos = [l.strip().strip("﻿") for l in lista.read_text(encoding="utf-8-sig").splitlines() if "@" in l] or destinos
    try:
        _enviar_email(f"Emissão de extratos {periodo} — relatório geral de envios",
                      _html_relatorio_geral(dados, periodo, agora, link), nome, docx, destinos)
        print(f"  ✓ E-mail enviado para: {', '.join(destinos)}")
    except Exception as e:
        print(f"  ✗ Não consegui enviar o e-mail: {e}")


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
    # Ajuste "direto no PJ": o BPO não é mais usado (os extratos vão direto para a
    # pasta do cliente no PJ e o relatório de envios fica na pasta de extratos dele).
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
        if "--relatorio-geral" in sys.argv:
            _relatorio_geral()
            return
        if "--autorizar-email" in sys.argv:
            _autorizar_email()
            return
        print("=" * 60)
        print("EMISSÃO DE EXTRATOS — SANTANDER NET EMPRESA PJ")
        print("  CC (PDF + OFX) + Investimento (PDF) — por empresa")
        print("Pressione  ESC × 3  a qualquer momento para cancelar.")
        print("=" * 60)

        print("\n[1/3] Lendo empresas da planilha Google Sheets...")
        try:
            empresas = ler_empresas_santander()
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
        for emp in empresas:
            pasta = BANCO_DIR / emp.nome
            if not pasta.exists():
                pasta.mkdir(parents=True, exist_ok=True)
                print(f"  + Criada: {pasta}")
            else:
                print(f"  ✓ Já existe: {pasta}")
        print()

        stop_event = threading.Event()
        threading.Thread(target=_iniciar_cancelamento, args=(stop_event,), daemon=True).start()

        data_ini, _, mm = _mes_anterior()
        aaaa = data_ini.split("/")[-1]

        resultados = {"ok": [], "erro_login": [], "erro_extrato": []}

        try:
            drive_service = criar_service()
        except Exception as e:
            print(f"  ⚠ Não foi possível conectar ao Google Drive ({e}) — uploads serão pulados.")
            drive_service = None

        # ── Confere as pastas do Drive antes de entrar no banco ───────
        destinos = {}
        sem_pasta_drive = []
        if drive_service is not None:
            print(f"Conferindo as pastas dos clientes no Drive (extratos {mm}-{aaaa})...")
            destinos, drive_service = _conferir_destinos(drive_service, empresas, aaaa)
            for emp in empresas:
                if drive_service is None:
                    break
                d = destinos.get(emp.nome, dict(pj_id=None, motivo="?"))
                if d["pj_id"]:
                    print(f"  ✓ {emp.nome}\n      Relat → {d['bpo_desc']}\n      PJ  → {d['pj_desc']} / {mm}-{aaaa}")
                else:
                    print(f"  ✗ {emp.nome}\n      → pasta do cliente não encontrada no Drive ({d['motivo']})")
            print()
            if drive_service is not None:
                sem_pasta_drive = [e.nome for e in empresas if not destinos.get(e.nome, {}).get("pj_id")]
                if len(empresas) == 1 and sem_pasta_drive:
                    print(f"✗ Cliente não encontrado no Drive: {empresas[0].nome}")
                    sys.exit(0)

        driver = criar_driver(headless=False, download_dir=str(BANCO_DIR))

        nao_processadas = []

        try:
            sessao = SantanderSession(driver)
            bloqueado = False

            for i, empresa in enumerate(empresas, start=1):

                if stop_event.is_set():
                    print("\n⛔  Cancelado (ESC×3). Encerrando...")
                    break

                print(f"\n[{i}/{len(empresas)}] {empresa.nome}")
                print("-" * 50)

                if empresa.nome in sem_pasta_drive:
                    print("  ✗ Pasta do cliente não encontrada no Drive — pulando para a próxima")
                    continue
                _rel_comeca(empresa.nome, time.time())

                empresa_dir = BANCO_DIR / empresa.nome
                status = "erro_login"

                for tentativa in range(1, TENTATIVAS + 1):

                    if tentativa > 1:
                        pausa = PAUSAS[min(tentativa - 2, len(PAUSAS) - 1)]
                        print(f"\n  ↻ Tentativa {tentativa}/{TENTATIVAS} em {pausa}s (com um Chrome novo)...")
                        _esperar(pausa, stop_event)
                        if stop_event.is_set():
                            break
                        try:
                            driver.quit()
                        except Exception:
                            pass
                        driver = criar_driver(headless=False, download_dir=str(BANCO_DIR))
                        sessao = SantanderSession(driver)
                    elif not _navegador_vivo(driver):
                        print("  ⚠ O Chrome foi fechado — abrindo outro")
                        driver = criar_driver(headless=False, download_dir=str(BANCO_DIR))
                        sessao = SantanderSession(driver)

                    inicio = time.time()

                    # ── Login ──────────────────────────────────────────
                    try:
                        logado = sessao.login_completo(empresa)
                    except Exception as e:
                        print(f"  ✗ Erro no login: {e.__class__.__name__}: {str(e).splitlines()[0] if str(e) else ''}")
                        logado = False
                    if not logado:
                        status = "erro_login"
                        if _bloqueio_rede(driver):
                            print("\n⛔  O banco BLOQUEOU o acesso desta rede (Access Denied).")
                            print("    Parando tudo para não piorar o bloqueio. Tente mais tarde ou use o cabo de rede.")
                            bloqueado = True
                            break
                        if _recusa_banco(driver):
                            print('  ✗ O banco recusou o acesso ("Não foi possível realizar a transação")'
                                  + (" — vou tentar de novo" if tentativa < TENTATIVAS else ""))
                        continue
                    print("  ✓ Login OK")

                    if stop_event.is_set():
                        print("\n⛔  Cancelado após login.")
                        break

                    # ── Extrato CC ─────────────────────────────────────
                    exc_holder = [None]

                    def _rodar(emp=empresa, edir=empresa_dir, drv=driver):
                        try:
                            extrato_gravado(
                                driver       = drv,
                                empresa_nome = emp.nome,
                                mm           = mm,
                                output_dir   = edir,
                                download_dir = BANCO_DIR,
                            )
                        except Exception as e:
                            exc_holder[0] = e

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
                        print(f"  ✗ Erro: {exc_holder[0]}")
                        status = "erro_extrato"
                        if _bloqueio_rede(driver):
                            print("\n⛔  O banco BLOQUEOU o acesso desta rede (Access Denied).")
                            print("    Parando tudo para não piorar o bloqueio. Tente mais tarde ou use o cabo de rede.")
                            bloqueado = True
                            break
                        continue

                    if _extrato_mod.ULTIMO_CC_SEM_LANCAMENTOS:
                        # sem lançamentos: o PDF/OFX não foi pedido (fica a foto da tela)
                        print("  → Conta corrente sem lançamentos no mês — sem nova tentativa")
                    elif not _cc_baixado(empresa_dir, inicio):
                        print("  ✗ O PDF/OFX do extrato CC não chegou na pasta")
                        status = "erro_extrato"
                        continue

                    status = "ok"
                    break

                resultados[status].append(empresa.nome)

                if status == "ok":
                    print(f"  → Extratos em: {empresa_dir}")
                    dest = destinos.get(empresa.nome, {})
                    if drive_service is not None and dest.get("pj_id"):
                        for tent_drive in range(1, TENTATIVAS_DRIVE + 1):
                            try:
                                _enviar_extratos_cliente(drive_service, empresa_dir, dest, mm, aaaa, inicio)
                                break
                            except Exception as e:
                                print(f"  ⚠ Falha ao enviar '{empresa.nome}' pro Drive ({tent_drive}/{TENTATIVAS_DRIVE}): {e}")
                                # a conexão com o Google às vezes cai: espera e tenta de novo
                                if tent_drive < TENTATIVAS_DRIVE:
                                    _esperar(10, stop_event)

                if bloqueado:
                    nao_processadas = [e.nome for e in empresas[i:]]
                    break

                if stop_event.is_set():
                    continue

                if _navegador_vivo(driver):
                    sessao.logout()

        finally:
            try:
                driver.quit()
            except Exception:
                pass

        try:
            _relatorio_final(drive_service, empresas, BANCO_DIR, mm, aaaa, destinos, sem_pasta_drive)
        except Exception as e:
            print(f"  ⚠ Não consegui montar o relatório da execução: {e}")

        # ── Resumo ─────────────────────────────────────────────────────
        print("\n" + "=" * 60)
        print("RESUMO FINAL")
        print("=" * 60)
        print(f"  OK          : {len(resultados['ok'])}")
        print(f"  Erro login  : {len(resultados['erro_login'])}")
        print(f"  Erro extrato: {len(resultados['erro_extrato'])}")
        if sem_pasta_drive:
            print(f"  Sem pasta no Drive: {len(sem_pasta_drive)}")
        if nao_processadas:
            print(f"  Não processadas (bloqueio da rede): {len(nao_processadas)}")
        for cat, lst in [("ERRO LOGIN", resultados["erro_login"]),
                         ("ERRO EXTRATO", resultados["erro_extrato"]),
                         ("SEM PASTA DO CLIENTE NO DRIVE", sem_pasta_drive),
                         ("NÃO PROCESSADAS (bloqueio da rede)", nao_processadas)]:
            if lst:
                print(f"\n{cat}:")
                for n in lst:
                    print(f"  - {n}")
        print(f"\nExtratos em: {BANCO_DIR}")
        print("=" * 60)

        notificar_resumo("SANTANDER", resultados)

    return __import__("types").FunctionType(main.__code__, g)()


if __name__ == "__main__":
    main()
