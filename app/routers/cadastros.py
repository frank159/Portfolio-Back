"""Cadastros de apoio e administração segura da equipe."""
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.engine import Connection

from ..auditoria import registrar
from ..config import get_settings
from ..db import get_conn
from ..email_acesso import enviar_link_acesso, smtp_configurado
from ..schemas import CadastroAtualizar, CadastroIn, UsuarioAtualizar, UsuarioIn
from ..security import Sessao, autenticar
from ..permissoes import exigir_permissao, exigir_uma_das
from ..tokens_acesso import emitir
from ..utils import atualizar, todas, uma

TAG = "Cadastros de apoio"


def _crud_simples(tabela: str, prefixo: str, rotulo: str, permissao_escrita: str, permissao_leitura: str = "catalogs:read") -> APIRouter:
    r = APIRouter(prefix=prefixo, tags=[TAG])

    @r.get("", summary=f"Listar {rotulo}")
    def listar(somente_ativos: bool = False, _sessao: Sessao = Depends(exigir_permissao(permissao_leitura)),
               conn: Connection = Depends(get_conn)):
        filtro = "WHERE ativo = TRUE" if somente_ativos else ""
        return todas(conn.execute(text(f"SELECT id, nome, ativo FROM {tabela} {filtro} ORDER BY nome")))

    @r.post("", status_code=201, summary=f"Criar {rotulo[:-1] if rotulo.endswith('s') else rotulo}")
    def criar(dados: CadastroIn, sessao: Sessao = Depends(exigir_permissao(permissao_escrita)),
              conn: Connection = Depends(get_conn)):
        res = conn.execute(text(f"INSERT INTO {tabela} (nome, ativo) VALUES (:nome, :ativo)"), dados.model_dump())
        registrar(conn, sessao, acao="criar", entidade=tabela, entidade_id=res.lastrowid,
                  depois={"nome": dados.nome, "ativo": dados.ativo})
        return {"id": res.lastrowid}

    @r.patch("/{item_id}", summary="Renomear / ativar / desativar")
    def editar(item_id: int, dados: CadastroAtualizar, sessao: Sessao = Depends(exigir_permissao(permissao_escrita)),
               conn: Connection = Depends(get_conn)):
        antes = uma(conn.execute(text(f"SELECT id, nome, ativo FROM {tabela} WHERE id = :i"), {"i": item_id}))
        if not antes:
            raise HTTPException(404, "Cadastro não encontrado.")
        campos = dados.model_dump(exclude_unset=True)
        atualizar(conn, tabela, item_id, campos)
        depois = uma(conn.execute(text(f"SELECT id, nome, ativo FROM {tabela} WHERE id = :i"), {"i": item_id}))
        registrar(conn, sessao, acao="atualizar", entidade=tabela, entidade_id=item_id, antes=antes, depois=depois)
        return {"id": item_id}

    return r


motivos = _crud_simples("motivos_contato", "/motivos-contato", "motivos de contato", "catalogs:manage")
origens = _crud_simples("origens", "/origens", "origens", "origins:manage", "origins:read")

etapas = APIRouter(prefix="/etapas", tags=[TAG])


@etapas.get("", summary="Etapas do funil (em ordem)")
def listar_etapas(_sessao: Sessao = Depends(exigir_permissao("catalogs:read")), conn: Connection = Depends(get_conn)):
    return todas(conn.execute(text("SELECT id, nome, ordem, tipo FROM etapas_funil ORDER BY ordem")))


usuarios = APIRouter(prefix="/usuarios", tags=[TAG])


@usuarios.get("/responsaveis", summary="Lista mínima de colaboradores ativos para atribuição")
def listar_responsaveis(_sessao: Sessao = Depends(exigir_permissao("users:responsibles")), conn: Connection = Depends(get_conn)):
    return todas(conn.execute(text("SELECT id, nome, papel FROM usuarios WHERE ativo = TRUE AND senha_hash IS NOT NULL AND papel IN ('admin', 'coordenador', 'atendente') ORDER BY nome")))


@usuarios.get("", summary="Listar usuários e papéis")
def listar_usuarios(somente_ativos: bool = False, _sessao: Sessao = Depends(exigir_permissao("users:list")),
                    conn: Connection = Depends(get_conn)):
    filtro = "WHERE ativo = TRUE" if somente_ativos else ""
    return todas(conn.execute(text(f"""SELECT id, nome, email, papel, ativo, senha_hash IS NOT NULL AS acesso_ativado,
                                criado_em, ultimo_login_em FROM usuarios {filtro} ORDER BY nome""")))


@usuarios.post("", status_code=201, summary="Cadastrar colaborador e enviar convite de ativação")
def criar_usuario(dados: UsuarioIn, tarefas: BackgroundTasks,
                  sessao: Sessao = Depends(exigir_permissao("users:manage")),
                  conn: Connection = Depends(get_conn)):
    if not smtp_configurado():
        raise HTTPException(503, "Configure SMTP no backend antes de convidar colaboradores.")
    email = str(dados.email).strip().lower()
    try:
        res = conn.execute(text("INSERT INTO usuarios (nome, email, papel, ativo) VALUES (:nome, :email, :papel, :ativo)"),
                           {**dados.model_dump(), "email": email})
    except IntegrityError as erro:
        raise HTTPException(409, "Já existe um colaborador cadastrado com esse e-mail.") from erro
    usuario_id = res.lastrowid
    cfg = get_settings()
    token = emitir(conn, usuario_id, "ativacao", sessao.usuario_id, cfg.convite_expira_horas * 60)
    link = f"{cfg.app_public_url.rstrip('/')}/ativar-conta?token={token}"
    tarefas.add_task(enviar_link_acesso, email, dados.nome, link, "ativacao")
    registrar(conn, sessao, acao="convidar", entidade="usuario", entidade_id=usuario_id,
              depois={"nome": dados.nome, "email": email, "papel": dados.papel, "ativo": dados.ativo})
    return {"id": usuario_id, "convite_agendado": True, "expira_em_horas": cfg.convite_expira_horas}


@usuarios.post("/{usuario_id}/reenviar-convite", status_code=202, summary="Reenviar convite de ativação")
def reenviar_convite(usuario_id: int, tarefas: BackgroundTasks,
                     sessao: Sessao = Depends(exigir_permissao("users:manage")),
                     conn: Connection = Depends(get_conn)):
    if not smtp_configurado():
        raise HTTPException(503, "Configure SMTP no backend antes de enviar convites.")
    usuario = uma(conn.execute(text("SELECT id, nome, email, ativo, senha_hash FROM usuarios WHERE id = :i"), {"i": usuario_id}))
    if not usuario:
        raise HTTPException(404, "Usuário não encontrado.")
    if not usuario["ativo"]:
        raise HTTPException(409, "Ative o usuário antes de reenviar o convite.")
    if usuario["senha_hash"]:
        raise HTTPException(409, "Esta conta já foi ativada. Use a recuperação de senha.")
    cfg = get_settings()
    token = emitir(conn, usuario_id, "ativacao", sessao.usuario_id, cfg.convite_expira_horas * 60)
    link = f"{cfg.app_public_url.rstrip('/')}/ativar-conta?token={token}"
    tarefas.add_task(enviar_link_acesso, usuario["email"], usuario["nome"], link, "ativacao")
    registrar(conn, sessao, acao="reenviar_convite", entidade="usuario", entidade_id=usuario_id,
              depois={"email": usuario["email"]})
    return {"convite_agendado": True}


@usuarios.patch("/{usuario_id}", summary="Atualizar papel ou desativar usuário")
def editar_usuario(usuario_id: int, dados: UsuarioAtualizar,
                   sessao: Sessao = Depends(exigir_permissao("users:manage")),
                   conn: Connection = Depends(get_conn)):
    # Serializa alterações de papel/status para impedir que duas operações concorrentes
    # removam simultaneamente o último administrador ativo.
    conn.execute(text("SELECT id FROM usuarios WHERE papel = 'admin' AND ativo = TRUE ORDER BY id FOR UPDATE")).all()
    antes = uma(conn.execute(text("SELECT id, nome, email, papel, ativo FROM usuarios WHERE id = :i FOR UPDATE"), {"i": usuario_id}))
    if not antes:
        raise HTTPException(404, "Usuário não encontrado.")
    campos = dados.model_dump(exclude_unset=True)
    if campos.get("email"):
        campos["email"] = str(campos["email"]).lower()
    if not campos:
        raise HTTPException(400, "Informe pelo menos um campo para atualizar.")
    if "papel" in campos and campos["papel"] is None:
        raise HTTPException(422, "O papel do usuário não pode ser nulo.")
    if "ativo" in campos and campos["ativo"] is None:
        raise HTTPException(422, "O status do usuário não pode ser nulo.")

    novo_papel = campos.get("papel", antes["papel"])
    novo_ativo = campos.get("ativo", antes["ativo"])
    if antes["papel"] == "admin" and (novo_papel != "admin" or not novo_ativo):
        admins = conn.execute(text("SELECT COUNT(*) FROM usuarios WHERE papel = 'admin' AND ativo = TRUE" )).scalar_one()
        if admins <= 1:
            raise HTTPException(409, "Não é permitido remover ou desativar o último administrador ativo.")
    perde_acesso_a_leads = (not novo_ativo) or (novo_papel == "marketing" and antes["papel"] != "marketing")
    if perde_acesso_a_leads and antes["ativo"]:
        abertos = conn.execute(text("""SELECT COUNT(*) FROM leads l JOIN etapas_funil e ON e.id = l.etapa_id
                                      WHERE l.responsavel_id = :u AND e.tipo = 'aberto'"""), {"u": usuario_id}).scalar_one()
        if abertos:
            acao = "desativar" if not novo_ativo else "mudar para Marketing"
            raise HTTPException(409, f"Este colaborador ainda possui {abertos} lead(s) em aberto. Transfira a carteira antes de {acao}.")
    try:
        atualizar(conn, "usuarios", usuario_id, campos)
    except IntegrityError as erro:
        raise HTTPException(409, "Já existe outro colaborador usando esse e-mail.") from erro
    if "ativo" in campos or "papel" in campos or "email" in campos:
        # Alteração de identidade, perfil ou status revoga sessões e links pendentes.
        conn.execute(text("UPDATE usuarios SET token_versao = token_versao + 1 WHERE id = :i"), {"i": usuario_id})
        conn.execute(text("UPDATE usuario_tokens_acesso SET usado_em = NOW() WHERE usuario_id = :i AND usado_em IS NULL"), {"i": usuario_id})
    depois = uma(conn.execute(text("SELECT id, nome, email, papel, ativo FROM usuarios WHERE id = :i"), {"i": usuario_id}))
    registrar(conn, sessao, acao="atualizar_usuario", entidade="usuario", entidade_id=usuario_id,
              antes=antes, depois=depois)
    return {"id": usuario_id, "papel": depois["papel"], "ativo": depois["ativo"]}
