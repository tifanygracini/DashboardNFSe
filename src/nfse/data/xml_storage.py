"""XMLs de uma empresa, organizados por competência: <raiz>/<cnpj>/AAAA-MM/<arquivo>.xml

Dois lugares possíveis, com a mesma interface:
  XmlStorage      pasta local (computador do escritório, testes)
  BlobXmlStorage  Azure Blob Storage (robô na nuvem): blob "<cnpj>/AAAA-MM/<arquivo>.xml" num contêiner

Cada armazém lembra os arquivos que gravou (`novos`): o robô importa só esses, em vez de reler todos
os XMLs da empresa a cada execução.
"""
from __future__ import annotations

import re
from pathlib import Path, PurePosixPath
from typing import Callable, Protocol, Union

_NOME_SEGURO = re.compile(r"[\w.-]+")

ItemXml = Union[Path, PurePosixPath]  # os dois têm .name


def _validar(*partes: str):
    for parte in partes:
        if not _NOME_SEGURO.fullmatch(parte) or parte in (".", ".."):
            raise ValueError(f"nome de arquivo inválido: {parte!r}")


class Armazem(Protocol):
    novos: list

    def gravar(self, competencia: str, nome: str, conteudo: bytes) -> bool: ...
    def listar(self) -> list: ...
    def ler(self, item) -> bytes: ...


class XmlStorage:
    """Pasta local: <pasta>/AAAA-MM/<arquivo>.xml (a pasta já é a da empresa)."""

    def __init__(self, pasta: Path):
        self.pasta = pasta
        self.novos: list[Path] = []

    def gravar(self, competencia: str, nome: str, conteudo: bytes) -> bool:
        """Grava se ainda não existir. Devolve True se o arquivo é novo."""
        _validar(competencia, nome)
        destino = self.pasta / competencia / nome
        if destino.exists():
            return False
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_bytes(conteudo)
        self.novos.append(destino)
        return True

    def listar(self) -> list[Path]:
        return sorted(self.pasta.rglob("*.xml")) if self.pasta.exists() else []

    def ler(self, item: Path) -> bytes:
        return Path(item).read_bytes()


class BlobXmlStorage:
    """Contêiner do Azure Blob Storage: blobs "<cnpj>/AAAA-MM/<arquivo>.xml"."""

    def __init__(self, conteiner, cnpj: str):
        _validar(cnpj)
        self.conteiner = conteiner        # azure.storage.blob.ContainerClient (seguro entre threads)
        self.prefixo = f"{cnpj}/"
        self.novos: list[PurePosixPath] = []

    def gravar(self, competencia: str, nome: str, conteudo: bytes) -> bool:
        from azure.core.exceptions import ResourceExistsError
        from azure.storage.blob import ContentSettings
        _validar(competencia, nome)
        caminho = f"{self.prefixo}{competencia}/{nome}"
        try:
            self.conteiner.upload_blob(caminho, conteudo, overwrite=False,
                                       content_settings=ContentSettings(content_type="application/xml"))
        except ResourceExistsError:
            return False
        self.novos.append(PurePosixPath(caminho))
        return True

    def listar(self) -> list[PurePosixPath]:
        return sorted(PurePosixPath(b.name) for b in self.conteiner.list_blobs(name_starts_with=self.prefixo)
                      if b.name.lower().endswith(".xml"))

    def ler(self, item: PurePosixPath) -> bytes:
        return self.conteiner.download_blob(str(item)).readall()


def conteiner_blob(url_conta: str, conteiner: str):
    """ContainerClient autenticado pelo DefaultAzureCredential (identidade gerenciada no Azure, az login local)."""
    try:
        from azure.identity import DefaultAzureCredential
        from azure.storage.blob import ContainerClient
    except ImportError:
        raise RuntimeError('Faltam as bibliotecas do Azure. Rode: pip install -e ".[azure]"') from None
    return ContainerClient(account_url=url_conta, container_name=conteiner, credential=DefaultAzureCredential())


def fabrica_armazem(pasta_notas: Path, blob_url: str = "", blob_conteiner: str = "",
                    conteiner=None) -> Callable[[str], Armazem]:
    """Função CNPJ -> armazém da empresa: Blob Storage se configurado, senão a pasta local."""
    if blob_url:
        cliente = conteiner or conteiner_blob(blob_url, blob_conteiner)
        return lambda cnpj: BlobXmlStorage(cliente, cnpj)
    return lambda cnpj: XmlStorage(pasta_notas / cnpj)
