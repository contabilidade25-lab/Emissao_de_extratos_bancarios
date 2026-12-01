# 01/12/2026: teste real do código reconstruído (2 empresas por banco)

Cada robô foi montado com **todo** o código deste repositório (main.py e módulos) dentro do `.exe`
atual e rodado com a opção [2] nas 2 primeiras empresas da planilha.

| Banco | Resultado |
|---|---|
| Santander | **OK** — AMAZON PAINEIS (CC sem lançamentos + investimento) e PRECISIONMED (CC PDF+OFX), enviados ao PJ, relatório de envios atualizado. Precisou da correção de login abaixo (o banco mudou o site). |
| Itaú | **OK** — MED ODONTO (CC PDF+OFX + investimento) e ASSOCIAÇÃO MÉDICA (CC PDF+OFX), enviados ao PJ; OFX com as linhas de saldo retiradas. |
| Caixa | Sem empresa válida na planilha hoje ("Nenhuma empresa válida encontrada") — o `.exe` original dá a mesma resposta. Login/extrato não exercitados. |
| Sicredi | Idem Caixa. |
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

## .exe gerados

`.exe` atual + os módulos corrigidos (`ferramentas_exe/trocar_modulos.py`):
- `bradesco.exe`: notificacao + bradesco_login novos;
- `santander.exe`: notificacao + santander_login novos.

Os outros bancos seguem com o `.exe` de 30/11 (só a notificação nova).
