# 01/12/2026: teste real do código reconstruído (2 empresas por banco)

Cada robô foi montado com **todo** o código deste repositório (main.py e módulos) dentro do `.exe`
atual e rodado com a opção [2] nas 2 primeiras empresas da planilha.

| Banco | Resultado |
|---|---|
| Santander | **OK** — AMAZON PAINEIS (CC sem lançamentos + investimento) e PRECISIONMED (CC PDF+OFX), enviados ao PJ, relatório de envios atualizado. Precisou da correção de login abaixo (o banco mudou o site). |
| Itaú | **OK** — MED ODONTO (CC PDF+OFX + investimento) e ASSOCIAÇÃO MÉDICA (CC PDF+OFX), enviados ao PJ; OFX com as linhas de saldo retiradas. |
| Caixa | **OK** — MAGNIFICA FASHION (CC PDF+OFX) enviada ao PJ, depois das correções abaixo. |
| Sicredi | **OK** — CEEMA EDUCAÇÃO INFANTIL (CC PDF+OFX) enviada ao PJ, depois das correções abaixo. |
| Bradesco | Login com o reCAPTCHA corrigido (abaixo); ninguém fez o login no teste, então não houve download. |

## Falhas achadas e corrigidas

### Bradesco — `bradesco/bradesco_login.py` (falha da mudança de 30/11)
- Depois do "Avançar" o Bradesco vai para `tipoAutenticacao.jsf` ("Precisamos de uma validação
  adicional") com o "Não sou um robô". A versão de 30/11 tratava a saída de `login.jsf` como login
  feito e, sem achar o captcha "visível", **recomeçava o login várias vezes**. No teste, a
  BEIRADÃO COMUNICAÇÕES teve o acesso **bloqueado pelo banco** ("Por segurança, seu acesso foi
  bloqueado… código 29") — liberação com o gerente.
- Correção:
  - login concluído = menu `a.topmenu_S` na tela;
  - reCAPTCHA = iframe presente (como o robô original), inclusive dentro de frames;
  - **nunca recomeça o login sozinho**: a empresa fica como erro e é rodada de novo à mão;
  - aviso "acesso foi bloqueado" → para na hora;
  - foto da tela em `diagnostico_bradesco/` nos estados inesperados.
- Testado no site real: o robô reconheceu o captcha, notificou e esperou 5 min.

### Santander — `santander/santander_login.py` (o banco mudou o site)
- A home `santander.com.br/empresas` não tem mais os campos de agência/conta. O login agora é:
  1. `pj.santandernetibe.com.br/ibeweb/` → `login.xhtml`, com `formGeral:agencia`,
     `formGeral:conta` e o botão `formGeral:btnEntrar`;
  2. `ang-ibe-login-v2`, com um iframe `#iframe-element` (Keycloak) que tem `username-valor-aberto`,
     `password-valor-aberto` e `btn-acesso` ("Acessar Conta"). Atenção: antes do campo de senha
     verdadeiro há um campo de senha **escondido** (`preventAutoFill`).
- O código tenta o site antigo e, se a home não tiver os campos, usa o novo. Em erro, guarda foto e
  lista de campos em `diagnostico_santander/`.
- Testado no site real com 2 empresas: OK.

### Caixa e Sicredi — planilha (`sheets_caixa.py`, `sheets_sicredi.py`)
- Os blocos da aba "ACESSO SECUNDÁRIO - TODOS OS BANCOS" tinham subido 2 linhas (Caixa na 13,
  Sicredi na 21). O robô lia as linhas fixas 15 e 23, achava vazio e dizia "Nenhuma empresa válida
  encontrada" — **o robô em produção também não estava pegando essas empresas**.
- Agora o bloco é achado pelo título na coluna I ("CAIXA ECONÔMICA", "SICREDI"); os dados começam
  depois da linha "EMPRESAS".

### Sicredi — `sicredi_login.py`
- O aviso de cookies volta na tela de login e a sua camada (`div[data-testid=cover]`) cobria o
  teclado virtual (ElementClickInterceptedException). O robô clica "Permitir todos"
  (`all-cookies-button`) e espera a camada sumir antes de cada dígito.

### Caixa — `caixa_extrato_gravado.py`
- O "Imprimir" abre uma janela nova (`imprime_ext_periodo.processa…`) que já dispara o diálogo de
  impressão do Chrome; o printToPDF falhava ("Page is already being printed").
- Agora o robô pega o endereço dessa janela, fecha as janelas novas e abre o endereço numa aba sua
  com `window.print` desligado antes de carregar, e gera o PDF ali.
- Em erro no extrato: mensagem completa e foto + HTML em `diagnostico_caixa/`.

## .exe gerados

`.exe` atual + os módulos corrigidos (`ferramentas_exe/trocar_modulos.py`):
- `bradesco.exe`: notificacao + bradesco_login novos;
- `santander.exe`: notificacao + santander_login novos.

- `caixa.exe`: notificacao + sheets_caixa + caixa_extrato_gravado novos;
- `sicredi.exe`: notificacao + sheets_sicredi + sicredi_login novos.

O Itaú segue com o `.exe` de 30/11 (só a notificação nova).
