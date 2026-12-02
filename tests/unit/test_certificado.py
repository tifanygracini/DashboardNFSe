"""Certificado A1 da Informe (Key Vault ou arquivo) e as respostas do ADN sem procuração.

Os certificados são gerados no próprio teste (autoassinados, no formato ICP-Brasil: CN "RAZAO:CNPJ" e
otherName 2.16.76.1.3.3 com o CNPJ).
"""
import base64
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
import requests

from nfse.clients.adn import AdnClient
from nfse.clients.adn.errors import AdnRequisicaoInvalida, AdnSemProcuracao
from nfse.config import certificado as cert
from nfse.config.secret import Segredo

INFORME = "11222333000181"


def gerar(cnpj=INFORME, dias=365, senha: str | None = None, no_cn=True, no_san=True, pem=False):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.serialization import pkcs12
    from cryptography.x509.oid import NameOID

    chave = ec.generate_private_key(ec.SECP256R1())
    nome = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,
                                         f"INFORME CONTABILIDADE LTDA:{cnpj}" if no_cn else "FULANO DE TAL")])
    fim = datetime.now(timezone.utc) + timedelta(days=dias)
    b = (x509.CertificateBuilder().subject_name(nome).issuer_name(nome).public_key(chave.public_key())
         .serial_number(x509.random_serial_number()).not_valid_before(fim - timedelta(days=abs(dias) + 365))
         .not_valid_after(fim))
    if no_san:
        valor = b"\x04\x0e" + cnpj.encode()
        b = b.add_extension(x509.SubjectAlternativeName([x509.OtherName(x509.ObjectIdentifier(cert.OID_CNPJ_ICP), valor)]),
                            critical=False)
    c = b.sign(chave, hashes.SHA256())
    if pem:
        return (chave.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                    serialization.NoEncryption()) + c.public_bytes(serialization.Encoding.PEM))
    cifra = serialization.BestAvailableEncryption(senha.encode()) if senha else serialization.NoEncryption()
    return pkcs12.serialize_key_and_certificates(b"informe", chave, c, None, cifra)


class CofreFalso:
    """Imita o SecretClient do azure-keyvault-secrets."""

    def __init__(self, segredos: dict[str, tuple[str, str | None]] | None = None, erro: Exception | None = None):
        self.segredos, self.erro, self.pedidos = segredos or {}, erro, []

    def get_secret(self, nome):
        self.pedidos.append(nome)
        if self.erro:
            raise self.erro
        valor, tipo = self.segredos[nome]
        return SimpleNamespace(value=valor, properties=SimpleNamespace(content_type=tipo))


URL = "https://kv-informe.vault.azure.net"


# ---------------------------------------------------------------- Key Vault
def test_key_vault_pfx_importado_como_certificado():
    cofre = CofreFalso({"certificado-informe": (base64.b64encode(gerar()).decode(), cert.TIPO_PFX)})
    c = cert.carregar(URL, "certificado-informe", None, None, cliente_key_vault=lambda url: cofre)
    assert c.titular == INFORME and c.nome == "INFORME CONTABILIDADE LTDA" and c.senha is None
    assert abs(c.dias_restantes - 365) <= 1 and not c.vencendo
    assert c.origem == "Key Vault kv-informe/certificado-informe" and cofre.pedidos == ["certificado-informe"]
    assert "MII" not in repr(c) and "pfx" not in repr(c)  # o conteúdo nunca aparece


def test_key_vault_em_pem():
    cofre = CofreFalso({"cert": (gerar(pem=True).decode(), cert.TIPO_PEM)})
    c = cert.do_key_vault(URL, "cert", cofre)
    assert c.titular == INFORME
    AdnClient("https://adn.nfse.gov.br", "11444777000161", certificado=c)  # o PFX convertido monta o mTLS


@pytest.mark.parametrize("pfx, mensagem", [
    (gerar(dias=-1), "venceu"),
    (gerar(no_cn=False, no_san=False), "e-CPF"),
    (gerar(senha="tem-senha"), "senha incorreta"),
])
def test_key_vault_recusa_certificado_que_nao_serve(pfx, mensagem):
    cofre = CofreFalso({"c": (base64.b64encode(pfx).decode(), cert.TIPO_PFX)})
    with pytest.raises(cert.CertificadoIndisponivel, match=mensagem):
        cert.do_key_vault(URL, "c", cofre)


def test_key_vault_segredo_que_nao_e_certificado():
    with pytest.raises(cert.CertificadoIndisponivel, match="az keyvault certificate import"):
        cert.do_key_vault(URL, "c", CofreFalso({"c": ("isto não é base64!", None)}))


@pytest.mark.parametrize("nome, status, mensagem", [
    ("ClientAuthenticationError", None, "az login"),
    ("ResourceNotFoundError", 404, "não encontrado"),
    ("HttpResponseError", 403, "Key Vault Secrets User"),
])
def test_erros_do_azure_viram_mensagens_claras(nome, status, mensagem):
    erro = type(nome, (Exception,), {"status_code": status})("detalhe interno")
    with pytest.raises(cert.CertificadoIndisponivel, match=mensagem) as e:
        cert.do_key_vault(URL, "c", CofreFalso(erro=erro))
    assert "detalhe interno" not in str(e.value)


# ---------------------------------------------------------------- arquivo (testes)
def test_arquivo_local(tmp_path):
    pfx = tmp_path / "informe.pfx"
    pfx.write_bytes(gerar(dias=10, senha="s3nha"))
    c = cert.carregar("", "", pfx, Segredo("s3nha"))
    assert c.titular == INFORME and c.vencendo and c.validade <= date.today() + timedelta(days=11)
    with pytest.raises(cert.CertificadoIndisponivel, match="senha incorreta"):
        cert.do_arquivo(pfx, Segredo("errada"))


def test_key_vault_tem_prioridade_sobre_o_arquivo(tmp_path):
    cofre = CofreFalso({"certificado-informe": (base64.b64encode(gerar()).decode(), cert.TIPO_PFX)})
    c = cert.carregar(URL, "", tmp_path / "nao-existe.pfx", None, cliente_key_vault=lambda url: cofre)
    assert c.origem.startswith("Key Vault")


# ---------------------------------------------------------------- ADN sem procuração
def _resposta(status, corpo):
    r = requests.Response()
    r.status_code = status
    r._content = corpo.encode()
    r.headers["Content-Type"] = "application/json"
    return r


class SessaoFalsa:
    def __init__(self, resposta):
        self.resposta = resposta

    def get(self, url, params=None, timeout=None):
        return self.resposta

    def mount(self, prefixo, adaptador):
        pass


@pytest.mark.parametrize("status, corpo", [
    (403, ""),
    (403, '{"Erros": [{"Codigo": "E2245", "Descricao": "Procurador sem procuração"}]}'),
    (400, '{"Erros": [{"Codigo": "E2245", "Descricao": "x"}]}'),
    (400, '{"Erros": [{"Codigo": "E9999", "Descricao": "Não existe procuração eletrônica"}]}'),
])
def test_adn_sem_procuracao(status, corpo):
    cliente = AdnClient("https://adn", "11444777000161", sessao=SessaoFalsa(_resposta(status, corpo)))
    with pytest.raises(AdnSemProcuracao, match="procuração eletrônica no e-CAC"):
        cliente.consultar(0)


def test_adn_outro_erro_400_nao_e_procuracao():
    cliente = AdnClient("https://adn", "11444777000161",
                        sessao=SessaoFalsa(_resposta(400, '{"Erros": [{"Codigo": "E0001", "Descricao": "NSU"}]}')))
    with pytest.raises(AdnRequisicaoInvalida):
        cliente.consultar(0)
