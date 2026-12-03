from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import text
from sqlalchemy.engine import Connection

from ..auditoria import registrar
from ..db import get_conn
from ..permissoes import exigir_acesso_lead, exigir_uma_das, exigir_permissao
from ..schemas import InteracaoIn
from ..security import Sessao, usuario_atual
from ..services import recalcular_primeira_resposta
from ..utils import todas, uma

router = APIRouter(tags=["Interações e agenda"])


def _checar_lead(conn: Connection, lead_id: int, sessao: Sessao) -> dict:
    lead = uma(conn.execute(text("SELECT id, responsavel_id FROM leads WHERE id = :i"), {"i": lead_id}))
    if not lead: raise HTTPException(404, "Lead não encontrado.")
    exigir_acesso_lead(sessao, lead["responsavel_id"])
    return lead


@router.get("/leads/{lead_id}/interacoes", summary="Linha do tempo de interações do lead")
def listar(lead_id: int, sessao: Sessao = Depends(exigir_uma_das("interactions:read_all", "interactions:read_assigned")),
           conn: Connection = Depends(get_conn)):
    _checar_lead(conn, lead_id, sessao)
    return todas(conn.execute(text("""SELECT i.id, i.tipo, i.direcao, i.resumo, i.proximo_contato_em, i.ocorrido_em,
                  i.usuario_id, u.nome AS usuario FROM interacoes i LEFT JOIN usuarios u ON u.id = i.usuario_id
           WHERE i.lead_id = :i ORDER BY i.ocorrido_em DESC, i.id DESC"""), {"i": lead_id}))


@router.post("/leads/{lead_id}/interacoes", status_code=201, summary="Registrar interação")
def criar(lead_id: int, dados: InteracaoIn,
          sessao: Sessao = Depends(exigir_uma_das("interactions:create_all", "interactions:create_assigned")),
          usuario_id: int | None = Depends(usuario_atual), conn: Connection = Depends(get_conn)):
    _checar_lead(conn, lead_id, sessao)
    if dados.ocorrido_em is not None:
        if sessao.papel != "admin":
            raise HTTPException(403, "Somente um administrador pode registrar uma interação com data/hora retroativa.")
        if not (dados.justificativa_ocorrido_em or "").strip():
            raise HTTPException(422, "Informe a justificativa para registrar uma data/hora diferente do momento atual.")
    direcao = "saida" if dados.tipo == "nota" else dados.direcao
    res = conn.execute(text("""INSERT INTO interacoes (lead_id, usuario_id, tipo, direcao, resumo, proximo_contato_em, ocorrido_em)
                VALUES (:lead_id, :usuario_id, :tipo, :direcao, :resumo, :proximo, COALESCE(:ocorrido, NOW()))"""),
        {"lead_id": lead_id, "usuario_id": usuario_id, "tipo": dados.tipo, "direcao": direcao,
         "resumo": dados.resumo, "proximo": dados.proximo_contato_em, "ocorrido": dados.ocorrido_em})
    # A primeira resposta é a primeira saída real da equipe (notas internas não contam).
    # Recalcular após inserir mantém o indicador correto mesmo em bancos sem trigger legado.
    recalcular_primeira_resposta(conn, lead_id)
    registrar(conn, sessao, acao="registrar_interacao", entidade="lead", entidade_id=lead_id,
              depois={"interacao_id": res.lastrowid, "tipo": dados.tipo, "direcao": direcao,
                      "proximo_contato_em": dados.proximo_contato_em,
                      "data_historica_informada": dados.ocorrido_em is not None},
              justificativa=dados.justificativa_ocorrido_em)
    return {"id": res.lastrowid}


@router.delete("/interacoes/{interacao_id}", status_code=204, summary="Excluir interação")
def excluir(interacao_id: int, sessao: Sessao = Depends(exigir_permissao("interactions:delete_all")),
            conn: Connection = Depends(get_conn)):
    row = uma(conn.execute(text("SELECT id, lead_id, usuario_id, tipo, direcao, resumo, proximo_contato_em, ocorrido_em FROM interacoes WHERE id = :i"), {"i": interacao_id}))
    if not row: raise HTTPException(404, "Interação não encontrada.")
    registrar(conn, sessao, acao="excluir_interacao", entidade="lead", entidade_id=row["lead_id"],
              antes={k: row[k] for k in ("id", "usuario_id", "tipo", "direcao", "proximo_contato_em", "ocorrido_em")},
              depois={"conteudo_da_interacao_removido": True})
    conn.execute(text("DELETE FROM interacoes WHERE id = :i"), {"i": interacao_id})
    recalcular_primeira_resposta(conn, row["lead_id"])
    return Response(status_code=204)


@router.get("/agenda", summary="Follow-ups pendentes e futuros de leads abertos")
def agenda(de: datetime | None = None, ate: datetime | None = None, responsavel_id: int | None = None,
           sessao: Sessao = Depends(exigir_uma_das("agenda:read_all", "agenda:read_assigned")),
           conn: Connection = Depends(get_conn)):
    """Retorna o próximo contato vigente de cada lead aberto. Sem datas, mostra atrasados e futuros."""
    if sessao.papel == "atendente":
        responsavel_id = sessao.usuario_id
    filtros = []
    params = {"resp": responsavel_id, "de": de, "ate": ate}
    if responsavel_id is not None: filtros.append("AND l.responsavel_id = :resp")
    if de is not None: filtros.append("AND i.proximo_contato_em >= :de")
    if ate is not None: filtros.append("AND i.proximo_contato_em <= :ate")
    return todas(conn.execute(text(f"""SELECT i.lead_id, i.proximo_contato_em, i.tipo AS ultima_interacao_tipo,
                        c.nome_completo, c.telefone, c.email, e.nome AS etapa, l.responsavel_id, u.nome AS responsavel,
                        CASE WHEN i.proximo_contato_em < NOW() THEN 'atrasado'
                             WHEN DATE(i.proximo_contato_em) = CURDATE() THEN 'hoje' ELSE 'futuro' END AS situacao
                 FROM interacoes i JOIN leads l ON l.id = i.lead_id JOIN contatos c ON c.id = l.contato_id
                 JOIN etapas_funil e ON e.id = l.etapa_id LEFT JOIN usuarios u ON u.id = l.responsavel_id
                 WHERE e.tipo = 'aberto' AND i.proximo_contato_em IS NOT NULL
                   AND i.id = (SELECT i2.id FROM interacoes i2 WHERE i2.lead_id = i.lead_id
                               ORDER BY i2.ocorrido_em DESC, i2.id DESC LIMIT 1)
                   {' '.join(filtros)}
                 ORDER BY CASE WHEN i.proximo_contato_em < NOW() THEN 0 ELSE 1 END,
                          i.proximo_contato_em ASC"""), params))
