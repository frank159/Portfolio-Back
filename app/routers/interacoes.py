from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import text
from sqlalchemy.engine import Connection

from ..db import get_conn
from ..schemas import InteracaoIn
from ..security import exigir_login, usuario_atual
from ..utils import todas

router = APIRouter(tags=["Interações e agenda"], dependencies=[Depends(exigir_login)])


@router.get("/leads/{lead_id}/interacoes", summary="Linha do tempo de interações do lead")
def listar(lead_id: int, conn: Connection = Depends(get_conn)):
    if not conn.execute(text("SELECT 1 FROM leads WHERE id = :i"), {"i": lead_id}).first():
        raise HTTPException(404, "Lead não encontrado.")
    return todas(conn.execute(text(
        """SELECT i.id, i.tipo, i.direcao, i.resumo, i.proximo_contato_em, i.ocorrido_em,
                  i.usuario_id, u.nome AS usuario
           FROM interacoes i LEFT JOIN usuarios u ON u.id = i.usuario_id
           WHERE i.lead_id = :i ORDER BY i.ocorrido_em DESC, i.id DESC"""), {"i": lead_id}))


@router.post("/leads/{lead_id}/interacoes", status_code=201,
             summary="Registrar interação (e-mail, ligação, WhatsApp, reunião ou nota)")
def criar(
    lead_id: int,
    dados: InteracaoIn,
    usuario_id: int | None = Depends(usuario_atual),
    conn: Connection = Depends(get_conn),
):
    if not conn.execute(text("SELECT 1 FROM leads WHERE id = :i"), {"i": lead_id}).first():
        raise HTTPException(404, "Lead não encontrado.")
    # O trigger trg_primeira_resposta preenche leads.primeira_resposta_em
    # quando a interação é de saída e não é uma nota.
    res = conn.execute(
        text("""INSERT INTO interacoes (lead_id, usuario_id, tipo, direcao, resumo, proximo_contato_em, ocorrido_em)
                VALUES (:lead_id, :usuario_id, :tipo, :direcao, :resumo, :proximo, COALESCE(:ocorrido, NOW()))"""),
        {"lead_id": lead_id, "usuario_id": usuario_id, "tipo": dados.tipo, "direcao": dados.direcao,
         "resumo": dados.resumo, "proximo": dados.proximo_contato_em, "ocorrido": dados.ocorrido_em},
    )
    return {"id": res.lastrowid}


@router.delete("/interacoes/{interacao_id}", status_code=204, summary="Excluir interação")
def excluir(interacao_id: int, conn: Connection = Depends(get_conn)):
    row = conn.execute(text("SELECT lead_id FROM interacoes WHERE id = :i"), {"i": interacao_id}).first()
    if not row:
        raise HTTPException(404, "Interação não encontrada.")
    lead_id = row[0]
    conn.execute(text("DELETE FROM interacoes WHERE id = :i"), {"i": interacao_id})
    # recalcula a 1ª resposta (o trigger só trata inserções)
    conn.execute(
        text("""UPDATE leads SET primeira_resposta_em =
                  (SELECT MIN(ocorrido_em) FROM interacoes
                    WHERE lead_id = :l AND direcao = 'saida' AND tipo <> 'nota')
                WHERE id = :l"""),
        {"l": lead_id},
    )
    return Response(status_code=204)


@router.get("/agenda", summary="Follow-ups pendentes (leads abertos com próximo contato agendado)")
def agenda(
    ate: datetime | None = None,
    responsavel_id: int | None = None,
    conn: Connection = Depends(get_conn),
):
    """Considera só a **última** interação de cada lead: é ela que define o próximo contato vigente.
    Sem `ate`, devolve tudo o que já venceu até agora (atrasados + de hoje)."""
    filtro = "AND l.responsavel_id = :resp" if responsavel_id is not None else ""
    return todas(conn.execute(
        text(f"""SELECT i.lead_id, i.proximo_contato_em, i.tipo AS ultima_interacao_tipo,
                        c.nome_completo, c.telefone, c.email, e.nome AS etapa,
                        u.nome AS responsavel
                 FROM interacoes i
                 JOIN leads l        ON l.id = i.lead_id
                 JOIN contatos c     ON c.id = l.contato_id
                 JOIN etapas_funil e ON e.id = l.etapa_id
                 LEFT JOIN usuarios u ON u.id = l.responsavel_id
                 WHERE e.tipo = 'aberto'
                   AND i.proximo_contato_em IS NOT NULL
                   AND i.proximo_contato_em <= COALESCE(:ate, NOW())
                   {filtro}
                   AND i.id = (SELECT i2.id FROM interacoes i2 WHERE i2.lead_id = i.lead_id
                               ORDER BY i2.ocorrido_em DESC, i2.id DESC LIMIT 1)
                 ORDER BY i.proximo_contato_em"""),
        {"ate": ate, "resp": responsavel_id},
    ))
