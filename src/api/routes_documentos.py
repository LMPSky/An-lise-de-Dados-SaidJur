"""Rotas para acesso a documentos externos de um processo (fora do banco)."""

from __future__ import annotations

import logging
from dataclasses import asdict

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool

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

router = APIRouter(tags=["Documentos"])
logger = logging.getLogger("saidjur.documentos")


@router.get(
    "/documentos/status",
    summary="Verifica se a funcionalidade de documentos externos está habilitada",
)
async def get_status_documentos() -> dict:
    """Retorna se o acesso a documentos externos está habilitado nesta instância.

    ``diretorio_acessivel`` indica se o diretório base configurado existe e é
    legível pelo processo do servidor neste momento — útil para diagnosticar
    problemas de acesso (ex: unidade de rede mapeada indisponível na sessão
    em que o servidor roda), já que essa checagem é sempre feita no servidor
    e reflete o mesmo resultado para qualquer computador que acesse a
    aplicação pela rede local.
    """
    habilitado = diretorio_base_configurado() is not None
    return {
        "habilitado": habilitado,
        "diretorio_acessivel": await run_in_threadpool(diretorio_base_acessivel) if habilitado else False,
    }


@router.get(
    "/documentos",
    summary="Lista os números de processo que têm pasta de documentos externos",
)
async def get_numeros_processo_com_documentos() -> dict:
    """Retorna todos os números de processo com pasta de documentos disponível.

    Usado pelo frontend para destacar/linkar em azul o número do processo nas
    listagens de busca quando há correspondência real com uma pasta — evita
    uma chamada de API por linha da listagem (a checagem é feita uma única
    vez contra este conjunto).
    """
    numeros = await run_in_threadpool(listar_numeros_processo_disponiveis)
    return {"numeros_processo": sorted(numeros)}


@router.get(
    "/documentos/{numero_processo}",
    summary="Lista os documentos disponíveis para um número de processo",
)
async def get_documentos_processo(numero_processo: str) -> dict:
    """Lista metadados dos arquivos de um processo (nome, tamanho, tipo, data).

    Retorna lista vazia (não erro) quando o processo não tem pasta de
    documentos — situação esperada enquanto o acervo completo não estiver
    disponível.
    """
    try:
        arquivos = await run_in_threadpool(listar_documentos_processo, numero_processo)
    except DocumentosDesabilitadosError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except NumeroProcessoInvalidoError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Falha ao listar documentos do processo '%s'", numero_processo)
        raise HTTPException(status_code=500, detail=f"Falha ao listar documentos: {exc}") from exc

    return {"numero_processo": numero_processo, "arquivos": [asdict(a) for a in arquivos]}


@router.get(
    "/documentos/{numero_processo}/arquivo/{nome_arquivo}",
    summary="Baixa/visualiza um documento específico de um processo",
)
async def get_arquivo_documento(numero_processo: str, nome_arquivo: str) -> FileResponse:
    """Serve um arquivo específico da pasta de documentos de um processo."""
    try:
        caminho = await run_in_threadpool(resolver_caminho_arquivo, numero_processo, nome_arquivo)
    except DocumentosDesabilitadosError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (NumeroProcessoInvalidoError, NomeArquivoInvalidoError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception(
            "Falha ao servir arquivo '%s' do processo '%s'", nome_arquivo, numero_processo
        )
        raise HTTPException(status_code=500, detail=f"Falha ao abrir arquivo: {exc}") from exc

    return FileResponse(str(caminho), filename=caminho.name)


@router.get(
    "/documentos/{numero_processo}/zip",
    summary="Baixa todos os documentos de um processo em um único arquivo .zip",
)
async def get_zip_documentos_processo(numero_processo: str) -> FileResponse:
    """Gera e serve um .zip com todos os arquivos da pasta de um processo."""
    try:
        caminho_zip = await run_in_threadpool(gerar_zip_processo, numero_processo)
    except DocumentosDesabilitadosError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except NumeroProcessoInvalidoError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Falha ao gerar zip de documentos do processo '%s'", numero_processo)
        raise HTTPException(status_code=500, detail=f"Falha ao gerar zip: {exc}") from exc

    return FileResponse(
        str(caminho_zip),
        filename=f"{numero_processo}.zip",
        media_type="application/zip",
        background=BackgroundTask(lambda: caminho_zip.unlink(missing_ok=True)),
    )
