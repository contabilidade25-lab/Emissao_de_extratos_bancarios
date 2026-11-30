"""Compara o bytecode de funções entre o .pyc original e o .py reconstruído.
Uso: comparar.py <original.pyc> <novo.py> nome1 nome2 ...   (nomes = qualname, ex.: BradescoSession.logout)"""
import marshal, sys, types

def andar(co, prefixo=""):
    for c in co.co_consts:
        if isinstance(c, types.CodeType):
            nome = (prefixo + "." if prefixo else "") + c.co_name
            yield nome, c
            yield from andar(c, nome)

def assinatura(co):
    consts = []
    for k in co.co_consts:
        consts.append(assinatura(k) if isinstance(k, types.CodeType) else (type(k).__name__, repr(k)))
    return (co.co_code, tuple(consts), co.co_names, co.co_varnames, co.co_freevars, co.co_cellvars,
            co.co_argcount, co.co_kwonlyargcount, co.co_flags, co.co_exceptiontable)

orig = dict(andar(marshal.loads(open(sys.argv[1], "rb").read())))
src = open(sys.argv[2], encoding="utf-8").read()
novo = dict(andar(compile(src, sys.argv[2].replace("\\", "/").split("/")[-1], "exec")))
ok = True
for nome in sys.argv[3:]:
    a, b = orig.get(nome), novo.get(nome)
    if a is None or b is None:
        print(f"{nome}: AUSENTE (orig={a is not None}, novo={b is not None})"); ok = False; continue
    igual = assinatura(a) == assinatura(b)
    print(f"{nome}: {'IGUAL' if igual else 'DIFERENTE'}")
    if not igual:
        ok = False
        for campo, x, y in zip(("code", "consts", "names", "varnames", "free", "cell", "argc", "kwc", "flags", "exc"), assinatura(a), assinatura(b)):
            if x != y:
                print("   difere em", campo, "\n     orig:", str(x)[:300], "\n     novo:", str(y)[:300])
sys.exit(0 if ok else 1)
