# Arquitetura

```
   web     cli
      \     /
      services            robo · download · import · relatorios · sincronizar · migracao
     /    |    \
clients  data  parsers    adn/client, acessorias · banco, empresas, xml_storage · nfse/evento/codec
     \    |    /
      domain              Nota, TipoNota, StatusNota, regras
config  (usada por cli/web para montar as peças; o certificado da Informe só chega ao clients)
```

| Camada | Pode importar | Não pode |
|---|---|---|
| `domain` | nada do projeto | I/O, pandas, requests |
| `config.certificado` | Azure Key Vault (`azure-identity`, `azure-keyvault-secrets`), `cryptography` | banco, disco (o certificado só fica na memória) |
| `parsers` | `domain` | banco, rede |
| `clients/adn` | `config.CertificadoA1` | banco, arquivos de notas |
| `data` | `domain` | rede, pandas |
| `services` | `clients`, `data`, `parsers`, `domain` | fastapi, print |
| `cli`, `web` | tudo acima + `config` | regra de negócio |

## Fluxos
- **Cadastro**: `cli/empresas sincronizar` → `AcessoriasClient.listar_ativas` → `mapear` (regime normalizado) → `EmpresasRepository`.
- **Certificado**: `Settings.certificado()` → `config.certificado.carregar` → Key Vault (ou `CERT_PFX` em testes) → `abrir` (e-CNPJ, chave privada, validade). Um só para todas as empresas.
- **Robô (job da nuvem)**: `cli/robo` → sincronizar → baixar → alerta por e-mail (`services/alerta`) se falhar; marca `NFSE_ROBO_OK` no log.
- **Baixar**: `cli/baixar` → `RoboService` → por empresa, em paralelo: `DownloadService` (`AdnClient` com o certificado da Informe e `cnpjConsulta` = empresa; sem procuração → `sem_procuracao`, `EstadoBanco`, armazém da empresa (`BlobXmlStorage` no Blob Storage, ou `XmlStorage(<pasta>/<cnpj>)`)) → depois, uma por vez, `ImportService` só com os XMLs recém-gravados.
- **Importar**: `ImportService(empresa)` → `XmlStorage.listar` → `parsers` → `NotasRepository(empresa)` (ignora (empresa, chave) repetida) → cancelamentos.
- **Dashboard web**: carteira = `carregar_empresas` + `carregar_resumo` (agregado no banco) → `carteira`; empresa = `carregar_notas(cnpj)` → `recortar` → `totais`/`mensal`/`ranking`.

Visão geral da versão multiempresa: `docs/multiempresa.md`.

## Configuração
`nfse.config.get_settings()` lê variáveis de ambiente e `.env` (nessa prioridade), valida o CNPJ e
resolve caminhos relativos a partir da raiz do projeto. `.env` alternativo: `NFSE_ENV_FILE=...`.
