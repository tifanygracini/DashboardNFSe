"""Empresas clientes do escritório e regras de cadastro (regime tributário, raiz do CNPJ, procuração).

Sem I/O: o cadastro vem do Acessórias (clients.acessorias) e é gravado pelo data.empresas_repository.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from .documentos import so_digitos

# Categorias exibidas no filtro do dashboard, na ordem do menu.
SIMPLES = "Simples Nacional"
MEI = "MEI"
PRESUMIDO = "Lucro Presumido"
REAL = "Lucro Real"
IMUNE = "Imunes e isentas"
OUTROS = "Outros / não informado"
REGIMES = (SIMPLES, MEI, PRESUMIDO, REAL, IMUNE, OUTROS)

# situação da procuração eletrônica (e-CAC) da empresa para a Informe, deduzida da última consulta ao ADN
PROC_OK = "ok"
PROC_SEM = "sem"
PROC_NAO_VERIFICADA = "nao_verificada"


def _sem_acento(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c)).lower()


def normalizar_regime(texto: str | None) -> str:
    """O Acessórias guarda textos livres ("SIMPLES NACIONAL - C Inscrição Estadual e com folha de
    pagamento", "Lucro Presumido - S ...", "MEI - Micro Empreendedor Individual"...). Agrupa nas
    categorias do filtro."""
    t = _sem_acento(texto or "")
    if not t.strip():
        return OUTROS
    if re.search(r"\bmei\b|microempreendedor|micro empreendedor", t):
        return MEI
    if "simples" in t:
        return SIMPLES
    if "presumido" in t:
        return PRESUMIDO
    if re.search(r"lucro real|\breal\b", t):
        return REAL
    if "imune" in t or "isent" in t:
        return IMUNE
    return OUTROS


def raiz(cnpj: str) -> str:
    """8 primeiros dígitos: o ADN aceita o certificado da matriz para consultar as filiais."""
    return so_digitos(cnpj)[:8]


def situacao_procuracao(robo_situacao: str | None) -> str:
    """O ADN só responde (ou aplica a regra de 1 hora) quando a procuração existe; 'sem_procuracao' é a recusa.
    Outros erros (rede, ADN fora do ar) não dizem nada sobre a procuração."""
    if robo_situacao in ("ok", "aguardando"):
        return PROC_OK
    if robo_situacao == "sem_procuracao":
        return PROC_SEM
    return PROC_NAO_VERIFICADA


@dataclass(frozen=True)
class Empresa:
    cnpj: str
    razao_social: str
    fantasia: str = ""
    codigo_dominio: str = ""
    acessorias_id: str = ""
    regime_acessorias: str = ""     # texto original do Acessórias
    regime: str = OUTROS            # categoria normalizada
    grupo: str = ""
    uf: str = ""
    ativa: bool = True
    robo_situacao: str = ""         # última consulta ao ADN: ok, aguardando, sem_procuracao, erro
    robo_mensagem: str = ""

    @property
    def situacao_procuracao(self) -> str:
        return situacao_procuracao(self.robo_situacao)
