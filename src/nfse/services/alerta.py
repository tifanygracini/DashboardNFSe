"""Alerta por e-mail ao desenvolvedor quando o robô falha (Resend, o mesmo serviço de e-mail do Portal).

Configuração só por variáveis de ambiente, para funcionar mesmo quando o resto da configuração está
quebrado (que é justamente quando o alerta mais importa):
  NFSE_ALERTA_EMAIL       destinatário(s), separados por vírgula
  RESEND_API_KEY          chave da API do Resend (no Azure, vem do Key Vault: RESEND-API-KEY)
  NFSE_ALERTA_REMETENTE   opcional; padrão "Robô NFS-e <nao-responda@informecontabil.cnt.br>"

Nunca levanta exceção: um alerta que não sai fica só no log.
"""
from __future__ import annotations

import logging
import os

import requests

log = logging.getLogger(__name__)
URL_RESEND = "https://api.resend.com/emails"
REMETENTE_PADRAO = "Robô NFS-e <nao-responda@informecontabil.cnt.br>"
LIMITE_CORPO = 60_000


def destinatarios() -> list[str]:
    return [e.strip() for e in (os.environ.get("NFSE_ALERTA_EMAIL") or "").split(",") if e.strip()]


def enviar(assunto: str, corpo: str, sessao: requests.Session | None = None) -> bool:
    para = destinatarios()
    chave = (os.environ.get("RESEND_API_KEY") or "").strip()
    if not para or not chave:
        log.warning("alerta por e-mail não configurado (NFSE_ALERTA_EMAIL / RESEND_API_KEY): %s", assunto)
        return False
    dados = {"from": os.environ.get("NFSE_ALERTA_REMETENTE") or REMETENTE_PADRAO, "to": para,
             "subject": assunto[:200], "text": corpo[-LIMITE_CORPO:]}
    try:
        r = (sessao or requests).post(URL_RESEND, json=dados, timeout=30,
                                      headers={"Authorization": f"Bearer {chave}"})
    except requests.RequestException as e:
        log.warning("não consegui enviar o alerta por e-mail (%s)", type(e).__name__)
        return False
    if r.status_code >= 300:
        log.warning("o Resend recusou o alerta por e-mail: HTTP %s %s", r.status_code, r.text[:200])
        return False
    return True
