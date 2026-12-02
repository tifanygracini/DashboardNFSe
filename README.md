# NFS-e → Dashboard

Baixa as NFS-e de **todas as empresas clientes do escritório** no ADN (Ambiente de Dados Nacional), com o certificado A1 da Informe e a procuração eletrônica (e-CAC) de cada cliente, grava no banco e mostra num dashboard com filtros por regime, razão social, CNPJ e código do Domínio. O cadastro das empresas vem do Acessórias. O robô roda na nuvem, num job agendado do Azure Container Apps (`docs/robo-nuvem.md`). Detalhes: `docs/multiempresa.md` e `docs/procuracao.md` (certificado no Azure Key Vault).

## Instalação (Windows, PowerShell, na raiz do projeto)
```powershell
python -m venv .venv
.venv\Scripts\pip install -e ".[azure]"    # ou: pip install -e ".[azure,dev]"
copy .env.example .env                    # e preencha
```

## Uso
| Comando | O que faz |
|---|---|
| `nfse-empresas sincronizar` | cadastro das empresas ativas do Acessórias |
| `nfse-empresas certificado` | confere o certificado A1 da Informe no Key Vault (titular e validade) |
| `nfse-empresas listar --pendencias` | empresas sem procuração ou com erro na última consulta ao ADN |
| `nfse-robo` | o que o job da nuvem roda: `sincronizar` + `nfse-baixar`, com alerta por e-mail se falhar |
| `nfse-baixar` | baixa do ADN (Blob Storage, ou `data/notas/<cnpj>/AAAA-MM/` sem `NFSE_BLOB_URL`) e importa as novas |
| `nfse-importar` | (re)importa os XMLs de `data/notas/<cnpj>/` para o banco |
| `infra\implantar-robo.ps1` | cria/atualiza o robô na nuvem (job, registro, identidade, alerta) |
| `infra\testar-procuracao.ps1` | dispara no job o teste da procuração para alguns CNPJs |

## Treinar sem certificado
Com `CNPJ_EMPRESA=11223344000186` no `.env` (a empresa entra no cadastro sozinha):
```powershell
python tools\fake_adn.py --xmls tests\fixtures\xml
nfse-baixar --base-url http://127.0.0.1:8787 --sem-certificado --forcar
# para ver uma empresa "sem procuração": fake_adn.py ... --sem-procuracao <CNPJ>
```
`tools\gerar_notas_exemplo.py <pasta>` gera outro lote de XMLs fictícios.

## Testes
```powershell
pip install -e ".[dev]"
pytest
```

Estrutura e regras de dependência entre camadas: `docs/arquitetura.md`.

## Dashboard web (FastAPI, login do Portal Informe)
`uvicorn nfse.web.asgi:app` abre o painel. Como rodar e publicar no Azure: `docs/web.md`.
