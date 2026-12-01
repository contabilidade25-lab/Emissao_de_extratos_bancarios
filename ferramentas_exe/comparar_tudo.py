"""Compara um módulo INTEIRO: o .pyc tirado do .exe contra o .py reconstruído.
Percorre todos os code objects (módulo, classes, funções, lambdas, genexpr...) pela ordem e pelo nome
qualificado e diz, para cada um, IGUAL / DIFERENTE / FALTA / SOBRA. Números de linha não contam
(só bytecode, constantes, nomes, variáveis, flags e tabela de exceções).

Uso: py -3.14 -I -X utf8 comparar_tudo.py <original.pyc> <reconstruido.py> [--detalhe]
Saída final: "RESULTADO: IGUAL" (código de saída 0) ou "RESULTADO: N diferença(s)" (código 1).
Com --detalhe, mostra o dis lado a lado da primeira diferença de cada função diferente."""
import dis, io, marshal, os, sys, types


def andar(co, prefixo=""):
    vistos = {}
    for c in co.co_consts:
        if isinstance(c, types.CodeType):
            base = (prefixo + "." if prefixo else "") + c.co_name
            n = vistos.get(base, 0)
            vistos[base] = n + 1
            nome = base if n == 0 else f"{base}#{n + 1}"
            yield nome, c
            yield from andar(c, nome)


def proprio(co):
    """Assinatura só deste code object (os filhos são comparados separadamente)."""
    def chave(k):
        if isinstance(k, types.CodeType):
            return "<code " + k.co_name + ">"
        if isinstance(k, frozenset):  # a ordem de impressão de um conjunto muda a cada execução do Python
            return ("frozenset", tuple(sorted(repr(x) for x in k)))
        return (type(k).__name__, repr(k))
    consts = tuple(chave(k) for k in co.co_consts)
    return dict(code=co.co_code, consts=consts, names=co.co_names, varnames=co.co_varnames,
                freevars=co.co_freevars, cellvars=co.co_cellvars, argcount=co.co_argcount,
                posonly=co.co_posonlyargcount, kwonly=co.co_kwonlyargcount, flags=co.co_flags,
                exc=co.co_exceptiontable, nome=co.co_name, qualname=co.co_qualname)


def texto_dis(co):
    b = io.StringIO()
    dis.disassemble(co, file=b)
    linhas = []
    for l in b.getvalue().splitlines():
        partes = l.split()
        # tira número de linha e offsets do início para comparar só as instruções
        while partes and (partes[0].isdigit() or partes[0] in ("--", ">>") or partes[0].endswith(":")):
            partes = partes[1:]
        if partes:
            linhas.append(" ".join(partes))
    return linhas


def main():
    orig_arq, novo_arq = sys.argv[1], sys.argv[2]
    detalhe = "--detalhe" in sys.argv
    orig = marshal.loads(open(orig_arq, "rb").read())
    fonte = open(novo_arq, encoding="utf-8-sig").read()
    novo = compile(fonte, os.path.basename(novo_arq), "exec", dont_inherit=True)
    a = {"<module>": orig, **dict(andar(orig))}
    b = {"<module>": novo, **dict(andar(novo))}
    difs = 0
    for nome in a:
        if nome not in b:
            print(f"FALTA     {nome}"); difs += 1; continue
        pa, pb = proprio(a[nome]), proprio(b[nome])
        if pa == pb:
            continue
        difs += 1
        campos = [k for k in pa if pa[k] != pb[k]]
        print(f"DIFERENTE {nome}  (difere em: {', '.join(campos)})")
        for k in campos:
            if k != "code":
                print(f"     {k}: original={str(pa[k])[:300]}")
                print(f"     {k}: novo    ={str(pb[k])[:300]}")
        if detalhe and "code" in campos:
            la, lb = texto_dis(a[nome]), texto_dis(b[nome])
            for i, (x, y) in enumerate(zip(la, lb)):
                if x != y:
                    ini = max(0, i - 3)
                    print("     --- original ---")
                    for l in la[ini:i + 6]: print("       " + l)
                    print("     --- novo ---")
                    for l in lb[ini:i + 6]: print("       " + l)
                    break
            else:
                print(f"     (instruções iguais até o fim do menor; original {len(la)} linhas, novo {len(lb)})")
    for nome in b:
        if nome not in a:
            print(f"SOBRA     {nome}"); difs += 1
    total = len(a)
    print(f"RESULTADO: {'IGUAL' if difs == 0 else f'{difs} diferença(s)'}  ({total} code objects no original)")
    sys.exit(0 if difs == 0 else 1)


if __name__ == "__main__":
    main()
