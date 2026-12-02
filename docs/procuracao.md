# Coleta por procuração (certificado único da Informe)

A partir da versão 0.5, o robô não usa mais o certificado A1 de cada cliente. Ele consulta o ADN de **todas as empresas com um certificado só, o e-CNPJ da Informe**, e cada cliente dá à Informe uma **procuração eletrônica no e-CAC**. Não existe mais varredura da pasta de certificados, senhas no Gerenciador de Credenciais nem dependência da unidade `S:`.

```
Azure Key Vault (kv-informe)                         e-CAC
  certificado-informe (e-CNPJ da Informe)              cliente ──procuração eletrônica──► CNPJ da Informe
        │ lido uma vez por execução, só na memória
        ▼
nfse-baixar ──mTLS com o certificado da Informe──► ADN  GET /contribuintes/DFe/{NSU}?cnpjConsulta=<CNPJ do cliente>
        │                                               ├─ com procuração: as notas do cliente
        │                                               └─ sem procuração: recusa (403 / E2245) → "sem procuração"
        ▼
data/notas/<cnpj>/AAAA-MM/*.xml ──► nfse.notas ──► dashboard (coluna "Procuração")
```

> **Ainda falta o teste real.** Que o ADN aceita o certificado do procurador com `cnpjConsulta` do cliente vem de fontes não oficiais, e o código de erro da falta de procuração (`E2245`) também. O robô trata qualquer 403, `E2245` ou mensagem com "procuração" como falta de procuração. Faça o teste do passo 4 antes de desligar a varredura antiga no computador do robô.

## 1. Procuração de cada cliente (e-CAC)

No e-CAC, com o certificado do cliente (ou pelo próprio cliente): **Senhas e Procurações → Cadastro, Consulta e Cancelamento - Procuração para e-CAC**, outorgado = CNPJ da Informe, com validade longa e os serviços da NFS-e. Confira no e-CAC o nome exato da opção de NFS-e; se não houver uma específica, a opção de todos os serviços resolve.

Quem não tiver procuração (ou com ela vencida) aparece no dashboard com **"sem procuração"**, no filtro **Situação → Sem procuração para a Informe** e em `nfse-empresas listar --pendencias`. Uma empresa sem procuração não atrapalha as outras.

## 2. Certificado da Informe no Key Vault

O certificado vai para o cofre `kv-informe` (o mesmo dos segredos dos apps) como **certificado**, com o nome `certificado-informe`. O Key Vault guarda a chave privada num segredo de mesmo nome, em PFX sem senha, e é esse segredo que o robô lê.

Importe pelo Portal do Azure: **kv-informe → Certificados → Gerar/Importar → Importar**, nome `certificado-informe`, arquivo `.pfx` e a senha dele. Para importar, sua conta precisa do papel **Key Vault Certificates Officer** no cofre (o de administrador também serve).

Pela linha de comando, se preferir (no seu terminal; a senha fica no histórico, então apague-o depois):
```powershell
az keyvault certificate import --vault-name kv-informe --name certificado-informe --file C:\caminho\informe.pfx --password "SENHA"
```

**Renovação**: quando o certificado vencer, importe o novo com o **mesmo nome**. O Key Vault cria uma versão nova e o robô passa a usá-la na execução seguinte, sem mexer em nada. O log do robô avisa quando faltarem 30 dias ou menos.

## 3. Quem pode ler o certificado

O robô se autentica no Azure pelo `DefaultAzureCredential`, que tenta, nesta ordem, variáveis de um aplicativo registrado, identidade gerenciada e o `az login` do computador. A identidade usada precisa do papel **Key Vault Secrets User** no `kv-informe` (os três App Services já têm).

- **No Azure** (produção, `docs/robo-nuvem.md`): a identidade gerenciada `id-nfse-robo` do job já recebe o papel pelo `infra/implantar-robo.ps1`.
- **Num computador** (desenvolvimento): `az login` com uma conta que tenha o papel.

## 4. Configurar e testar

Em produção o teste é disparado no job da nuvem: `infra\testar-procuracao.ps1` (veja `docs/robo-nuvem.md`, passo 3). Para testar num computador, no `.env`:

| Variável | Valor |
|---|---|
| `NFSE_KEYVAULT_URL` | `https://kv-informe.vault.azure.net` |
| `NFSE_CERT_KEYVAULT` | `certificado-informe` (é o padrão; só mude se usar outro nome) |
| `CERT_PFX` / `CERT_SENHA` | deixe vazios. Só servem para testar com o `.pfx` em arquivo, sem Key Vault |
| `CERT_PASTA` | pode apagar: não é mais lida |

Depois:
```powershell
.venv\Scripts\pip install -e ".[azure]"
nfse-empresas certificado                                  # titular, validade e de onde veio
nfse-baixar --empresa <CNPJ de um cliente COM procuração>  # deve baixar as notas
nfse-baixar --empresa <CNPJ de um cliente SEM procuração>  # deve terminar com "sem procuração"
```
Se o segundo comando também der "sem procuração", confira a procuração no e-CAC (outorgado, serviços e validade) antes de concluir que o ADN não aceita o procurador.

O agendamento de produção é o job da nuvem; a tarefa agendada do computador do escritório deve ser removida (`docs/robo-nuvem.md`, passo 4).

## Limites

- Todas as consultas saem do mesmo certificado. Se aparecerem muitos erros de limite de chamadas (429), diminua `NFSE_PARALELO` (padrão 4).
- O certificado nunca é gravado em disco, banco ou log: fica só na memória do processo do robô, lido do Key Vault a cada execução.
- Os bancos antigos mantêm as colunas `cert_*` da tabela `empresas` e a tabela `certificados`, sem uso. Podem ser apagadas depois que a coleta por procuração estiver validada.

## O que saiu

| Antes (até 0.4) | Agora |
|---|---|
| `nfse-empresas certificados`, `senha`, `senhas` | `nfse-empresas certificado` (confere o certificado da Informe) |
| `CERT_PASTA`, senhas no Gerenciador de Credenciais (`keyring`) | `NFSE_KEYVAULT_URL`, `NFSE_CERT_KEYVAULT` |
| tarefa mensal `nfse-certificados-mensal` e `scripts\varrer-certificados.ps1` | nada (o `agendar.ps1` remove a tarefa antiga) |
| situação "sem certificado" | "sem procuração" |
| dashboard: coluna e filtro de certificado | coluna "Procuração" e filtro "Sem procuração para a Informe" |
