"""Acesso a documentos externos de um processo (fora do banco de dados).

O sistema legado SaidJur não armazena os arquivos digitalizados (PDFs,
imagens etc.) como BLOB no MySQL: as tabelas guardam apenas *caminhos*
(colunas como ``filepath``, ``path``, ``relativepath``) para arquivos que
vivem em um diretório externo, organizado em uma subpasta por processo
(nome da subpasta = número do processo no formato CNJ, ex:
``0000003-16.2025.5.07.0015``).

Este módulo resolve, de forma segura, o caminho desses arquivos a partir do
``diretorio_base`` configurado em ``config.yaml`` (seção ``documentos``),
sem nunca deixar o chamador escapar dessa pasta (proteção contra path
traversal).
"""

from __future__ import annotations

import os
import tempfile
import zipfile
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from src.config import CONFIG


class DocumentosDesabilitadosError(Exception):
    """Levantada quando a funcionalidade de documentos não está configurada."""


class NumeroProcessoInvalidoError(Exception):
    """Levantada quando o número de processo contém caracteres não permitidos."""


class NomeArquivoInvalidoError(Exception):
    """Levantada quando o nome de arquivo contém caracteres não permitidos."""


@dataclass
class ArquivoDocumento:
    """Metadados de um arquivo encontrado na pasta de um processo."""

    nome: str
    tamanho_bytes: int
    modificado_em: float
    extensao: str


def diretorio_base_configurado() -> Path | None:
    """Retorna o diretório base configurado, ou ``None`` se desabilitado."""
    cfg = CONFIG.get("documentos", {}) or {}
    if not cfg.get("habilitado"):
        return None
    caminho = cfg.get("diretorio_base") or ""
    if not caminho:
        return None
    return Path(caminho)


def diretorio_base_acessivel() -> bool:
    """Verifica se o diretório base configurado existe e é acessível pelo servidor.

    Útil para diagnosticar problemas de acesso remoto aos documentos: como a
    pasta é lida sempre pelo processo do servidor (nunca pelo computador do
    usuário que acessa via navegador), um caminho inacessível aqui — ex: uma
    unidade de rede mapeada que não está disponível na sessão em que o
    servidor roda — afeta igualmente todos os clientes, independente de qual
    computador local está sendo usado para acessar a aplicação.
    """
    base = diretorio_base_configurado()
    if base is None:
        return False
    try:
        return base.is_dir()
    except OSError:
        return False


# Caracteres aceitos em um número de processo (formato CNJ: dígitos, pontos
# e hífens, ex: "0000003-16.2025.5.07.0015") ou em nomes de pasta legados
# equivalentes. Qualquer outro caractere (incluindo barras e "..") é rejeitado.
_CARACTERES_PERMITIDOS_PROCESSO = set("0123456789.-")


def _validar_numero_processo(numero_processo: str) -> str:
    """Valida que ``numero_processo`` é seguro para uso como nome de pasta."""
    numero = (numero_processo or "").strip()
    if not numero or numero in {".", ".."}:
        raise NumeroProcessoInvalidoError("Número de processo vazio ou inválido.")
    if any(c not in _CARACTERES_PERMITIDOS_PROCESSO for c in numero):
        raise NumeroProcessoInvalidoError(
            f"Número de processo contém caracteres não permitidos: '{numero_processo}'"
        )
    return numero


def _validar_nome_arquivo(nome_arquivo: str) -> str:
    """Valida que ``nome_arquivo`` é seguro (sem separadores de caminho)."""
    nome = (nome_arquivo or "").strip()
    if not nome or nome in {".", ".."}:
        raise NomeArquivoInvalidoError("Nome de arquivo vazio ou inválido.")
    if "/" in nome or "\\" in nome:
        raise NomeArquivoInvalidoError(
            f"Nome de arquivo não pode conter separadores de caminho: '{nome_arquivo}'"
        )
    return nome


def _resolver_dentro_da_base(base: Path, *partes: str) -> Path:
    """Resolve ``base/partes`` garantindo que o resultado não escape de ``base``."""
    base_resolvida = base.resolve()
    alvo_resolvido = base_resolvida.joinpath(*partes).resolve()
    if alvo_resolvido != base_resolvida and base_resolvida not in alvo_resolvido.parents:
        raise NumeroProcessoInvalidoError("Caminho resolvido fica fora do diretório base permitido.")
    return alvo_resolvido


def pasta_do_processo(numero_processo: str) -> Path:
    """Retorna o caminho (validado) da pasta de um processo, sem verificar existência."""
    base = diretorio_base_configurado()
    if base is None:
        raise DocumentosDesabilitadosError("Acesso a documentos não está configurado/habilitado.")
    numero = _validar_numero_processo(numero_processo)
    return _resolver_dentro_da_base(base, numero)


# Cache do nomes das pastas (= números de processo) existentes no diretório
# base, para suportar "destacar o número do processo que tem documentos" nas
# listagens de busca sem precisar de uma chamada de API por linha. TTL curto
# porque o acervo é migrado aos poucos (novas pastas podem surgir a qualquer
# momento) mas listar o diretório a cada requisição seria caro conforme o
# acervo cresce.
_CACHE_NUMEROS_DISPONIVEIS: tuple[datetime, frozenset[str]] | None = None
_CACHE_NUMEROS_DISPONIVEIS_TTL = timedelta(seconds=60)


def listar_numeros_processo_disponiveis() -> frozenset[str]:
    """Lista os números de processo (nomes de subpasta) que têm documentos.

    Usado para destacar/linkar o número do processo nas listagens de busca
    (ex: colorir em azul o número do processo quando há correspondência real
    com uma pasta de documentos), sem precisar checar processo por processo.
    Retorna conjunto vazio se a funcionalidade estiver desabilitada.
    """
    global _CACHE_NUMEROS_DISPONIVEIS

    agora = datetime.now(UTC)
    if _CACHE_NUMEROS_DISPONIVEIS is not None:
        ts, valor = _CACHE_NUMEROS_DISPONIVEIS
        if agora - ts < _CACHE_NUMEROS_DISPONIVEIS_TTL:
            return valor

    base = diretorio_base_configurado()
    if base is None or not base.is_dir():
        resultado: frozenset[str] = frozenset()
    else:
        resultado = frozenset(item.name for item in base.iterdir() if item.is_dir())

    _CACHE_NUMEROS_DISPONIVEIS = (agora, resultado)
    return resultado


def listar_documentos_processo(numero_processo: str) -> list[ArquivoDocumento]:
    """Lista os arquivos disponíveis para um processo.

    Retorna lista vazia se o processo não tiver pasta de documentos
    (situação esperada para a maioria dos processos até que todo o acervo
    seja migrado para o diretório de documentos).
    """
    pasta = pasta_do_processo(numero_processo)
    if not pasta.is_dir():
        return []

    arquivos: list[ArquivoDocumento] = []
    for item in sorted(pasta.iterdir()):
        if not item.is_file():
            continue
        stat = item.stat()
        arquivos.append(
            ArquivoDocumento(
                nome=item.name,
                tamanho_bytes=stat.st_size,
                modificado_em=stat.st_mtime,
                extensao=item.suffix.lower().lstrip("."),
            )
        )
    return arquivos


def resolver_caminho_arquivo(numero_processo: str, nome_arquivo: str) -> Path:
    """Resolve o caminho de um arquivo específico de um processo, com validação completa.

    Levanta ``FileNotFoundError`` se o arquivo não existir.
    """
    base = diretorio_base_configurado()
    if base is None:
        raise DocumentosDesabilitadosError("Acesso a documentos não está configurado/habilitado.")

    numero = _validar_numero_processo(numero_processo)
    nome = _validar_nome_arquivo(nome_arquivo)
    caminho = _resolver_dentro_da_base(base, numero, nome)

    if not caminho.is_file():
        raise FileNotFoundError(f"Arquivo não encontrado: {numero_processo}/{nome_arquivo}")

    return caminho


def gerar_zip_processo(numero_processo: str) -> Path:
    """Gera um arquivo .zip temporário com todos os documentos de um processo.

    Usado pelo botão "Baixar tudo" — zipa todos os arquivos da pasta do
    processo de uma vez, em vez de o usuário precisar baixar um por um.
    Levanta ``FileNotFoundError`` se o processo não tiver pasta ou não tiver
    nenhum arquivo. O chamador é responsável por remover o arquivo temporário
    retornado após enviá-lo (ver rota, que usa ``BackgroundTask``).
    """
    pasta = pasta_do_processo(numero_processo)
    if not pasta.is_dir():
        raise FileNotFoundError(f"Nenhum documento encontrado para o processo: {numero_processo}")

    arquivos = [item for item in sorted(pasta.iterdir()) if item.is_file()]
    if not arquivos:
        raise FileNotFoundError(f"Nenhum documento encontrado para o processo: {numero_processo}")

    descritor, caminho_zip_str = tempfile.mkstemp(suffix=".zip")
    os.close(descritor)
    caminho_zip = Path(caminho_zip_str)
    with zipfile.ZipFile(caminho_zip, "w", zipfile.ZIP_DEFLATED) as zf:
        for arquivo in arquivos:
            zf.write(arquivo, arcname=arquivo.name)
    return caminho_zip
