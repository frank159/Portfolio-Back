from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import text
from sqlalchemy.engine import Connection

from ..auditoria import registrar
from ..db import get_conn
from ..schemas import InvestimentoIn
from ..security import Sessao
from ..permissoes import exigir_permissao
from ..utils import todas, uma

router = APIRouter(prefix="/investimentos", tags=["Investimentos (mídia)"])


@router.get("", summary="Investimento mensal por origem")
def listar(origem_id: int | None = None, de: date | None = None, ate: date | None = None,
           _sessao: Sessao = Depends(exigir_permissao("marketing:read")), conn: Connection = Depends(get_conn)):
    onde, p = [], {}
    if origem_id is not None: onde.append("i.origem_id = :o"); p["o"] = origem_id
    if de: onde.append("i.mes >= :de"); p["de"] = de.replace(day=1)
    if ate: onde.append("i.mes <= :ate"); p["ate"] = ate.replace(day=1)
    clausula = f"WHERE {' AND '.join(onde)}" if onde else ""
    return todas(conn.execute(text(f"""SELECT i.origem_id, o.nome AS origem, i.mes, i.valor FROM investimentos i
            JOIN origens o ON o.id = i.origem_id {clausula} ORDER BY i.mes DESC, o.nome"""), p))


@router.put("", summary="Criar ou atualizar investimento (upsert)")
def salvar(dados: InvestimentoIn, sessao: Sessao = Depends(exigir_permissao("marketing:write")), conn: Connection = Depends(get_conn)):
    if not conn.execute(text("SELECT 1 FROM origens WHERE id = :i"), {"i": dados.origem_id}).first():
        raise HTTPException(422, "origem_id inexistente.")
    antes = uma(conn.execute(text("SELECT origem_id, mes, valor FROM investimentos WHERE origem_id = :o AND mes = :m"),
                             {"o": dados.origem_id, "m": dados.mes}))
    conn.execute(text("""INSERT INTO investimentos (origem_id, mes, valor) VALUES (:origem_id, :mes, :valor)
                ON DUPLICATE KEY UPDATE valor = :valor"""), dados.model_dump())
    depois = uma(conn.execute(text("SELECT origem_id, mes, valor FROM investimentos WHERE origem_id = :o AND mes = :m"),
                              {"o": dados.origem_id, "m": dados.mes}))
    registrar(conn, sessao, acao="salvar_investimento", entidade="investimento", entidade_id=f"{dados.origem_id}:{dados.mes}",
              antes=antes, depois=depois)
    return {"origem_id": dados.origem_id, "mes": dados.mes, "valor": dados.valor}


@router.delete("/{origem_id}/{mes}", status_code=204, summary="Excluir investimento")
def excluir(origem_id: int, mes: date, sessao: Sessao = Depends(exigir_permissao("marketing:write")), conn: Connection = Depends(get_conn)):
    mes = mes.replace(day=1)
    antes = uma(conn.execute(text("SELECT origem_id, mes, valor FROM investimentos WHERE origem_id = :o AND mes = :m"),
                             {"o": origem_id, "m": mes}))
    if not antes: raise HTTPException(404, "Investimento não encontrado.")
    conn.execute(text("DELETE FROM investimentos WHERE origem_id = :o AND mes = :m"), {"o": origem_id, "m": mes})
    registrar(conn, sessao, acao="excluir_investimento", entidade="investimento", entidade_id=f"{origem_id}:{mes}", antes=antes)
    return Response(status_code=204)
