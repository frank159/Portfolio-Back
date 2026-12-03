from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import text
from sqlalchemy.engine import Connection

from ..db import get_conn
from ..schemas import InvestimentoIn
from ..security import exigir_login
from ..utils import todas

router = APIRouter(prefix="/investimentos", tags=["Investimentos (mídia)"],
                   dependencies=[Depends(exigir_login)])


@router.get("", summary="Investimento mensal por origem")
def listar(
    origem_id: int | None = None,
    de: date | None = None,
    ate: date | None = None,
    conn: Connection = Depends(get_conn),
):
    onde, p = [], {}
    if origem_id is not None:
        onde.append("i.origem_id = :o"); p["o"] = origem_id
    if de:
        onde.append("i.mes >= :de"); p["de"] = de.replace(day=1)
    if ate:
        onde.append("i.mes <= :ate"); p["ate"] = ate.replace(day=1)
    clausula = f"WHERE {' AND '.join(onde)}" if onde else ""
    return todas(conn.execute(text(
        f"""SELECT i.origem_id, o.nome AS origem, i.mes, i.valor
            FROM investimentos i JOIN origens o ON o.id = i.origem_id
            {clausula} ORDER BY i.mes DESC, o.nome"""), p))


@router.put("", summary="Criar ou atualizar o investimento de um mês/origem (upsert)")
def salvar(dados: InvestimentoIn, conn: Connection = Depends(get_conn)):
    if not conn.execute(text("SELECT 1 FROM origens WHERE id = :i"), {"i": dados.origem_id}).first():
        raise HTTPException(422, "origem_id inexistente.")
    conn.execute(
        text("""INSERT INTO investimentos (origem_id, mes, valor) VALUES (:origem_id, :mes, :valor)
                ON DUPLICATE KEY UPDATE valor = :valor"""),
        dados.model_dump(),
    )
    return {"origem_id": dados.origem_id, "mes": dados.mes, "valor": dados.valor}


@router.delete("/{origem_id}/{mes}", status_code=204, summary="Excluir investimento (mes = YYYY-MM-01)")
def excluir(origem_id: int, mes: date, conn: Connection = Depends(get_conn)):
    res = conn.execute(text("DELETE FROM investimentos WHERE origem_id = :o AND mes = :m"),
                       {"o": origem_id, "m": mes.replace(day=1)})
    if res.rowcount == 0:
        raise HTTPException(404, "Investimento não encontrado.")
    return Response(status_code=204)
