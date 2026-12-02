"""Cadastro das empresas para o robô de NFS-e.

Uso:
    nfse-empresas sincronizar                 # empresas ativas do Acessórias (razão social, regime, código...)
    nfse-empresas certificado                 # confere o certificado A1 da Informe (Key Vault): titular, validade
    nfse-empresas codigos planilha.csv        # código do Domínio: colunas cnpj + codigo
    nfse-empresas listar [--pendencias]       # situação de cada empresa no ADN (--pendencias: sem procuração/erro)
    nfse-empresas migrar                      # uma vez: XMLs e estado da versão de uma empresa só
    nfse-empresas enviar-xmls                 # uma vez: copia os XMLs da pasta local para o Blob Storage

O robô usa um certificado só, o da Informe, e cada cliente dá procuração eletrônica à Informe no e-CAC
(veja docs/procuracao.md).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from nfse.clients.acessorias import AcessoriasClient, ErroAcessorias
from nfse.config.certificado import CertificadoIndisponivel
from nfse.config.settings import ConfigError, get_settings
from nfse.data import ERROS_BANCO, EmpresasRepository, conectar
from nfse.services import migracao_service, sincronizar_service
from nfse.services.robo_service import ERRO, SEM_PROCURACAO


def _listar(itens: list[str], titulo: str, limite: int = 15):
    if not itens:
        return
    print(f"  {titulo} ({len(itens)}):")
    for i in itens[:limite]:
        print(f"    - {i}")
    if len(itens) > limite:
        print(f"    ... e mais {len(itens) - limite}")


def cmd_sincronizar(cfg, args) -> int:
    cliente = AcessoriasClient(cfg.acessorias_api_url, cfg.acessorias_api_token)
    print("Lendo as empresas ativas do Acessórias...")
    r = sincronizar_service.sincronizar(cliente, cfg.destino, cfg.acessorias_campo_dominio)
    print(f"{r.lidas} lidas: {r.novas} novas, {r.atualizadas} atualizadas, {r.ignoradas} ignoradas (CPF/CAEPF), "
          f"{r.inativadas} inativadas.")
    if r.sem_codigo_dominio:
        print(f"  {r.sem_codigo_dominio} empresas ativas sem código do Domínio. Configure ACESSORIAS_CAMPO_DOMINIO "
              "ou importe com: nfse-empresas codigos planilha.csv")
    for a in r.avisos:
        print(f"  AVISO: {a}")
    return 0


def cmd_certificado(cfg, args) -> int:
    from nfse.cli.baixar import descrever
    print(descrever(cfg.certificado()))
    return 0


def cmd_codigos(cfg, args) -> int:
    feitas, avisos = sincronizar_service.importar_codigos_dominio(Path(args.planilha), cfg.destino)
    print(f"{feitas} códigos do Domínio gravados.")
    _listar(avisos, "linhas com problema", limite=50)
    return 0


def cmd_listar(cfg, args) -> int:
    with conectar(cfg.destino) as con:
        empresas = EmpresasRepository(con).listar(so_ativas=not args.todas)
    print(f"{'CNPJ':<15}{'Domínio':<9}{'Regime':<18}{'ADN':<16}Razão social")
    mostradas = 0
    for e in empresas:
        if args.pendencias and e.robo_situacao not in (SEM_PROCURACAO, ERRO):
            continue
        mostradas += 1
        print(f"{e.cnpj:<15}{e.codigo_dominio[:8]:<9}{e.regime[:17]:<18}{(e.robo_situacao or 'não consultada'):<16}"
              f"{e.razao_social[:60]}")
        if args.pendencias and e.robo_mensagem:
            print(f"{'':<58}{e.robo_mensagem[:140]}")
    print(f"{mostradas} empresa(s).")
    return 0


def cmd_migrar(cfg, args) -> int:
    if not cfg.cnpj_empresa:
        print("ERRO: a migração precisa de CNPJ_EMPRESA no .env (o CNPJ das notas que já estão no banco).")
        return 1
    r = migracao_service.migrar(cfg.destino, cfg.pasta_notas, cfg.arquivo_estado, cfg.cnpj_empresa)
    print(f"Banco migrado. {r.pastas_movidas} pastas de competência movidas para {cfg.pasta_notas / cfg.cnpj_empresa}.")
    if r.nsu_migrado:
        print(f"Último NSU ({r.nsu_migrado}) passado para a empresa {cfg.cnpj_empresa}.")
    return 0


def cmd_enviar_xmls(cfg, args) -> int:
    """Copia <PASTA_NOTAS>/<cnpj>/AAAA-MM/*.xml para o Blob Storage (o que já existe lá é pulado)."""
    from nfse.data.xml_storage import BlobXmlStorage, conteiner_blob
    from nfse.domain.documentos import cnpj_valido
    if not cfg.blob_url:
        print("ERRO: configure NFSE_BLOB_URL (e NFSE_BLOB_CONTAINER, se não for nfse-xml) no .env.")
        return 1
    if not cfg.pasta_notas.is_dir():
        print(f"ERRO: pasta de notas não encontrada: {cfg.pasta_notas}")
        return 1
    conteiner = conteiner_blob(cfg.blob_url, cfg.blob_conteiner)
    total_novos = total = 0
    for pasta in sorted(p for p in cfg.pasta_notas.iterdir() if p.is_dir() and cnpj_valido(p.name)):
        destino, novos, arquivos = BlobXmlStorage(conteiner, pasta.name), 0, 0
        for arq in sorted(pasta.rglob("*.xml")):
            competencia = arq.parent.name
            arquivos += 1
            novos += destino.gravar(competencia, arq.name, arq.read_bytes())
        total, total_novos = total + arquivos, total_novos + novos
        print(f"{pasta.name}: {arquivos} XMLs, {novos} enviados")
    print(f"{total} XMLs na pasta, {total_novos} enviados para {cfg.blob_url}/{cfg.blob_conteiner}.")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Cadastro das empresas do robô de NFS-e.")
    sub = ap.add_subparsers(dest="comando", required=True)
    sub.add_parser("sincronizar", help="importa/atualiza as empresas ativas do Acessórias")
    sub.add_parser("certificado", help="confere o certificado A1 da Informe (Key Vault ou CERT_PFX)")
    p = sub.add_parser("codigos", help="importa códigos do Domínio de uma planilha CSV (cnpj + codigo)")
    p.add_argument("planilha")
    p = sub.add_parser("listar", help="situação das empresas")
    p.add_argument("--todas", action="store_true", help="inclui as inativas")
    p.add_argument("--pendencias", action="store_true", help="só as sem procuração ou com erro na última consulta")
    sub.add_parser("migrar", help="migra os dados da versão de uma empresa só")
    sub.add_parser("enviar-xmls", help="copia os XMLs da pasta local (PASTA_NOTAS) para o Blob Storage")
    args = ap.parse_args(argv)

    comandos = {"sincronizar": cmd_sincronizar, "certificado": cmd_certificado, "codigos": cmd_codigos,
                "listar": cmd_listar, "migrar": cmd_migrar, "enviar-xmls": cmd_enviar_xmls}
    try:
        return comandos[args.comando](get_settings(), args)
    except (ConfigError, ErroAcessorias, CertificadoIndisponivel, OSError) as e:
        print(f"ERRO: {e}")
        return 1
    except ERROS_BANCO as e:
        print(f"ERRO no banco de notas: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
