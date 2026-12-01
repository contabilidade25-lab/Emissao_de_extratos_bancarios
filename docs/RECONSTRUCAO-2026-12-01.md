# 01/12/2026: código de novembro reconstruído a partir dos .exe

O código-fonte de novembro dos robôs tinha se perdido; o repositório só tinha a versão de agosto. Os
`.py` de todos os bancos foram reescritos a partir do bytecode dos `.exe` de 19/11/2026, que são os
que rodam. Cada função foi conferida contra o `.exe` com `ferramentas_exe/comparar_tudo.py`.

## Resultado da conferência

Os números entre parênteses são os code objects do original. "Versão nova" é a mudança de 30/11
(ver `docs/ALTERACOES-2026-11-30.md`), trocada de propósito.

| Banco | Módulos idênticos ao .exe | main.py |
|---|---|---|
| Bradesco | bradesco_extrato (47), drive_upload (18), sheets_reader (8). Versão nova: bradesco_login, notificacao | 118 de 134 iguais |
| Santander | santander_login (29), santander_extrato_gravado (20), drive_upload (18), sheets_santander (5). Versão nova: notificacao | 136 de 150 iguais |
| Caixa | caixa_login (15), caixa_extrato_gravado (12), drive_upload (18), sheets_caixa (5). Versão nova: notificacao | 113 de 127 iguais |
| Itaú (nova no repo) | itau_login (27), itau_extrato_gravado (55), drive_upload (18), sheets_itau (8). Versão nova: notificacao | 118 de 134 iguais |
| Sicredi | sicredi_login (21), sicredi_extrato_gravado (9), drive_upload (18), sheets_sicredi (5). Versão nova: notificacao | 113 de 127 iguais |

## Por que o main.py não fica 100% igual (e por que isso não muda nada)

Os ajustes de novembro (`ajuste-direto-pj-v1` e, no Bradesco, `ajuste-bradesco-jsf-v1`) foram
aplicados **direto no bytecode** do main, não no `.py`. Cada ajuste embrulha uma função original:

- `_localizar_destinos`, `_subir_bpo`, `_bpo_para_pj`, `_registrar`, `main`;
- no Bradesco, também o `main` do ajuste jsf.

O embrulho guarda a função original já compilada e a chama com
`types.FunctionType(<código>, globals())(...)`. Nenhum `.py` compila exatamente para isso.

No código reconstruído, a função original é um `def` de mesmo nome dentro do embrulho, chamado do
mesmo jeito (`FunctionType(<def>.__code__, globals())`):

- o corpo de cada função original tem bytecode idêntico ao do `.exe`;
- mudam só o "endereço" (nome qualificado `x.<locals>.x`) e a marca de função aninhada;
- a lógica de cada embrulho foi conferida à mão contra o `.exe` e é a mesma (por exemplo, o envio
  direto ao PJ quando não há pasta do BPO).

A classe `_SemDrive` guarda a linha 11 do arquivo do ajuste, o que não dá para reproduzir dentro do
main.py. Isso não muda nenhum comportamento.

**Cuidado ao editar:** `_CapturaTela` está numa linha fixa (672 ou 673, conforme o banco), porque a
classe guarda essa linha no bytecode. Isso só importa para a conferência, não para o robô funcionar.

## Como conferir de novo

```
py -3.14 -I -X utf8 ferramentas_exe\extrair.py <banco>.exe <pasta>
py -3.14 -I -X utf8 ferramentas_exe\comparar_tudo.py <pasta>\<modulo>.pyc <banco>\<modulo>.py --detalhe
```

## Próximo passo possível (não feito)

Gerar os `.exe` do zero com `construir.bat` a partir deste código. Os robôs ficariam equivalentes aos
atuais, mas isso **ainda não foi testado numa rodada real**. Até lá, a forma segura de mudar um robô
continua sendo trocar só o módulo alterado dentro do `.exe` atual (`ferramentas_exe/trocar_modulos.py`).
