"""Execução completa do robô, do jeito que o job agendado na nuvem (Azure Container Apps) roda:

    1. nfse-empresas sincronizar   cadastro das empresas ativas do Acessórias (se falhar, segue com o do banco)
    2. nfse-baixar                 ADN de todas as empresas, com o certificado da Informe + importação

Uso:
    nfse-robo                                   # o que o job roda todo dia
    nfse-robo --empresa 12345678000190          # só essas empresas, sem sincronizar (teste da procuração)
    nfse-robo --forcar
    NFSE_ROBO_EMPRESAS=CNPJ1,CNPJ2 nfse-robo    # o mesmo que --empresa, por variável de ambiente (é como o
                                                # infra/testar-procuracao.ps1 dispara o teste no job)

Falha (código de saída 1 e e-mail ao desenvolvedor, ver services/alerta.py) quando o robô não consegue
trabalhar: configuração, certificado, banco ou Blob Storage com problema, nenhuma empresa no cadastro, ou
todas as empresas terminando com erro. Empresa sem procuração ou com erro isolado não é falha do robô:
aparece no dashboard.

No fim de toda execução bem-sucedida o log recebe a marca NFSE_ROBO_OK. O alerta do Azure Monitor avisa
quando ela some (job que nem rodou, travou ou foi encerrado pelo limite de tempo).
"""
from __future__ import annotations

import argparse
import logging
import os
import re
import sys
import traceback
from datetime import datetime

from nfse.clients.acessorias import AcessoriasClient, ErroAcessorias
from nfse.config.certificado import CertificadoIndisponivel
from nfse.config.settings import ConfigError, get_settings
from nfse.data import ERROS_BANCO
from nfse.domain.documentos import so_digitos
from nfse.services import alerta, sincronizar_service
from nfse.services.robo_service import AGUARDANDO, ERRO, OK, SEM_PROCURACAO, RoboService

MARCA_OK = "NFSE_ROBO_OK"
MARCA_FALHA = "NFSE_ROBO_FALHA"


class Registro:
    """Imprime (log do contêiner) e guarda as linhas para o e-mail de alerta."""

    def __init__(self):
        self.linhas: list[str] = []

    def __call__(self, texto: str = ""):
        print(texto, flush=True)
        self.linhas.append(texto)


def linha_empresa(r) -> str:
    from nfse.cli.baixar import SIMBOLOS
    return (f"  [{SIMBOLOS[r.situacao]}] {r.cnpj} {r.nome[:45]:<45} "
            f"{r.novos:>4} novos, {r.importadas:>4} importadas  {r.mensagem}")


def _falhar(dizer: Registro, motivo: str) -> int:
    dizer(f"{MARCA_FALHA}: {motivo}")
    corpo = (f"O robô de NFS-e falhou em {datetime.now():%d/%m/%Y %H:%M}.\n\nMotivo: {motivo}\n\n"
             "Log da execução:\n\n" + "\n".join(dizer.linhas))
    alerta.enviar(f"[NFS-e] Robô falhou: {motivo[:120]}", corpo)
    return 1


def executar(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Robô completo: Acessórias + ADN de todas as empresas.")
    ap.add_argument("--empresa", action="append", help="só este CNPJ, sem sincronizar (pode repetir)")
    ap.add_argument("--forcar", action="store_true", help="ignora a regra de 1 hora e reimporta os XMLs")
    ap.add_argument("--sem-sincronizar", action="store_true", help="não lê o Acessórias")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.WARNING, format="  %(message)s")
    dizer = Registro()
    dizer(f"==== robô NFS-e, início {datetime.now():%Y-%m-%d %H:%M:%S}")

    try:
        cfg = get_settings()
    except ConfigError as e:
        return _falhar(dizer, f"configuração inválida: {e}")

    pedidas = args.empresa or re.split(r"[\s,;]+", os.environ.get("NFSE_ROBO_EMPRESAS") or "")
    cnpjs = [so_digitos(c) for c in pedidas if so_digitos(c)] or None
    if cnpjs:
        dizer(f"Só as empresas: {', '.join(cnpjs)}")
    if not cnpjs and not args.sem_sincronizar:
        try:
            r = sincronizar_service.sincronizar(AcessoriasClient(cfg.acessorias_api_url, cfg.acessorias_api_token),
                                                cfg.destino, cfg.acessorias_campo_dominio)
            dizer(f"Acessórias: {r.lidas} lidas, {r.novas} novas, {r.atualizadas} atualizadas, "
                  f"{r.inativadas} inativadas.")
        except (ErroAcessorias, ConfigError, *ERROS_BANCO) as e:
            dizer(f"AVISO: a sincronização com o Acessórias falhou; seguindo com o cadastro do banco. ({e})")

    try:
        from nfse.cli.baixar import descrever
        certificado = cfg.certificado()
        dizer(descrever(certificado))
        robo = RoboService(cfg.destino, cfg.armazem(), cfg.adn_base_url, certificado, paralelo=cfg.paralelo)
        dizer(f"Consultando {cfg.adn_base_url}...")
        resultados = robo.executar(cnpjs, forcar=args.forcar, ao_concluir=lambda r: dizer(linha_empresa(r)))
    except (ConfigError, CertificadoIndisponivel) as e:
        return _falhar(dizer, str(e))
    except ERROS_BANCO as e:
        return _falhar(dizer, f"banco de notas: {str(e).strip().splitlines()[0]}")
    except Exception as e:  # Blob Storage, bibliotecas, falha inesperada: o job falha e avisa
        dizer(traceback.format_exc())
        return _falhar(dizer, f"falha inesperada ({type(e).__name__}: {str(e)[:200]})")

    if not resultados:
        return _falhar(dizer, "nenhuma empresa ativa no cadastro (ou CNPJ informado fora do cadastro)")
    contagem = {s: sum(1 for r in resultados if r.situacao == s) for s in (OK, AGUARDANDO, SEM_PROCURACAO, ERRO)}
    dizer(f"\nResumo: {len(resultados)} empresa(s): {contagem[OK]} ok, {contagem[AGUARDANDO]} aguardando a regra de "
          f"1 hora, {contagem[SEM_PROCURACAO]} sem procuração, {contagem[ERRO]} com erro. "
          f"{sum(r.novos for r in resultados)} XMLs novos, {sum(r.importadas for r in resultados)} notas importadas.")
    if contagem[ERRO] == len(resultados):
        return _falhar(dizer, f"todas as {len(resultados)} empresas terminaram com erro "
                              f"(a primeira: {resultados[0].mensagem[:200]})")
    dizer(f"{MARCA_OK} {datetime.now():%Y-%m-%d %H:%M:%S}")
    return 0


def main(argv=None) -> int:
    try:
        return executar(argv)
    except SystemExit:
        raise
    except BaseException as e:  # última rede: nunca sair sem avisar
        traceback.print_exc()
        alerta.enviar("[NFS-e] Robô falhou", f"Falha não tratada: {type(e).__name__}\n\n{traceback.format_exc()}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
