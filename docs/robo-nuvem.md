# Robô de NFS-e na nuvem (Azure Container Apps)

A partir da versão 0.6 o robô não depende de nenhum computador do escritório. Tudo roda no Azure:

```
Azure Container Apps Job "nfse-robo" (todo dia, 07:00 de Brasília)      identidade gerenciada id-nfse-robo
  │  imagem: acrinformenfse.azurecr.io/nfse-robo (construída pelo GitHub Actions a cada push na main)
  │
  ├─ Key Vault kv-informe ── certificado-informe (e-CNPJ), nfse-robo-database-url, acessorias-api-token, RESEND-API-KEY
  ├─ 1. sincronizar ───────► API do Acessórias (cadastro das empresas)
  ├─ 2. baixar ────────────► ADN, com o certificado da Informe + procuração de cada cliente (docs/procuracao.md)
  │        ├─ XMLs ────────► Blob Storage stinformearquivos / contêiner nfse-xml / <cnpj>/AAAA-MM/*.xml
  │        └─ notas ───────► PostgreSQL (Supabase), usuário nfse_robo
  └─ log ──────────────────► log-informe (Log Analytics)

Alertas por e-mail ao desenvolvedor:
  • o próprio robô (Resend), na hora, com o motivo e o log: configuração, certificado, banco ou Blob com
    problema, cadastro vazio ou todas as empresas com erro;
  • Azure Monitor (ag-nfse-robo): nenhuma execução bem-sucedida em 26 horas (job que não rodou, travou,
    passou do limite de 4 horas ou não conseguiu baixar a imagem).

informe-nfse (App Service) ──► lê o banco e mostra o painel (sem mudança)
```

Empresa sem procuração ou com erro isolado (ADN instável para ela, por exemplo) **não** é falha do robô: aparece no painel e em `nfse-empresas listar --pendencias`. Numa falha de verdade chegam dois e-mails: o do robô, logo, com o motivo, e o do Azure Monitor, horas depois, se nenhuma execução tiver dado certo.

## 1. Segredos no Key Vault (uma vez)

| Segredo | Situação |
|---|---|
| `certificado-informe` | importar o e-CNPJ da Informe como certificado (`docs/procuracao.md`, passo 2) |
| `nfse-robo-database-url` | **criar**: a URL do banco com o usuário `nfse_robo` (a mesma `NFSE_DATABASE_URL` do `.env` do computador do robô). Senha só com letras e números (símbolos na URL quebram o psycopg) |
| `acessorias-api-token` | já existe |
| `RESEND-API-KEY` | já existe (é a do Portal) |

O segredo `nfse-database-url` que já está no cofre é o do painel (`nfse_leitura`, só leitura): não serve para o robô.

Para criar segredos, sua conta precisa do papel **Key Vault Secrets Officer** no `kv-informe` (atribua como foi feito com o de certificados). Pelo Portal: **kv-informe → Segredos → Gerar/Importar**. Ou, no seu terminal:
```powershell
az keyvault secret set --vault-name kv-informe --name nfse-robo-database-url --value "postgresql://nfse_robo.xxxx:SENHA@host:5432/postgres?sslmode=require"
```

## 2. Criar a infraestrutura (uma vez; pode repetir)

Na raiz do projeto, depois de `az login` com uma conta Proprietária do grupo `portal-informe-producao`:
```powershell
powershell -ExecutionPolicy Bypass -File infra\implantar-robo.ps1 -EmailAlerta <e-mail do desenvolvedor>
```
O script (`infra/robo-base.bicep` e `infra/robo-job.bicep`) cria ou atualiza:
- identidade `id-nfse-robo`, com permissão de ler os segredos do cofre, gravar no contêiner `nfse-xml` e baixar a imagem;
- registro de imagens `acrinformenfse` (Basic, cerca de US$ 5 por mês) e a primeira imagem, construída no próprio Azure (não precisa de Docker);
- ambiente `cae-informe` (logs no `log-informe`) e o job `nfse-robo`: todo dia às 10:00 UTC (07:00 de Brasília), 0,5 vCPU e 1 GiB, até 4 horas por execução, sem nova tentativa automática;
- grupo de ações `ag-nfse-robo` (e-mail) e o alerta `nfse-robo-sem-execucao-ok`;
- permissões para o GitHub Actions (`github-portal-informe`) construir a imagem e atualizar o job.

O Azure manda um e-mail de confirmação ao entrar no grupo de ações; não precisa responder. Para mudar o horário: `-Horario "0 11 * * *"` (sempre em UTC).

Depois disso, cada push na `main` que mexe em `src/`, `pyproject.toml` ou no `Dockerfile` roda o workflow `robo`: testes, nova imagem e job atualizado.

## 3. Teste da procuração (no job)

```powershell
powershell -ExecutionPolicy Bypass -File infra\testar-procuracao.ps1 -Com <CNPJ com procuração> -Sem <CNPJ sem procuração>
```
Ele dispara uma execução só com essas empresas (variável `NFSE_ROBO_EMPRESAS`, tirada logo depois), espera terminar e diz onde ver o resultado: no painel, a coluna **Procuração** mostra "ok" para a primeira e "sem procuração" para a segunda; o log completo fica em **Portal do Azure → nfse-robo → Histórico de execuções → Logs do console**.

Rodar o robô completo fora do horário: `az containerapp job start -n nfse-robo -g portal-informe-producao`.

## 4. Desligar o robô do computador do escritório

Só depois de ver o job rodar bem:
1. Remova a tarefa agendada local: `Unregister-ScheduledTask -TaskName "nfse-robo-diario" -Confirm:$false` (e `nfse-certificados-mensal`, se ainda existir). Os dois robôs ao mesmo tempo não estragam nada (o NSU é o mesmo no banco e as notas não se repetem), mas gastam consultas ao ADN à toa.
2. Opcional, para guardar o histórico no Blob: no computador do escritório, com `NFSE_BLOB_URL=https://stinformearquivos.blob.core.windows.net` no `.env` e uma conta com o papel **Storage Blob Data Contributor** no contêiner `nfse-xml` (`az login`), rode `nfse-empresas enviar-xmls`. As notas já estão no banco; isso só copia os arquivos XML antigos.

## Custos (estimativa; confira na calculadora do Azure)

- Container Apps em consumo: paga só os minutos de execução; uma execução diária costuma caber na franquia mensal gratuita.
- Container Registry Basic: cerca de US$ 5 por mês.
- Blob Storage: centavos (XMLs de poucos KB).
- Alerta de log com avaliação de hora em hora: cerca de US$ 1,50 por mês.

## Banco sem restrição de IP

O job não tem IP de saída fixo, então o Supabase fica aberto a qualquer IP, protegido pelo usuário `nfse_robo` com senha forte e pela conexão com SSL. Para restringir por IP no futuro, o ambiente precisaria de rede virtual com gateway NAT (custo mensal fixo).

## Rodar localmente (desenvolvimento)

`nfse-robo` faz o mesmo que o job. Sem `NFSE_BLOB_URL`, os XMLs ficam em `data/notas/`. Os scripts `scripts\rodar-robo.ps1` e `scripts\agendar.ps1` continuam no repositório para quem precisar rodar o robô num computador, mas não fazem mais parte da produção.
