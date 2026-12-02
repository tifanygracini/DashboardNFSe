# NFS-e de todas as empresas do escritório

A partir da versão 0.4, o robô e o dashboard trabalham com **todas as empresas clientes**, e não só com a Informe.

```
Acessórias (API) ──► nfse-empresas sincronizar ──► nfse.empresas   razão social, fantasia, CNPJ, regime, código Domínio
Azure Key Vault   ──► certificado A1 da Informe (um só), com a procuração eletrônica de cada cliente no e-CAC

ADN ──► nfse-baixar (paralelo, uma consulta por empresa) ──► data/notas/<cnpj>/AAAA-MM/*.xml ──► nfse.notas
                                                                                     (empresa_cnpj, chave)
dashboard web:  /                 todas as empresas, com filtros
                /empresa/<cnpj>   o dashboard de sempre, de uma empresa
```

## O que muda no banco

| Tabela | Conteúdo |
|---|---|
| `notas` | ganhou `empresa_cnpj`. A chave primária passou a ser `(empresa_cnpj, chave)`: uma nota entre dois clientes do escritório é **emitida** para um e **recebida** para o outro |
| `empresas` (nova) | cadastro vindo do Acessórias + estado do robô no ADN (último NSU, última consulta, situação e mensagem da última execução; "sem_procuracao" quando o ADN recusa o certificado da Informe) |

A migração é automática na primeira execução do robô (`nfse-empresas migrar`): as notas que já estão no banco passam a ser da empresa do `CNPJ_EMPRESA`.
O estado do robô deixou o `data/adn_estado.json` e passou para a tabela `empresas` (uma linha por empresa). A migração copia o último NSU.

No Supabase, o papel `nfse_robo` é dono das tabelas, e o `nfse_leitura` (dashboard) só lê. As tabelas novas recebem o `SELECT` sozinhas, pelos privilégios padrão do `sql/setup_postgres.sql`.

## Configuração (.env do computador do robô)

| Variável | Para quê |
|---|---|
| `NFSE_KEYVAULT_URL` / `NFSE_CERT_KEYVAULT` | Key Vault e nome do certificado A1 da Informe (veja `docs/procuracao.md`) |
| `ACESSORIAS_API_TOKEN` | token da API do Acessórias (o mesmo da Auditoria de Folha e do Alerta de Pendências) |
| `ACESSORIAS_CAMPO_DOMINIO` | nome do campo do Acessórias que tem o código da empresa no Domínio (veja abaixo) |
| `NFSE_PARALELO` | quantas empresas o robô consulta no ADN ao mesmo tempo (padrão 4, máximo 16) |
| `CNPJ_EMPRESA` | agora é opcional: só serve para a migração (dono das notas antigas) |
| `CERT_PFX` / `CERT_SENHA` | só para testes: o `.pfx` da Informe em arquivo, no lugar do Key Vault |

### Código do Domínio

A API do Acessórias não traz o código do Domínio num campo padrão. Há dois caminhos:
- se o escritório guarda o código num campo do Acessórias, informe o nome dele em `ACESSORIAS_CAMPO_DOMINIO` (use `ID` se o código do Acessórias for o mesmo do Domínio);
- senão, importe uma planilha CSV com as colunas `cnpj;codigo`: `nfse-empresas codigos codigos.csv` (exportada do Domínio, por exemplo).
A sincronização nunca apaga um código que já está gravado.

### Certificado e procuração

Desde a versão 0.5 o robô usa só o certificado da Informe, guardado no Azure Key Vault, e cada cliente dá procuração eletrônica à Informe no e-CAC. A varredura da pasta de certificados, as senhas no Gerenciador de Credenciais e a tarefa mensal saíram. Tudo sobre isso: `docs/procuracao.md`.

## Comandos

| Comando | O que faz |
|---|---|
| `nfse-empresas sincronizar` | empresas ativas do Acessórias → banco. Quem sai da lista de ativas é marcado como inativa e o robô para de consultar |
| `nfse-empresas certificado` | confere o certificado da Informe no Key Vault: titular, validade, origem |
| `nfse-empresas listar --pendencias` | empresas sem procuração ou com erro na última consulta ao ADN, com a mensagem |
| `nfse-baixar` | ADN de todas as empresas ativas, com o certificado da Informe. Um erro numa empresa (sem procuração, por exemplo) não para as outras |
| `nfse-baixar --empresa 12345678000190` | só uma empresa (pode repetir) |
| `nfse-importar [--empresa ...]` | reimporta os XMLs da pasta de cada empresa |
| `nfse-empresas migrar` | uma vez, na passagem da versão de uma empresa só |

O `scripts\rodar-robo.ps1` (chamado pela Tarefa Agendada) roda, nesta ordem: `sincronizar` e `nfse-baixar`.

## Dashboard

**Tela inicial — todas as empresas**
- busca por razão social, nome fantasia, CNPJ (inteiro, com máscara ou pedaço) ou código do Domínio; sem diferença de acentos e maiúsculas;
- filtro por regime tributário, em botões com a quantidade de empresas de cada um. O texto livre do Acessórias é agrupado em Simples Nacional, MEI, Lucro Presumido, Lucro Real, Imunes e isentas e Outros. O texto original aparece ao passar o mouse;
- situação: com notas no período, sem notas, sem procuração para a Informe, robô com erro;
- período (padrão: últimos 12 meses com notas) e ordenação (faturamento, razão social, código do Domínio, nº de notas);
- totais da seleção (com quantas estão sem procuração), gráfico mensal da seleção e a tabela de empresas, com a situação da procuração e da última consulta ao ADN;
- **Exportar lista (CSV)** com a seleção (permissão `nfse:exportar`, fica no histórico do portal).

**Uma única empresa** — escolhendo uma empresa no seletor **Empresa** (que já aplica ao escolher), ou quando a busca e os filtros deixam só uma, a tela se adapta: some a tabela e os botões de regime, e entram a ficha da empresa, métricas próprias (faturamento no período e notas emitidas com a variação contra o período anterior de mesmo tamanho, ticket médio por nota, média mensal e receita dos últimos 12 meses, a base do RBT12 do Simples) e três gráficos:
- **Evolução do faturamento**: faturamento mês a mês (meses sem nota aparecem com zero) e média móvel de 3 meses;
- **Notas emitidas por mês**: quantidade de notas e, no eixo da direita, o ticket médio;
- **Faturamento acumulado no ano**: uma linha por ano (até 3), para comparar o ano atual com os anteriores.
O botão "Ver notas e rankings" abre a tela da empresa no mesmo período.

**Tela da empresa** — os mesmos três gráficos de evolução, e o dashboard que já existia (totais, gráfico, rankings, notas, exportação), com a ficha da empresa no topo: código do Domínio, regime, procuração e última consulta ao ADN (com a mensagem de erro, quando houver). O "← Todas as empresas" volta para a lista com os mesmos filtros.

## Passo a passo da virada

> Desde a versão 0.6 o robô roda no Azure (`docs/robo-nuvem.md`). Os passos abaixo são os da virada para a versão multiempresa; os de agendamento (1 e 9) foram substituídos pelo job da nuvem.

1. No computador do robô: `git pull`, `venv\Scripts\pip install -e ".[azure]"`.
2. No `.env`: `NFSE_KEYVAULT_URL`, `ACESSORIAS_API_TOKEN` e, se for o caso, `ACESSORIAS_CAMPO_DOMINIO`. Mantenha o `CNPJ_EMPRESA`.
3. `nfse-empresas migrar` (banco, XMLs e último NSU da Informe).
4. `nfse-empresas sincronizar`.
5. Certificado da Informe no Key Vault e acesso do robô a ele: `docs/procuracao.md`, passos 2 e 3. Confira com `nfse-empresas certificado`.
6. Procurações dos clientes no e-CAC (`docs/procuracao.md`, passo 1).
7. Opcional: `nfse-empresas codigos codigos.csv`.
8. `nfse-baixar` à mão uma vez (a primeira carga de cada empresa baixa todo o histórico disponível no ADN, 20 lotes de 50 documentos por execução; empresas com muitas notas completam nas execuções seguintes). As que aparecerem como "sem procuração" ficam para o passo 6.
9. `powershell -ExecutionPolicy Bypass -File scripts\agendar.ps1`: cria a tarefa diária do robô (e remove a mensal de certificados da versão 0.4, se existir).
10. Publicar a nova versão do dashboard web (`.github/workflows/web.yml`). Ela lê o banco já migrado; antes da migração, mostra um aviso pedindo para rodar o passo 3.
