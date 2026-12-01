"""Testes para src/documentos.py (acesso a documentos externos de um processo)."""

from __future__ import annotations

import pytest

from src import documentos as docmod
from src.documentos import (
    DocumentosDesabilitadosError,
    NomeArquivoInvalidoError,
    NumeroProcessoInvalidoError,
    diretorio_base_acessivel,
    diretorio_base_configurado,
    gerar_zip_processo,
    listar_documentos_processo,
    listar_numeros_processo_disponiveis,
    resolver_caminho_arquivo,
)


@pytest.fixture
def pasta_base(tmp_path, monkeypatch):
    """Configura um diretório base de documentos com um processo de exemplo."""
    base = tmp_path / "documentos"
    base.mkdir()
    processo = base / "0000003-16.2025.5.07.0015"
    processo.mkdir()
    (processo / "Processo_0000003_202601011200.pdf").write_bytes(b"conteudo-pdf")
    (processo / "imagem_1202601011200.png").write_bytes(b"conteudo-png")

    monkeypatch.setitem(docmod.CONFIG, "documentos", {
        "diretorio_base": str(base),
        "habilitado": True,
    })
    return base


def test_diretorio_base_configurado_retorna_none_quando_desabilitado(monkeypatch):
    monkeypatch.setitem(docmod.CONFIG, "documentos", {"diretorio_base": "", "habilitado": False})
    assert diretorio_base_configurado() is None


def test_diretorio_base_configurado_retorna_path_quando_habilitado(pasta_base):
    assert diretorio_base_configurado() == pasta_base


def test_diretorio_base_acessivel_retorna_false_quando_desabilitado(monkeypatch):
    monkeypatch.setitem(docmod.CONFIG, "documentos", {"diretorio_base": "", "habilitado": False})
    assert diretorio_base_acessivel() is False


def test_diretorio_base_acessivel_retorna_true_quando_existe(pasta_base):
    assert diretorio_base_acessivel() is True


def test_diretorio_base_acessivel_retorna_false_quando_caminho_nao_existe(tmp_path, monkeypatch):
    caminho_inexistente = tmp_path / "pasta-que-nao-existe"
    monkeypatch.setitem(docmod.CONFIG, "documentos", {
        "diretorio_base": str(caminho_inexistente),
        "habilitado": True,
    })
    assert diretorio_base_acessivel() is False


def test_listar_documentos_processo_existente(pasta_base):
    arquivos = listar_documentos_processo("0000003-16.2025.5.07.0015")
    nomes = sorted(a.nome for a in arquivos)
    assert nomes == ["Processo_0000003_202601011200.pdf", "imagem_1202601011200.png"]
    assert all(a.tamanho_bytes > 0 for a in arquivos)


def test_listar_documentos_processo_sem_pasta_retorna_vazio(pasta_base):
    """Processo sem pasta local não é erro — apenas não tem documentos ainda."""
    assert listar_documentos_processo("9999999-99.2025.5.07.0015") == []


def test_listar_documentos_desabilitado_levanta_erro(monkeypatch):
    monkeypatch.setitem(docmod.CONFIG, "documentos", {"diretorio_base": "", "habilitado": False})
    with pytest.raises(DocumentosDesabilitadosError):
        listar_documentos_processo("0000003-16.2025.5.07.0015")


@pytest.mark.parametrize("numero_malicioso", [
    "../etc",
    "..",
    "..\\windows",
    "a/b",
    "a\\b",
    "",
    "   ",
])
def test_listar_documentos_numero_processo_invalido(pasta_base, numero_malicioso):
    with pytest.raises(NumeroProcessoInvalidoError):
        listar_documentos_processo(numero_malicioso)


def test_resolver_caminho_arquivo_existente(pasta_base):
    caminho = resolver_caminho_arquivo(
        "0000003-16.2025.5.07.0015", "Processo_0000003_202601011200.pdf"
    )
    assert caminho.is_file()
    assert caminho.read_bytes() == b"conteudo-pdf"


def test_resolver_caminho_arquivo_inexistente_levanta_file_not_found(pasta_base):
    with pytest.raises(FileNotFoundError):
        resolver_caminho_arquivo("0000003-16.2025.5.07.0015", "nao_existe.pdf")


@pytest.mark.parametrize("nome_malicioso", ["../config.yaml", "a/b.pdf", "a\\b.pdf", "", ".."])
def test_resolver_caminho_arquivo_nome_invalido(pasta_base, nome_malicioso):
    with pytest.raises(NomeArquivoInvalidoError):
        resolver_caminho_arquivo("0000003-16.2025.5.07.0015", nome_malicioso)


def test_resolver_caminho_arquivo_nao_escapa_diretorio_base(pasta_base, tmp_path):
    """Mesmo um número de processo validado não pode resultar em escape da base."""
    # Cria um arquivo secreto fora da base para garantir que não é acessível.
    segredo = tmp_path / "segredo.txt"
    segredo.write_text("nao deveria ser acessivel")

    with pytest.raises((NumeroProcessoInvalidoError, FileNotFoundError)):
        resolver_caminho_arquivo("..", "segredo.txt")


@pytest.fixture(autouse=True)
def _reset_cache_numeros_disponiveis():
    """Evita que o cache (TTL) do módulo vaze entre testes."""
    docmod._CACHE_NUMEROS_DISPONIVEIS = None
    yield
    docmod._CACHE_NUMEROS_DISPONIVEIS = None


def test_listar_numeros_processo_disponiveis_desabilitado_retorna_vazio(monkeypatch):
    monkeypatch.setitem(docmod.CONFIG, "documentos", {"diretorio_base": "", "habilitado": False})
    assert listar_numeros_processo_disponiveis() == frozenset()


def test_listar_numeros_processo_disponiveis_lista_apenas_subpastas(pasta_base):
    # Arquivo solto na base (não é subpasta) não deve aparecer na listagem.
    (pasta_base / "nao_e_processo.txt").write_bytes(b"x")
    outro_processo = pasta_base / "0000099-00.2025.5.07.0015"
    outro_processo.mkdir()

    resultado = listar_numeros_processo_disponiveis()

    assert resultado == frozenset({"0000003-16.2025.5.07.0015", "0000099-00.2025.5.07.0015"})


def test_listar_numeros_processo_disponiveis_usa_cache(pasta_base):
    primeira = listar_numeros_processo_disponiveis()
    # Cria uma nova pasta depois da primeira chamada: dentro do TTL, o
    # resultado em cache (sem a nova pasta) deve continuar sendo retornado.
    (pasta_base / "0000100-00.2025.5.07.0015").mkdir()

    segunda = listar_numeros_processo_disponiveis()

    assert segunda == primeira


def test_listar_numeros_processo_disponiveis_base_inexistente_retorna_vazio(pasta_base, monkeypatch):
    monkeypatch.setitem(docmod.CONFIG, "documentos", {
        "diretorio_base": str(pasta_base / "nao-existe"),
        "habilitado": True,
    })
    assert listar_numeros_processo_disponiveis() == frozenset()


class TestGerarZipProcesso:
    def test_gera_zip_com_todos_os_arquivos(self, pasta_base):
        import zipfile

        caminho_zip = gerar_zip_processo("0000003-16.2025.5.07.0015")
        try:
            assert caminho_zip.is_file()
            with zipfile.ZipFile(caminho_zip) as zf:
                nomes = sorted(zf.namelist())
                assert nomes == ["Processo_0000003_202601011200.pdf", "imagem_1202601011200.png"]
                assert zf.read("Processo_0000003_202601011200.pdf") == b"conteudo-pdf"
        finally:
            caminho_zip.unlink(missing_ok=True)

    def test_processo_sem_pasta_levanta_file_not_found(self, pasta_base):
        with pytest.raises(FileNotFoundError):
            gerar_zip_processo("9999999-99.2025.5.07.0015")

    def test_processo_com_pasta_vazia_levanta_file_not_found(self, pasta_base):
        (pasta_base / "0000050-00.2025.5.07.0015").mkdir()
        with pytest.raises(FileNotFoundError):
            gerar_zip_processo("0000050-00.2025.5.07.0015")

    def test_desabilitado_levanta_erro(self, monkeypatch):
        monkeypatch.setitem(docmod.CONFIG, "documentos", {"diretorio_base": "", "habilitado": False})
        with pytest.raises(DocumentosDesabilitadosError):
            gerar_zip_processo("0000003-16.2025.5.07.0015")

    def test_numero_processo_invalido_levanta_erro(self, pasta_base):
        with pytest.raises(NumeroProcessoInvalidoError):
            gerar_zip_processo("../etc")
