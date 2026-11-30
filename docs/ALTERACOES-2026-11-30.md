# 30/11/2026: captcha do Bradesco feito por uma pessoa e notificações com o nome das empresas

## ⚠ Atenção: o código deste repositório está ATRASADO em relação aos .exe em uso

O último código de robô enviado para cá é de **agosto/2026**. Os `.exe` que rodam hoje (pasta
`Executavel_bancos` do Drive, versão de 19/11/2026) têm mudanças de novembro que **não estão aqui**:

- relatório da execução: Concluídas, Incompletas e Não feitas;
- "Relatório de envios de extratos - BANCO.docx" de cada empresa;
- envio BPO → PJ;
- relatório geral do mês por e-mail;
- limpeza do OFX do Itaú;
- a pasta `itau/` inteira.

**Não rode o `construir.bat` com este código** para gerar os robôs: os `.exe` novos perderiam essas
funções.

Por isso, a mudança de 30/11 foi feita **trocando só os módulos alterados dentro dos `.exe` atuais**
(pasta `ferramentas_exe/`). O resto de cada `.exe` ficou byte a byte igual.

## O que mudou

- **`bradesco/bradesco_login.py`.** Reconstruído a partir do `bradesco.exe` de 19/11.
  - `criar_driver`, `verificar_sessao_encerrada`, `_verificar_login`, `logout` e o resto de
    `login_completo` têm o mesmo bytecode do `.exe` (conferido com `ferramentas_exe/comparar.py`).
  - Saiu a resolução automática do reCAPTCHA (clique no "Não sou um robô" e imagens pelo Claude
    Vision).
  - Entrou `_aguardar_pessoa_no_recaptcha`:
    - sem reCAPTCHA, segue;
    - com reCAPTCHA, manda a notificação "BRADESCO — EMPRESA: faça o login", traz o Chrome para a
      frente e espera até 5 min (`ESPERA_PESSOA_RECAPTCHA`). Se a caixa foi marcada e o site não
      seguiu em 3 s, aperta o Avançar;
    - sem ninguém em 5 min, a empresa fica como erro de login, **sem recomeçar o login**.
- **`<banco>/notificacao.py`** (igual nos 5 robôs; o do Itaú está só no `.exe`, porque `itau/` não
  está neste repositório).
  - `notificar_resumo` lista as empresas por situação ("✓ Concluída (8): A, B…").
  - Se houve erro, grava e abre no Bloco de Notas `<pasta dos robôs>/relatorios_erros/AAAA-MM-DD_HHMMSS_BANCO.txt`
    com a situação, o motivo e as últimas linhas da tela de cada empresa. Usa `_REL` e `_motivo` do
    main.py dos `.exe`; com o main.py antigo deste repositório, funciona sem essas linhas extras.
  - O robô parou no meio (erro inesperado): `sys.excepthook` grava e abre o Bloco de Notas e notifica.
  - `notificar_login`: usada pelo Bradesco.
  - Textos limpos de `"`, `$` e crase, que quebrariam o script do winotify. A tag da notificação é
    curta, porque o Windows aceita no máximo 64 caracteres.
- **`LEIA-ME - AGENDAMENTO.txt`**: seção "NOTIFICAÇÕES E ERROS".
- **`docs/manual/`**: "Requisitos" e "Passo a passo" em PDF (e o HTML editável).

## Testes feitos

Feitos com uma cópia sem senhas e sem tokens, em que o script principal foi trocado por um teste
(`ferramentas_exe/teste/`):

- notificação e Bloco de Notas do resumo;
- Bloco de Notas do travamento;
- numa página falsa local de login com reCAPTCHA: pessoa faz o login → "ok"; ninguém → "sem_pessoa";
  sem captcha → "ok".

**Não testado:** uma rodada real no site do Bradesco.

## Como fazer a próxima mudança do mesmo jeito

```
py -3.14 -I -X utf8 ferramentas_exe\trocar_modulos.py <atual.exe> <novo.exe> notificacao=bradesco\notificacao.py bradesco_login=bradesco\bradesco_login.py
py -3.14 -I -X utf8 ferramentas_exe\verificar.py <atual.exe> <novo.exe> notificacao=bradesco\notificacao.py bradesco_login=bradesco\bradesco_login.py
```

O `verificar.py` deve dar "OK": só os módulos pedidos mudaram. Precisa ser o Python 3.14, o mesmo
dos `.exe`.

- Para ver o código de outro módulo do `.exe`: `ferramentas_exe\extrair.py <exe> <pasta>` e depois
  `ferramentas_exe\desmontar.py <pasta> <pasta_dis>`.
- Para testar sem tocar em banco nem no Google: copiar só o `.exe` e a `_internal`, sem `.env` e sem
  tokens, e trocar o script principal com `script:main=ferramentas_exe\teste\teste_main.py`.
