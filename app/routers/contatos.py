from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Response
from sqlalchemy import text
from sqlalchemy.engine import Connection

from ..auditoria import registrar
from ..db import get_conn
from ..files import remover
from ..permissoes import exigir_acesso_lead, exigir_uma_das, exigir_permissao
from ..schemas import ContatoAtualizar
from ..security import Sessao
from ..utils import atualizar, like, paginar, todas, uma

router = APIRouter(prefix="/contatos", tags=["Contatos"])


@router.get("", summary="Listar contatos")
def listar(q: str | None = Query(None), page: int = Query(1, ge=1), per_page: int = Query(20, ge=1, le=100),
          sessao: Sessao = Depends(exigir_uma_das("contacts:read_all", "contacts:read_assigned")),
          conn: Connection = Depends(get_conn)):
    onde, p = [], {}
    if q:
        onde.append("(c.nome_completo LIKE :q OR c.email LIKE :q OR c.telefone LIKE :q)"); p["q"] = like(q)
    if sessao.papel == "atendente":
        onde.append("EXISTS (SELECT 1 FROM leads lx WHERE lx.contato_id = c.id AND lx.responsavel_id = :ator)"); p["ator"] = sessao.usuario_id
        total_leads_sql = "(SELECT COUNT(*) FROM leads l WHERE l.contato_id = c.id AND l.responsavel_id = :ator)"
    else:
        total_leads_sql = "(SELECT COUNT(*) FROM leads l WHERE l.contato_id = c.id)"
    return paginar(conn, colunas=f"""c.id, c.nome_completo, c.email, c.telefone, c.criado_em,
                   {total_leads_sql} AS total_leads""",
        origem="FROM contatos c", onde=onde, params=p, ordem="c.criado_em DESC, c.id DESC", page=page, per_page=per_page)


@router.get("/{contato_id}", summary="Contato com leads visíveis para o usuário")
def detalhe(contato_id: int, sessao: Sessao = Depends(exigir_uma_das("contacts:read_all", "contacts:read_assigned")),
            conn: Connection = Depends(get_conn)):
    contato = uma(conn.execute(text("SELECT id, nome_completo, email, telefone, criado_em, atualizado_em FROM contatos WHERE id = :i"), {"i": contato_id}))
    if not contato: raise HTTPException(404, "Contato não encontrado.")
    filtro = "AND l.responsavel_id = :ator" if sessao.papel == "atendente" else ""
    params = {"i": contato_id, "ator": sessao.usuario_id}
    contato["leads"] = todas(conn.execute(text(f"""SELECT l.id, l.criado_em, m.nome AS motivo, o.nome AS origem, e.nome AS etapa,
                  e.tipo AS etapa_tipo, l.valor_estimado, l.valor_fechado, l.responsavel_id
           FROM leads l JOIN motivos_contato m ON m.id = l.motivo_id JOIN origens o ON o.id = l.origem_id
           JOIN etapas_funil e ON e.id = l.etapa_id WHERE l.contato_id = :i {filtro} ORDER BY l.criado_em DESC"""), params))
    if sessao.papel == "atendente" and not contato["leads"]: raise HTTPException(404, "Contato não encontrado.")
    return contato


@router.patch("/{contato_id}", summary="Atualizar contato (parcial)")
def atualizar_contato(contato_id: int, dados: ContatoAtualizar,
                      sessao: Sessao = Depends(exigir_uma_das("contacts:update_all", "contacts:update_assigned")),
                      conn: Connection = Depends(get_conn)):
    antes = uma(conn.execute(text("SELECT id, nome_completo, email, telefone FROM contatos WHERE id = :i"), {"i": contato_id}))
    if not antes: raise HTTPException(404, "Contato não encontrado.")
    if sessao.papel == "atendente":
        possui_lead = conn.execute(text("SELECT 1 FROM leads WHERE contato_id = :c AND responsavel_id = :u LIMIT 1"),
                                   {"c": contato_id, "u": sessao.usuario_id}).first()
        if not possui_lead: raise HTTPException(404, "Contato não encontrado.")
        # Contato pode estar compartilhado por oportunidades de outros responsáveis.
        # Evita que um atendente altere dados que aparecem na carteira de outro colaborador.
        carteira_alheia = conn.execute(text("""SELECT 1 FROM leads
            WHERE contato_id = :c AND (responsavel_id IS NULL OR responsavel_id <> :u) LIMIT 1"""),
            {"c": contato_id, "u": sessao.usuario_id}).first()
        if carteira_alheia:
            raise HTTPException(409, "Este contato também está vinculado a leads de outros responsáveis. Solicite ao coordenador que centralize a atualização.")
    campos = dados.model_dump(exclude_unset=True)
    if campos.get("email"): campos["email"] = str(campos["email"]).lower()
    atualizar(conn, "contatos", contato_id, campos)
    depois = uma(conn.execute(text("SELECT id, nome_completo, email, telefone FROM contatos WHERE id = :i"), {"i": contato_id}))
    registrar(conn, sessao, acao="atualizar_contato", entidade="contato", entidade_id=contato_id, antes=antes, depois=depois)
    return {"id": contato_id}


@router.delete("/{contato_id}", status_code=204, summary="Excluir contato e tudo ligado a ele (LGPD)")
def excluir(contato_id: int, tarefas: BackgroundTasks, sessao: Sessao = Depends(exigir_permissao("contacts:delete")),
            conn: Connection = Depends(get_conn)):
    contato = uma(conn.execute(text("SELECT id, nome_completo, email FROM contatos WHERE id = :i"), {"i": contato_id}))
    if not contato: raise HTTPException(404, "Contato não encontrado.")
    caminhos = [r["caminho"] for r in todas(conn.execute(text("SELECT a.caminho FROM arquivos a JOIN leads l ON l.id = a.lead_id WHERE l.contato_id = :i"), {"i": contato_id}))]
    total_leads = conn.execute(text("SELECT COUNT(*) FROM leads WHERE contato_id = :i"), {"i": contato_id}).scalar_one()
    total_arquivos = len(caminhos)
    # Não manter nome, e-mail ou telefone de uma pessoa cuja eliminação foi solicitada.
    # Preservamos somente metadados mínimos necessários para comprovar a operação.
    registrar(conn, sessao, acao="eliminar_contato_lgpd", entidade="contato", entidade_id=contato_id,
              antes={"contato_id": contato_id, "leads_vinculados": total_leads, "arquivos_vinculados": total_arquivos},
              depois={"registro_pessoal_removido": True, "dados_pessoais_preservados_na_auditoria": False},
              justificativa="Exclusão em cascata solicitada para exercício do direito de eliminação.")
    conn.execute(text("DELETE FROM contatos WHERE id = :i"), {"i": contato_id})
    tarefas.add_task(remover, caminhos)
    return Response(status_code=204)
