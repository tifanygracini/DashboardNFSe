"""Certificado A1 do escritório (e-CNPJ da Informe): um só para consultar o ADN de todas as empresas.

Cada empresa cliente dá à Informe uma procuração eletrônica no e-CAC. Com ela, o robô consulta o ADN
com o certificado da Informe e o parâmetro cnpjConsulta de cada cliente; não é mais preciso guardar nem
varrer os certificados dos clientes.

De onde vem o certificado (o primeiro configurado vale):
  1. Azure Key Vault (produção): NFSE_KEYVAULT_URL + NFSE_CERT_KEYVAULT (nome do certificado no cofre).
     O certificado é importado no cofre como "certificado" (az keyvault certificate import); o Key Vault
     guarda a chave privada num segredo de mesmo nome, em PFX sem senha (ou PEM), que é o que se lê aqui.
     Autenticação pelo DefaultAzureCredential: identidade gerenciada no Azure, variáveis AZURE_CLIENT_ID /
     AZURE_TENANT_ID / AZURE_CLIENT_SECRET (aplicativo registrado) ou o "az login" do computador.
  2. Arquivo local (testes): CERT_PFX + CERT_SENHA.

O conteúdo do certificado fica só na memória do processo do robô: não vai para disco, banco nem log.
"""
from __future__ import annotations

import base64
import binascii
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Callable

from nfse.domain.documentos import cnpj_valido

from .secret import Segredo

NOME_PADRAO_KEYVAULT = "certificado-informe"
DIAS_ALERTA = 30
OID_CNPJ_ICP = "2.16.76.1.3.3"  # ICP-Brasil: CNPJ da pessoa jurídica titular (SAN otherName)
TIPO_PFX = "application/x-pkcs12"
TIPO_PEM = "application/x-pem-file"


class CertificadoIndisponivel(Exception):
    """Certificado do escritório ausente, ilegível, vencido ou sem acesso ao Key Vault. Sem segredos na mensagem."""


@dataclass(frozen=True)
class CertificadoA1:
    pfx: bytes = field(repr=False)
    senha: Segredo | None = field(repr=False)
    titular: str          # CNPJ do certificado (a Informe)
    nome: str             # razão social, do CN do certificado
    validade: date
    origem: str           # para mensagens: "Key Vault ..." ou "arquivo ..."
    expira: datetime | None = None  # instante exato do vencimento (UTC); `validade` é só a data

    @property
    def vencido(self) -> bool:
        if self.expira is not None:  # compara em UTC: perto da meia-noite a data local e a UTC divergem
            return self.expira <= datetime.now(timezone.utc)
        return self.validade < date.today()

    @property
    def dias_restantes(self) -> int:
        return (self.validade - date.today()).days

    @property
    def vencendo(self) -> bool:
        return not self.vencido and self.dias_restantes <= DIAS_ALERTA


# ---------------------------------------------------------------- leitura do PFX
def cnpj_do_certificado(cert) -> str:
    from cryptography import x509
    from cryptography.x509.oid import NameOID
    try:
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        for outro in san.get_values_for_type(x509.OtherName):
            if outro.type_id.dotted_string == OID_CNPJ_ICP:
                cnpj = re.search(rb"\d{14}", outro.value)
                if cnpj and cnpj_valido(cnpj.group().decode()):
                    return cnpj.group().decode()
    except x509.ExtensionNotFound:
        pass
    for attr in cert.subject.get_attributes_for_oid(NameOID.COMMON_NAME):  # "RAZAO SOCIAL:12345678000190"
        m = re.search(r"(\d{14})\s*$", str(attr.value))
        if m and cnpj_valido(m.group(1)):
            return m.group(1)
    return ""


def abrir(pfx: bytes, senha: Segredo | None, origem: str) -> CertificadoA1:
    """Abre o PFX e confere: tem chave privada, é e-CNPJ (não e-CPF) e não está vencido."""
    from cryptography.hazmat.primitives.serialization import pkcs12
    from cryptography.x509.oid import NameOID
    try:
        chave, cert, _ = pkcs12.load_key_and_certificates(pfx, senha.revelar().encode() if senha else None)
    except ValueError:
        raise CertificadoIndisponivel(f"Não consegui abrir o certificado ({origem}): senha incorreta ou arquivo "
                                      "inválido.") from None
    if cert is None or chave is None:
        raise CertificadoIndisponivel(f"O certificado ({origem}) não traz a chave privada. Exporte o .pfx com a "
                                      "chave privada (certificado A1) e importe de novo.")
    titular = cnpj_do_certificado(cert)
    if not titular:
        raise CertificadoIndisponivel(f"O certificado ({origem}) não tem CNPJ: o robô precisa do e-CNPJ da Informe "
                                      "(e-CPF não serve).")
    cns = cert.subject.get_attributes_for_oid(NameOID.COMMON_NAME)
    nome = str(cns[0].value).split(":")[0] if cns else ""
    expira = getattr(cert, "not_valid_after_utc", None) or cert.not_valid_after.replace(tzinfo=timezone.utc)
    venc = expira.date()
    info = CertificadoA1(pfx, senha, titular, nome, venc, origem, expira)
    if info.vencido:
        raise CertificadoIndisponivel(f"O certificado da Informe ({origem}) venceu em {venc:%d/%m/%Y}. Importe o "
                                      "novo no Key Vault (veja docs/procuracao.md).")
    return info


def _pem_para_pfx(pem: bytes) -> bytes:
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.serialization import pkcs12
    chave = serialization.load_pem_private_key(pem, password=None)
    certs = x509.load_pem_x509_certificates(pem)
    # o certificado do titular é o que corresponde à chave; os outros são a cadeia
    publica = chave.public_key().public_bytes(serialization.Encoding.DER,
                                              serialization.PublicFormat.SubjectPublicKeyInfo)
    titular = next((c for c in certs if c.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo) == publica), certs[0])
    cadeia = [c for c in certs if c is not titular] or None
    return pkcs12.serialize_key_and_certificates(b"informe", chave, titular, cadeia,
                                                 serialization.NoEncryption())


# ---------------------------------------------------------------- origens
def do_arquivo(pfx: Path, senha: Segredo | None) -> CertificadoA1:
    if pfx.suffix.lower() not in (".pfx", ".p12"):
        raise CertificadoIndisponivel("CERT_PFX deve apontar para um arquivo .pfx ou .p12.")
    try:
        dados = pfx.read_bytes()
    except OSError as e:
        raise CertificadoIndisponivel(f"Não consegui ler o certificado {pfx} ({e.strerror or type(e).__name__}).") from None
    return abrir(dados, senha, f"arquivo {pfx.name}")


def do_key_vault(url: str, nome: str, cliente: object | None = None) -> CertificadoA1:
    """Lê o segredo de mesmo nome do certificado (PFX em base64 ou PEM) no Key Vault."""
    origem = f"Key Vault {_nome_cofre(url)}/{nome}"
    if cliente is None:
        cliente = _cliente_key_vault(url)
    try:
        segredo = cliente.get_secret(nome)
    except Exception as e:  # azure.core.exceptions.*: sem a dependência obrigatória aqui
        raise CertificadoIndisponivel(_erro_azure(e, origem)) from None
    valor = segredo.value or ""
    tipo = (getattr(segredo.properties, "content_type", None) or "").lower()
    if tipo == TIPO_PEM or valor.lstrip().startswith("-----BEGIN"):
        try:
            dados = _pem_para_pfx(valor.encode())
        except (ValueError, IndexError):
            raise CertificadoIndisponivel(f"O conteúdo PEM em {origem} não tem chave privada e certificado.") from None
    else:
        try:
            dados = base64.b64decode(valor, validate=True)
        except (binascii.Error, ValueError):
            raise CertificadoIndisponivel(f"{origem} não contém um certificado. Importe o .pfx com "
                                          "'az keyvault certificate import' (veja docs/procuracao.md).") from None
    return abrir(dados, None, origem)


def _nome_cofre(url: str) -> str:
    m = re.match(r"https://([^.]+)\.", url)
    return m.group(1) if m else url


def _cliente_key_vault(url: str):
    try:
        from azure.identity import DefaultAzureCredential
        from azure.keyvault.secrets import SecretClient
    except ImportError:
        raise CertificadoIndisponivel('Faltam as bibliotecas do Azure. Rode: pip install -e ".[azure]"') from None
    return SecretClient(vault_url=url, credential=DefaultAzureCredential())


def _erro_azure(e: Exception, origem: str) -> str:
    nome = type(e).__name__
    status = getattr(e, "status_code", None)
    if nome == "ClientAuthenticationError" or nome == "CredentialUnavailableError":
        return (f"Não consegui me autenticar no Azure para ler {origem}. No Azure, confira a identidade gerenciada; "
                "no computador do escritório, rode 'az login' ou configure AZURE_CLIENT_ID, AZURE_TENANT_ID e "
                "AZURE_CLIENT_SECRET.")
    if nome == "ResourceNotFoundError" or status == 404:
        return f"Certificado não encontrado: {origem}. Confira NFSE_CERT_KEYVAULT e se ele foi importado no cofre."
    if status == 403:
        return (f"Sem permissão para ler {origem}. A identidade do robô precisa do papel 'Key Vault Secrets User' "
                "no cofre.")
    if nome in ("ServiceRequestError", "ConnectionError"):
        return f"Não consegui conectar ao Key Vault ({origem}). Confira a internet e NFSE_KEYVAULT_URL."
    return f"Erro ao ler {origem} ({nome})."


def carregar(keyvault_url: str, keyvault_nome: str, cert_pfx: Path | None, cert_senha: Segredo | None,
             cliente_key_vault: Callable[[str], object] | None = None) -> CertificadoA1:
    """Certificado do escritório pela configuração: Key Vault, senão arquivo local."""
    if keyvault_url:
        cliente = cliente_key_vault(keyvault_url) if cliente_key_vault else None
        return do_key_vault(keyvault_url, keyvault_nome or NOME_PADRAO_KEYVAULT, cliente)
    if cert_pfx:
        return do_arquivo(cert_pfx, cert_senha)
    raise CertificadoIndisponivel("Certificado da Informe não configurado: preencha NFSE_KEYVAULT_URL (Azure Key "
                                  "Vault) ou, para testes, CERT_PFX e CERT_SENHA.")
