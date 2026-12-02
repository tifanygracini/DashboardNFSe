"""Leitura única e validada das configurações.

Ordem de prioridade: variável de ambiente do sistema > arquivo .env > valor padrão.
No Azure App Service, as configurações do app viram variáveis de ambiente, então não é preciso .env lá.
O .env é lido com dotenv_values (não altera os.environ, então não vaza para subprocessos).
Caminhos relativos são resolvidos a partir da raiz do projeto, não da pasta de onde se rodou o comando.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from dotenv import dotenv_values

from nfse.config.certificado import NOME_PADRAO_KEYVAULT
from nfse.config.secret import Segredo
from nfse.domain.documentos import cnpj_valido, so_digitos


def _raiz_projeto() -> Path:
    """Raiz do repositório. Instalado sem -e (ex.: na nuvem), cai para NFSE_RAIZ ou a pasta atual."""
    candidata = Path(__file__).resolve().parents[3]
    if (candidata / "pyproject.toml").is_file():
        return candidata
    return Path(os.getenv("NFSE_RAIZ") or Path.cwd()).resolve()


RAIZ_PROJETO = _raiz_projeto()
CHAVES = ("CNPJ_EMPRESA", "CERT_PFX", "CERT_SENHA", "PASTA_NOTAS", "NFSE_BANCO", "NFSE_ESTADO", "ADN_AMBIENTE",
          "NFSE_DATABASE_URL", "NFSE_KEYVAULT_URL", "NFSE_CERT_KEYVAULT", "NFSE_BLOB_URL", "NFSE_BLOB_CONTAINER", "ACESSORIAS_API_URL", "ACESSORIAS_API_TOKEN", "ACESSORIAS_CAMPO_DOMINIO",
          "NFSE_PARALELO")
URLS_ADN = {
    "producao": "https://adn.nfse.gov.br",
    "restrita": "https://adn.producaorestrita.nfse.gov.br",
}


class ConfigError(Exception):
    """Configuração ausente ou inválida. A mensagem nunca contém o valor de segredos."""


# ---------------------------------------------------------------- caminhos
def _caminho(valor: str | None, padrao: str) -> Path:
    p = Path((valor or "").strip().strip('"') or padrao)
    return p if p.is_absolute() else (RAIZ_PROJETO / p).resolve()


# ---------------------------------------------------------------- modelo
@dataclass(frozen=True)
class Settings:
    cnpj_empresa: str               # opcional desde a versão multiempresa: dono das notas antigas (migração)
    pasta_notas: Path               # XMLs em <pasta>/<cnpj>/AAAA-MM/ (quando não há Blob Storage)
    banco: Path
    arquivo_estado: Path            # estado do robô da versão de uma empresa só (lido só na migração)
    adn_ambiente: str
    cert_pfx: Path | None = None    # certificado da Informe em arquivo: só para testes (produção: Key Vault)
    cert_senha: Segredo | None = field(default=None, repr=False)
    database_url: Segredo | None = field(default=None, repr=False)  # PostgreSQL; vazio = SQLite em `banco`
    keyvault_url: str = ""          # Azure Key Vault com o certificado A1 da Informe (procuração dos clientes)
    cert_keyvault: str = NOME_PADRAO_KEYVAULT  # nome do certificado no Key Vault
    blob_url: str = ""              # conta do Azure Blob Storage dos XMLs (robô na nuvem); vazio = pasta_notas
    blob_conteiner: str = "nfse-xml"
    acessorias_api_url: str = "https://api.acessorias.com"
    acessorias_api_token: Segredo | None = field(default=None, repr=False)
    acessorias_campo_dominio: str = ""  # campo do Acessórias com o código da empresa no Domínio
    paralelo: int = 4               # empresas consultadas ao mesmo tempo no ADN

    @property
    def adn_base_url(self) -> str:
        return URLS_ADN[self.adn_ambiente]

    @property
    def destino(self):
        from nfse.data.database import DestinoBanco
        return DestinoBanco(self.banco, self.database_url, self.cnpj_empresa or None)

    def armazem(self):
        """CNPJ -> armazém dos XMLs da empresa (Blob Storage se NFSE_BLOB_URL estiver configurada)."""
        from nfse.data.xml_storage import fabrica_armazem
        return fabrica_armazem(self.pasta_notas, self.blob_url, self.blob_conteiner)

    def certificado(self):
        """Certificado A1 da Informe (Key Vault ou arquivo), aberto e conferido. Só o robô usa."""
        from nfse.config import certificado
        return certificado.carregar(self.keyvault_url, self.cert_keyvault, self.cert_pfx, self.cert_senha)


# ---------------------------------------------------------------- carga
def _ler_fontes(arquivo_env: Path) -> dict[str, str]:
    valores = {k: v for k, v in dotenv_values(arquivo_env).items() if v is not None} if arquivo_env.is_file() else {}
    valores.update({k: os.environ[k] for k in CHAVES if k in os.environ})
    return valores


def carregar(arquivo_env: Path | str | None = None) -> Settings:
    arquivo = Path(arquivo_env or os.getenv("NFSE_ENV_FILE") or RAIZ_PROJETO / ".env")
    v = _ler_fontes(arquivo)

    cnpj = so_digitos(v.get("CNPJ_EMPRESA"))
    if cnpj and not cnpj_valido(cnpj):
        raise ConfigError("CNPJ_EMPRESA inválido: precisa ter 14 dígitos com dígitos verificadores corretos.")

    ambiente = (v.get("ADN_AMBIENTE") or "producao").strip().lower()
    if ambiente not in URLS_ADN:
        raise ConfigError(f"ADN_AMBIENTE deve ser um de: {', '.join(URLS_ADN)}.")

    url = (v.get("NFSE_DATABASE_URL") or "").strip().strip('"')
    if url and not url.startswith(("postgresql://", "postgres://")):
        raise ConfigError("NFSE_DATABASE_URL deve começar com postgresql:// (ou deixe vazia para usar o SQLite).")

    pfx = (v.get("CERT_PFX") or "").strip().strip('"')
    senha = v.get("CERT_SENHA") or ""
    blob = (v.get("NFSE_BLOB_URL") or "").strip().strip('"').rstrip("/")
    if blob and not blob.startswith("https://"):
        raise ConfigError("NFSE_BLOB_URL deve ser o endereço da conta, ex.: https://stinformearquivos.blob.core.windows.net")
    keyvault = (v.get("NFSE_KEYVAULT_URL") or "").strip().strip('"').rstrip("/")
    if keyvault and not keyvault.startswith("https://"):
        raise ConfigError("NFSE_KEYVAULT_URL deve ser o endereço do cofre, ex.: https://kv-informe.vault.azure.net")
    token = (v.get("ACESSORIAS_API_TOKEN") or "").strip()
    try:
        paralelo = max(1, min(16, int(v.get("NFSE_PARALELO") or 4)))
    except ValueError:
        raise ConfigError("NFSE_PARALELO deve ser um número de 1 a 16.") from None

    return Settings(
        cnpj_empresa=cnpj,
        pasta_notas=_caminho(v.get("PASTA_NOTAS"), "data/notas"),
        banco=_caminho(v.get("NFSE_BANCO"), "data/notas.db"),
        arquivo_estado=_caminho(v.get("NFSE_ESTADO"), "data/adn_estado.json"),
        adn_ambiente=ambiente,
        cert_pfx=_caminho(pfx, pfx) if pfx else None,
        cert_senha=Segredo(senha) if senha else None,
        database_url=Segredo(url) if url else None,
        keyvault_url=keyvault,
        blob_url=blob,
        blob_conteiner=(v.get("NFSE_BLOB_CONTAINER") or "").strip() or "nfse-xml",
        cert_keyvault=(v.get("NFSE_CERT_KEYVAULT") or "").strip() or NOME_PADRAO_KEYVAULT,
        acessorias_api_url=(v.get("ACESSORIAS_API_URL") or "https://api.acessorias.com").strip().rstrip("/"),
        acessorias_api_token=Segredo(token) if token else None,
        acessorias_campo_dominio=(v.get("ACESSORIAS_CAMPO_DOMINIO") or "").strip(),
        paralelo=paralelo,
    )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Ponto único de acesso às configurações no resto do sistema."""
    return carregar()
