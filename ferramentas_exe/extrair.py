"""Extrai os módulos do próprio robô de um .exe PyInstaller (CArchive + PYZ), sem executar nada.
Uso: py -3.14 -I extrair.py <arquivo.exe> <pasta_saida>
Grava <modulo>.pyc (marshal puro) dos scripts e dos módulos do PYZ que não são de bibliotecas."""
import marshal, struct, sys, zlib, os

MAGIC = b"MEI\014\013\012\013\016"

def main(exe, out):
    os.makedirs(out, exist_ok=True)
    data = open(exe, "rb").read()
    pos = data.rfind(MAGIC)
    # cookie: magic(8) len_pkg(4) toc_off(4) toc_len(4) pyver(4) pylib(64)
    magic, len_pkg, toc_off, toc_len, pyver = struct.unpack("!8sIIII", data[pos:pos + 24])
    start = pos + 24 + 64 - len_pkg
    toc = data[start + toc_off:start + toc_off + toc_len]
    i = 0
    entradas = []
    while i < len(toc):
        (elen,) = struct.unpack("!I", toc[i:i + 4])
        epos, clen, ulen, flag, typ = struct.unpack("!IIIBc", toc[i + 4:i + 18])
        nome = toc[i + 18:i + elen].rstrip(b"\0").decode("utf-8")
        entradas.append((nome, epos, clen, ulen, flag, typ.decode()))
        i += elen
    print("pyver", pyver)
    for nome, epos, clen, ulen, flag, typ in entradas:
        blob = data[start + epos:start + epos + clen]
        if flag:
            blob = zlib.decompress(blob)
        if typ == "s":  # script principal (marshal do code object)
            print("SCRIPT", nome)
            open(os.path.join(out, nome + ".pyc"), "wb").write(blob)
        elif typ == "z":
            print("PYZ", nome)
            extrair_pyz(blob, out)

def extrair_pyz(blob, out):
    assert blob[:4] == b"PYZ\0"
    (toc_pos,) = struct.unpack("!i", blob[8:12])
    toc = marshal.loads(blob[toc_pos:])
    itens = toc.items() if isinstance(toc, dict) else toc
    libs = ("anthropic", "google", "googleapiclient", "selenium", "pydantic", "httpx", "httpcore",
            "urllib3", "requests", "certifi", "charset_normalizer", "idna", "trio", "PIL", "cryptography",
            "jiter", "attr", "winotify", "oauthlib", "requests_oauthlib", "httplib2", "pyparsing",
            "websocket", "dotenv", "anyio", "sniffio", "distro", "typing_extensions", "annotated_types",
            "outcome", "sortedcontainers", "h11", "wsproto", "trio_websocket", "socks", "uritemplate",
            "proto", "rsa", "pyasn1", "pyasn1_modules", "cachetools", "_pyinstaller", "pyi_", "docstring_parser",
            "cffi", "pycparser", "setuptools", "pkg_resources", "jaraco", "packaging", "more_itertools",
            "importlib_metadata", "zipp", "backports", "grpc", "googleapis", "pydantic_core", "dateutil", "six")
    import sys as _s
    std = set(_s.stdlib_module_names)
    for nome, info in itens:
        raiz = nome.split(".")[0]
        if raiz in std or raiz.startswith(libs) or raiz.startswith("_"):
            continue
        ispkg, pos, length = info[0], info[1], info[2]
        dado = zlib.decompress(blob[pos:pos + length])
        open(os.path.join(out, nome + ".pyc"), "wb").write(dado)
        print("MOD", nome, len(dado))

if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
