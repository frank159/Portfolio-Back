from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, Response, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import text
from sqlalchemy.engine import Connection

from ..db import get_conn
from ..files import caminho_absoluto, registrar_arquivos, remover, salvar_varios
from ..security import exigir_login
from ..utils import todas, uma

router = APIRouter(tags=["Arquivos"], dependencies=[Depends(exigir_login)])


@router.get("/leads/{lead_id}/arquivos", summary="Listar arquivos do lead")
def listar(lead_id: int, conn: Connection = Depends(get_conn)):
    return todas(conn.execute(text(
        """SELECT id, nome_original, extensao, mime_type, tamanho_bytes, enviado_em
           FROM arquivos WHERE lead_id = :i ORDER BY id"""), {"i": lead_id}))


@router.post("/leads/{lead_id}/arquivos", status_code=201, summary="Anexar arquivos ao lead")
def anexar(lead_id: int, arquivos: list[UploadFile] = File(...), conn: Connection = Depends(get_conn)):
    if not conn.execute(text("SELECT 1 FROM leads WHERE id = :i"), {"i": lead_id}).first():
        raise HTTPException(404, "Lead não encontrado.")
    existentes = conn.execute(text("SELECT COUNT(*) FROM arquivos WHERE lead_id = :i"), {"i": lead_id}).scalar_one()
    salvos = salvar_varios(arquivos, ja_existentes=existentes)
    try:
        registrar_arquivos(conn, lead_id, salvos)
    except BaseException:
        remover([a["caminho"] for a in salvos])
        raise
    return {"anexados": len(salvos)}


@router.get("/arquivos/{arquivo_id}/download", summary="Baixar arquivo")
def baixar(arquivo_id: int, conn: Connection = Depends(get_conn)):
    a = uma(conn.execute(text("SELECT caminho, nome_original, mime_type FROM arquivos WHERE id = :i"), {"i": arquivo_id}))
    if not a:
        raise HTTPException(404, "Arquivo não encontrado.")
    caminho = caminho_absoluto(a["caminho"])
    if not caminho.is_file():
        raise HTTPException(410, "O arquivo não existe mais no armazenamento.")
    return FileResponse(caminho, filename=a["nome_original"],
                        media_type=a["mime_type"] or "application/octet-stream")


@router.delete("/arquivos/{arquivo_id}", status_code=204, summary="Excluir arquivo")
def excluir(arquivo_id: int, tarefas: BackgroundTasks, conn: Connection = Depends(get_conn)):
    a = uma(conn.execute(text("SELECT caminho FROM arquivos WHERE id = :i"), {"i": arquivo_id}))
    if not a:
        raise HTTPException(404, "Arquivo não encontrado.")
    conn.execute(text("DELETE FROM arquivos WHERE id = :i"), {"i": arquivo_id})
    tarefas.add_task(remover, [a["caminho"]])
    return Response(status_code=204)
