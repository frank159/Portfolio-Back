from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, Response, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import text
from sqlalchemy.engine import Connection

from ..auditoria import registrar
from ..db import get_conn
from ..files import caminho_absoluto, registrar_arquivos, remover, salvar_varios
from ..permissoes import exigir_acesso_lead, exigir_uma_das, exigir_permissao
from ..security import Sessao
from ..utils import todas, uma

router = APIRouter(tags=["Arquivos"])


def _lead(conn: Connection, lead_id: int, sessao: Sessao):
    lead = uma(conn.execute(text("SELECT id, responsavel_id FROM leads WHERE id = :i"), {"i": lead_id}))
    if not lead: raise HTTPException(404, "Lead não encontrado.")
    exigir_acesso_lead(sessao, lead["responsavel_id"])
    return lead


@router.get("/leads/{lead_id}/arquivos", summary="Listar arquivos do lead")
def listar(lead_id: int, sessao: Sessao = Depends(exigir_uma_das("files:read_all", "files:read_assigned")),
           conn: Connection = Depends(get_conn)):
    _lead(conn, lead_id, sessao)
    return todas(conn.execute(text("SELECT id, nome_original, extensao, mime_type, tamanho_bytes, enviado_em FROM arquivos WHERE lead_id = :i ORDER BY id"), {"i": lead_id}))


@router.post("/leads/{lead_id}/arquivos", status_code=201, summary="Anexar arquivos ao lead")
def anexar(lead_id: int, arquivos: list[UploadFile] = File(...),
           sessao: Sessao = Depends(exigir_uma_das("files:upload_all", "files:upload_assigned")),
           conn: Connection = Depends(get_conn)):
    _lead(conn, lead_id, sessao)
    existentes = conn.execute(text("SELECT COUNT(*) FROM arquivos WHERE lead_id = :i"), {"i": lead_id}).scalar_one()
    salvos = salvar_varios(arquivos, ja_existentes=existentes)
    try:
        registrar_arquivos(conn, lead_id, salvos)
    except BaseException:
        remover([a["caminho"] for a in salvos]); raise
    registrar(conn, sessao, acao="anexar_arquivos", entidade="lead", entidade_id=lead_id,
              depois={"quantidade": len(salvos), "arquivos": [{"nome": a.get("nome_original"), "tamanho": a.get("tamanho_bytes")} for a in salvos]})
    return {"anexados": len(salvos)}


@router.get("/arquivos/{arquivo_id}/download", summary="Baixar arquivo")
def baixar(arquivo_id: int, sessao: Sessao = Depends(exigir_uma_das("files:read_all", "files:read_assigned")),
           conn: Connection = Depends(get_conn)):
    a = uma(conn.execute(text("SELECT id, lead_id, caminho, nome_original, mime_type FROM arquivos WHERE id = :i"), {"i": arquivo_id}))
    if not a: raise HTTPException(404, "Arquivo não encontrado.")
    _lead(conn, a["lead_id"], sessao)
    caminho = caminho_absoluto(a["caminho"])
    if not caminho.is_file(): raise HTTPException(410, "O arquivo não existe mais no armazenamento.")
    return FileResponse(caminho, filename=a["nome_original"], media_type=a["mime_type"] or "application/octet-stream")


@router.delete("/arquivos/{arquivo_id}", status_code=204, summary="Excluir arquivo")
def excluir(arquivo_id: int, tarefas: BackgroundTasks,
            sessao: Sessao = Depends(exigir_permissao("files:delete_all")), conn: Connection = Depends(get_conn)):
    a = uma(conn.execute(text("SELECT id, lead_id, caminho, nome_original, tamanho_bytes FROM arquivos WHERE id = :i"), {"i": arquivo_id}))
    if not a: raise HTTPException(404, "Arquivo não encontrado.")
    registrar(conn, sessao, acao="excluir_arquivo", entidade="lead", entidade_id=a["lead_id"], antes={k: a[k] for k in ("id", "nome_original", "tamanho_bytes")})
    conn.execute(text("DELETE FROM arquivos WHERE id = :i"), {"i": arquivo_id})
    tarefas.add_task(remover, [a["caminho"]])
    return Response(status_code=204)
