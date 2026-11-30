"""Gera um .exe PyInstaller novo trocando módulos do PYZ por versões compiladas de arquivos .py.
Tudo o mais (bootloader, ícone, scripts, outros módulos) fica byte a byte igual.
Uso: py -3.14 -I trocar_modulos.py <entrada.exe> <saida.exe> modulo=arquivo.py [modulo=arquivo.py ...]
Precisa ser o mesmo Python (3.14) com que o .exe foi feito."""
import importlib.util, marshal, struct, sys, zlib

MAGIC = b"MEI\014\013\012\013\016"
COOKIE = "!8sIIii64s"


def ler_carchive(data):
    pos = data.rfind(MAGIC)
    magic, len_pkg, toc_off, toc_len, pyver, pylib = struct.unpack(COOKIE, data[pos:pos + 88])
    assert pos + 88 == len(data), "há dados depois do cookie (exe assinado?)"
    start = pos + 88 - len_pkg
    toc = data[start + toc_off:start + toc_off + toc_len]
    entradas, i = [], 0
    while i < len(toc):
        (elen,) = struct.unpack("!I", toc[i:i + 4])
        epos, clen, ulen, flag, typ = struct.unpack("!IIIBc", toc[i + 4:i + 18])
        nome = toc[i + 18:i + elen].rstrip(b"\0")
        entradas.append(dict(nome=nome, pos=epos, clen=clen, ulen=ulen, flag=flag, typ=typ))
        i += elen
    return start, pyver, pylib, entradas


def entrada_toc(e):
    nome = e["nome"] + b"\0"
    base = 18 + len(nome)
    tam = base + (-base % 16)
    nome = nome.ljust(tam - 18, b"\0")
    return struct.pack("!IIIIBc", tam, e["pos"], e["clen"], e["ulen"], e["flag"], e["typ"]) + nome


def refazer_pyz(blob, novos):
    assert blob[:4] == b"PYZ\0"
    assert blob[4:8] == importlib.util.MAGIC_NUMBER, "versão do Python diferente da do .exe"
    (toc_pos,) = struct.unpack("!i", blob[8:12])
    toc = marshal.loads(blob[toc_pos:])
    itens = list(toc.items()) if isinstance(toc, dict) else list(toc)
    inicio = min(info[1] for _, info in itens)
    saida = bytearray(blob[:inicio])
    nova_toc, vistos = [], set()
    for nome, (typ, pos, length) in itens:
        if nome in novos:
            dado = zlib.compress(marshal.dumps(novos[nome]), 9)
            vistos.add(nome)
        else:
            dado = blob[pos:pos + length]
        nova_toc.append((nome, (typ, len(saida), len(dado))))
        saida += dado
    for nome in novos:
        if nome not in vistos and not nome.startswith("script:"):  # módulo novo
            dado = zlib.compress(marshal.dumps(novos[nome]), 9)
            nova_toc.append((nome, (0, len(saida), len(dado))))
            saida += dado
    novo_toc_pos = len(saida)
    saida[8:12] = struct.pack("!i", novo_toc_pos)
    saida += marshal.dumps(nova_toc if not isinstance(toc, dict) else dict(nova_toc))
    return bytes(saida)


def main():
    entrada, saida = sys.argv[1], sys.argv[2]
    novos = {}
    for par in sys.argv[3:]:
        mod, arq = par.split("=", 1)
        src = open(arq, encoding="utf-8").read()
        novos[mod] = compile(src, mod.split(":")[-1].split(".")[-1] + ".py", "exec", dont_inherit=True)
    data = open(entrada, "rb").read()
    start, pyver, pylib, entradas = ler_carchive(data)
    # Reescreve o pacote na ordem da TOC, sem sobras (o PYZ antigo não fica dentro do .exe novo)
    pacote = bytearray()
    for e in entradas:
        blob = data[start + e["pos"]:start + e["pos"] + e["clen"]]
        chave_script = "script:" + e["nome"].decode()
        if e["typ"] == b"s" and chave_script in novos:  # só para testes: troca o script principal
            cru = marshal.dumps(novos.pop(chave_script))
            blob = zlib.compress(cru, 9)
            e.update(clen=len(blob), ulen=len(cru), flag=1)
        elif e["typ"] == b"z":
            if e["flag"]:
                blob = zlib.decompress(blob)
            blob = refazer_pyz(blob, novos)
            e.update(clen=len(blob), ulen=len(blob), flag=0)
        e["pos"] = len(pacote)
        pacote += blob
    toc = b"".join(entrada_toc(e) for e in entradas)
    toc_off = len(pacote)
    pacote += toc
    len_pkg = len(pacote) + 88
    cookie = struct.pack(COOKIE, MAGIC, len_pkg, toc_off, len(toc), pyver, pylib)
    open(saida, "wb").write(data[:start] + bytes(pacote) + cookie)
    print("ok:", saida, "módulos trocados:", ", ".join(novos))


if __name__ == "__main__":
    main()
