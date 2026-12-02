"""Robô na nuvem: XMLs no Blob Storage, comando do job (nfse-robo) e alerta por e-mail."""
from pathlib import PurePosixPath
from types import SimpleNamespace

import pytest

from conftest import CNPJ_EXEMPLO, PASTA_XML, cadastrar
from nfse.cli import robo as cli_robo
from nfse.config.settings import Settings, carregar
from nfse.data import BlobXmlStorage, DestinoBanco, fabrica_armazem
from nfse.services import alerta
from nfse.services.import_service import ImportService
from nfse.services.robo_service import ERRO, OK, SEM_PROCURACAO, ResultadoEmpresa


class ConteinerFalso:
    """Imita o ContainerClient do azure-storage-blob."""

    def __init__(self):
        self.blobs: dict[str, bytes] = {}

    def upload_blob(self, nome, dados, overwrite=False, content_settings=None):
        from azure.core.exceptions import ResourceExistsError
        if nome in self.blobs and not overwrite:
            raise ResourceExistsError("existe")
        self.blobs[nome] = dados

    def list_blobs(self, name_starts_with=""):
        return [SimpleNamespace(name=n) for n in self.blobs if n.startswith(name_starts_with)]

    def download_blob(self, nome):
        return SimpleNamespace(readall=lambda: self.blobs[nome])


def test_blob_grava_sem_sobrescrever_e_lista_por_empresa():
    c = ConteinerFalso()
    a, b = BlobXmlStorage(c, CNPJ_EXEMPLO), BlobXmlStorage(c, "11222333000181")
    assert a.gravar("2026-07", "x-nfse.xml", b"<a/>") is True
    assert a.gravar("2026-07", "x-nfse.xml", b"<b/>") is False
    b.gravar("2026-08", "y-nfse.xml", b"<y/>")
    assert c.blobs[f"{CNPJ_EXEMPLO}/2026-07/x-nfse.xml"] == b"<a/>"
    assert a.listar() == [PurePosixPath(f"{CNPJ_EXEMPLO}/2026-07/x-nfse.xml")] and a.novos == a.listar()
    assert a.ler(a.listar()[0]) == b"<a/>"
    with pytest.raises(ValueError):
        a.gravar("..", "x.xml", b"")
    with pytest.raises(ValueError):
        BlobXmlStorage(c, "../outra")


def test_importa_do_blob_so_os_novos(tmp_path):
    destino = DestinoBanco(tmp_path / "notas.db")
    armazem = fabrica_armazem(tmp_path, "https://conta.blob.core.windows.net", "nfse-xml", conteiner=ConteinerFalso())
    st = armazem(CNPJ_EXEMPLO)
    xmls = sorted(PASTA_XML.rglob("*-nfse.xml"))
    for arq in xmls[:3]:
        st.gravar("2026-07", arq.name, arq.read_bytes())
    assert ImportService(st, destino, CNPJ_EXEMPLO).importar(list(st.novos)).novas == 3
    st2 = armazem(CNPJ_EXEMPLO)  # execução seguinte: um XML novo
    for arq in xmls[:4]:
        st2.gravar("2026-07", arq.name, arq.read_bytes())
    r = ImportService(st2, destino, CNPJ_EXEMPLO).importar(list(st2.novos))
    assert (r.novas, r.existentes) == (1, 0)
    assert ImportService(st2, destino, CNPJ_EXEMPLO).importar().existentes == 4  # todos (--forcar)


def test_settings_do_blob(tmp_path):
    env = tmp_path / ".env"
    env.write_text("NFSE_BLOB_URL=https://stinformearquivos.blob.core.windows.net/\n", encoding="utf-8")
    s = carregar(env)
    assert s.blob_url == "https://stinformearquivos.blob.core.windows.net" and s.blob_conteiner == "nfse-xml"


# ---------------------------------------------------------------- alerta
class Resposta:
    def __init__(self, status=200):
        self.status_code, self.text = status, ""


class SessaoFalsa:
    def __init__(self, status=200):
        self.status, self.enviados = status, []

    def post(self, url, json=None, timeout=None, headers=None):
        self.enviados.append((url, json, headers))
        return Resposta(self.status)


def test_alerta_envia_pelo_resend(monkeypatch):
    monkeypatch.setenv("NFSE_ALERTA_EMAIL", "dev@exemplo.com, outro@exemplo.com")
    monkeypatch.setenv("RESEND_API_KEY", "re_teste")
    s = SessaoFalsa()
    assert alerta.enviar("Robô falhou", "detalhes", sessao=s) is True
    url, dados, cab = s.enviados[0]
    assert url == alerta.URL_RESEND and dados["to"] == ["dev@exemplo.com", "outro@exemplo.com"]
    assert cab["Authorization"] == "Bearer re_teste" and dados["subject"] == "Robô falhou"
    assert alerta.enviar("x", "y", sessao=SessaoFalsa(422)) is False  # recusado: não levanta exceção


def test_alerta_sem_configuracao_nao_quebra(monkeypatch):
    monkeypatch.delenv("NFSE_ALERTA_EMAIL", raising=False)
    s = SessaoFalsa()
    assert alerta.enviar("x", "y", sessao=s) is False and not s.enviados


# ---------------------------------------------------------------- nfse-robo
@pytest.fixture
def ambiente(tmp_path, monkeypatch):
    destino = DestinoBanco(tmp_path / "notas.db")
    cadastrar(destino, CNPJ_EXEMPLO, "EXEMPLO LTDA")
    env = tmp_path / ".env"
    env.write_text(f"NFSE_BANCO={tmp_path / 'notas.db'}\nPASTA_NOTAS={tmp_path / 'notas'}\n", encoding="utf-8")
    for k in ("NFSE_DATABASE_URL", "NFSE_KEYVAULT_URL", "CERT_PFX", "NFSE_BLOB_URL"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(cli_robo, "get_settings", lambda: carregar(env))
    alertas = []
    monkeypatch.setattr(alerta, "enviar", lambda assunto, corpo: alertas.append((assunto, corpo)) or True)
    return alertas


def _robo_falso(monkeypatch, situacoes):
    monkeypatch.setattr(Settings, "certificado", lambda self: SimpleNamespace(
        nome="INFORME", titular="11222333000181", validade=__import__("datetime").date(2027, 1, 1),
        origem="teste", vencendo=False, dias_restantes=400))

    class RoboFalso:
        def __init__(self, *a, **k):
            pass

        def executar(self, cnpjs, forcar=False, ao_concluir=None):
            res = [ResultadoEmpresa(f"{i:014d}", f"EMPRESA {i}", s, "msg") for i, s in enumerate(situacoes)]
            for r in res:
                ao_concluir(r)
            return res
    monkeypatch.setattr(cli_robo, "RoboService", RoboFalso)


def test_robo_sem_certificado_falha_e_avisa(ambiente, capsys):
    assert cli_robo.main(["--sem-sincronizar"]) == 1
    assert "NFSE_ROBO_FALHA" in capsys.readouterr().out
    [(assunto, corpo)] = ambiente
    assert "Robô falhou" in assunto and "NFSE_KEYVAULT_URL" in corpo


def test_robo_ok_com_empresa_sem_procuracao(ambiente, monkeypatch, capsys):
    _robo_falso(monkeypatch, [OK, SEM_PROCURACAO, ERRO])
    assert cli_robo.main(["--empresa", CNPJ_EXEMPLO]) == 0
    assert "NFSE_ROBO_OK" in capsys.readouterr().out and not ambiente


def test_robo_todas_com_erro_e_falha(ambiente, monkeypatch):
    _robo_falso(monkeypatch, [ERRO, ERRO])
    assert cli_robo.main(["--sem-sincronizar"]) == 1
    assert "todas as 2 empresas" in ambiente[0][0]
