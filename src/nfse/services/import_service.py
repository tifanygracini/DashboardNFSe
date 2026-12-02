"""XMLs de uma empresa (pasta local ou Blob Storage) -> banco.

Pode rodar várias vezes: (empresa, chave de acesso) evita duplicidade.
"""
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

from nfse.data import DestinoBanco, NotasRepository, conectar
from nfse.data.xml_storage import Armazem
from nfse.parsers.evento_parser import chave_cancelada
from nfse.parsers.nfse_parser import ler_nota


@dataclass
class ResultadoImportacao:
    novas: int = 0
    existentes: int = 0
    cancelamentos: int = 0
    canceladas: int = 0          # notas que mudaram para CANCELADA nesta execução
    avisos: list[str] = field(default_factory=list)
    falhas: list[str] = field(default_factory=list)

    @property
    def erros(self) -> int:
        return len(self.falhas)


class ImportService:
    def __init__(self, storage: Armazem, destino: DestinoBanco, cnpj_empresa: str):
        self.storage = storage
        self.destino = destino
        self.cnpj_empresa = cnpj_empresa

    def importar(self, itens: list | None = None) -> ResultadoImportacao:
        """`itens`: só esses arquivos (os recém-baixados); None = todos os XMLs da empresa."""
        res = ResultadoImportacao()
        cancelamentos: list[str] = []
        with conectar(self.destino) as con:
            repo = NotasRepository(con, self.cnpj_empresa)
            for arq in (self.storage.listar() if itens is None else itens):
                try:
                    raiz = ET.fromstring(self.storage.ler(arq))
                    chave = chave_cancelada(raiz)
                    if chave:
                        cancelamentos.append(chave)
                        continue
                    nota = ler_nota(raiz, self.cnpj_empresa, arq.name)
                    if nota is None:
                        res.avisos.append(f"{arq.name} não é uma NFS-e; pulado.")
                        continue
                    if repo.inserir(nota):
                        res.novas += 1
                    else:
                        res.existentes += 1
                except (ET.ParseError, ValueError, KeyError) as e:
                    res.falhas.append(f"{arq.name}: {e}")
            res.cancelamentos = len(cancelamentos)
            res.canceladas = repo.marcar_canceladas(cancelamentos)
        return res
