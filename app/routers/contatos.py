from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Response
from sqlalchemy import text
from sqlalchemy.engine import Connection

from ..db import get_conn
from ..files import remover
from ..schemas import ContatoAtualizar
from ..security import exigir_login
from ..utils import atualizar, like, paginar, todas, uma

router = APIRouter(prefix="/contatos", tags=["Contatos"], dependencies=[Depends(exigir_login)])


@router.get("", summary="Listar contatos")
def listar(
    q: str | None = Query(None, description="Busca por nome, e-mail ou telefone"),
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    conn: Connection = Depends(get_conn),
):
    onde, p = [], {}
    if q:
        onde.append("(c.nome_completo LIKE :q OR c.email LIKE :q OR c.telefone LIKE :q)")
        p["q"] = like(q)
    return paginar(
        conn,
        colunas="""c.id, c.nome_completo, c.email, c.telefone, c.criado_em,
                   (SELECT COUNT(*) FROM leads l WHERE l.contato_id = c.id) AS total_leads""",
        origem="FROM contatos c", onde=onde, params=p,
        ordem="c.criado_em DESC, c.id DESC", page=page, per_page=per_page,
    )


@router.get("/{contato_id}", summary="Contato com todos os seus leads")
def detalhe(contato_id: int, conn: Connection = Depends(get_conn)):
    contato = uma(conn.execute(
        text("SELECT id, nome_completo, email, telefone, criado_em, atualizado_em FROM contatos WHERE id = :i"),
        {"i": contato_id}))
    if not contato:
        raise HTTPException(404, "Contato não encontrado.")
    contato["leads"] = todas(conn.execute(text(
        """SELECT l.id, l.criado_em, m.nome AS motivo, o.nome AS origem, e.nome AS etapa,
                  e.tipo AS etapa_tipo, l.valor_estimado, l.valor_fechado
           FROM leads l
           JOIN motivos_contato m ON m.id = l.motivo_id
           JOIN origens o         ON o.id = l.origem_id
           JOIN etapas_funil e    ON e.id = l.etapa_id
           WHERE l.contato_id = :i ORDER BY l.criado_em DESC"""), {"i": contato_id}))
    return contato


@router.patch("/{contato_id}", summary="Atualizar contato (parcial)")
def atualizar_contato(contato_id: int, dados: ContatoAtualizar, conn: Connection = Depends(get_conn)):
    atualizar(conn, "contatos", contato_id, dados.model_dump(exclude_unset=True))
    return {"id": contato_id}


@router.delete("/{contato_id}", status_code=204,
               summary="Excluir contato e tudo ligado a ele (direito de eliminação — LGPD)")
def excluir(contato_id: int, tarefas: BackgroundTasks, conn: Connection = Depends(get_conn)):
    if not conn.execute(text("SELECT 1 FROM contatos WHERE id = :i"), {"i": contato_id}).first():
        raise HTTPException(404, "Contato não encontrado.")
    caminhos = [r["caminho"] for r in todas(conn.execute(text(
        "SELECT a.caminho FROM arquivos a JOIN leads l ON l.id = a.lead_id WHERE l.contato_id = :i"),
        {"i": contato_id}))]
    conn.execute(text("DELETE FROM contatos WHERE id = :i"), {"i": contato_id})  # cascata: leads, arquivos...
    tarefas.add_task(remover, caminhos)
    return Response(status_code=204)
