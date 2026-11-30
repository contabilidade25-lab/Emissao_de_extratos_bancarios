"""Grava a desmontagem (dis) de cada .pyc próprio dos robôs em dis/<banco>-<modulo>.txt (UTF-8)
e um índice de funções. Uso: desmontar.py <pasta_extraido> <pasta_dis>"""
import dis, io, marshal, os, re, sys, types, traceback

ALVO = re.compile(r"^(main|notificacao|drive_upload|sheets_\w+|\w+_login|\w+_extrato\w*)\.pyc$")

def andar(co, prefixo=""):
    nome = prefixo + co.co_name
    yield nome, co
    for c in co.co_consts:
        if isinstance(c, types.CodeType):
            yield from andar(c, nome + ".")

origem, destino = sys.argv[1], sys.argv[2]
os.makedirs(destino, exist_ok=True)
for banco in sorted(os.listdir(origem)):
    for arq in sorted(os.listdir(os.path.join(origem, banco))):
        if not ALVO.match(arq):
            continue
        co = marshal.loads(open(os.path.join(origem, banco, arq), "rb").read())
        base = f"{banco}-{arq[:-4]}"
        with open(os.path.join(destino, base + ".txt"), "w", encoding="utf-8") as f:
            for nome, c in andar(co):
                f.write(f"\n########## {nome} (linha {c.co_firstlineno})\n")
                try:
                    buf = io.StringIO()
                    dis.disassemble(c, file=buf)
                    f.write(buf.getvalue())
                except Exception:
                    f.write("ERRO NA DESMONTAGEM:\n" + traceback.format_exc())
        with open(os.path.join(destino, base + ".idx"), "w", encoding="utf-8") as f:
            for nome, c in andar(co):
                f.write(f"{c.co_firstlineno:5d} {nome}\n")
        print("ok", base)
