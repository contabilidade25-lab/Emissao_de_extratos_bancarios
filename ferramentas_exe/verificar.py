"""Confere um .exe remontado contra o original: todas as entradas do pacote e todos os módulos do PYZ
iguais, menos os módulos que deviam mudar (e estes iguais ao .py compilado).
Uso: verificar.py <original.exe> <novo.exe> modulo=arquivo.py ..."""
import marshal, struct, sys, zlib

sys.path.insert(0, __file__.rsplit("\\", 1)[0])
from trocar_modulos import ler_carchive

def conteudo(exe):
    data = open(exe, "rb").read()
    start, pyver, pylib, entradas = ler_carchive(data)
    pacote, pyz = {}, {}
    for e in entradas:
        blob = data[start + e["pos"]:start + e["pos"] + e["clen"]]
        if e["flag"]:
            blob = zlib.decompress(blob)
        if e["typ"] == b"z":
            (tp,) = struct.unpack("!i", blob[8:12])
            for nome, (typ, pos, ln) in marshal.loads(blob[tp:]):
                pyz[nome] = (typ, blob[pos:pos + ln])  # bytes crus (comprimidos)
        else:
            pacote[(e["nome"], e["typ"])] = blob
    return data[:start], pacote, pyz

boot_a, pac_a, pyz_a = conteudo(sys.argv[1])
boot_b, pac_b, pyz_b = conteudo(sys.argv[2])
esperados = {}
for par in sys.argv[3:]:
    mod, arq = par.split("=", 1)
    esperados[mod] = marshal.dumps(compile(open(arq, encoding="utf-8").read(), mod + ".py", "exec", dont_inherit=True))

ok = True
if boot_a != boot_b: print("bootloader DIFERENTE"); ok = False
if pac_a != pac_b: print("entradas do pacote DIFERENTES"); ok = False
if set(pyz_a) != set(pyz_b): print("lista de módulos DIFERENTE"); ok = False
mudaram = [n for n in pyz_a if pyz_a[n] != pyz_b.get(n)]
for n in mudaram:
    if n not in esperados:
        print("mudou sem querer:", n); ok = False
    elif marshal.loads(zlib.decompress(pyz_b[n][1])) != marshal.loads(esperados[n]):  # marshal não é byte-determinístico; compara os code objects
        print("módulo novo não confere com o .py:", n); ok = False
for n in esperados:
    if n not in mudaram:
        print("devia ter mudado e não mudou:", n); ok = False
print(("OK" if ok else "PROBLEMA"), f"| {len(pyz_a)} módulos | trocados: {', '.join(mudaram)}")
sys.exit(0 if ok else 1)
