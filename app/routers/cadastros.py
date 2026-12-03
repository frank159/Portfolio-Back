"""Tabelas de apoio: motivos de contato, origens, etapas do funil e usuários."""
from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.engine import Connection

from ..db import get_conn
from ..schemas import CadastroAtualizar, CadastroIn, UsuarioAtualizar, UsuarioIn
from ..security import exigir_login
from ..utils import atualizar, todas

TAG = "Cadastros de apoio"
admin = [Depends(exigir_login)]


def _crud_simples(tabela: str, prefixo: str, rotulo: str) -> APIRouter:
    """Mesmo CRUD para `motivos_contato` e `origens`. Sem DELETE: leads referenciam essas
    linhas, então o caminho correto é desativar (`ativo = false`)."""
    r = APIRouter(prefix=prefixo, tags=[TAG], dependencies=admin)

    @r.get("", summary=f"Listar {rotulo}")
    def listar(somente_ativos: bool = False, conn: Connection = Depends(get_conn)):
        filtro = "WHERE ativo = TRUE" if somente_ativos else ""
        return todas(conn.execute(text(f"SELECT id, nome, ativo FROM {tabela} {filtro} ORDER BY nome")))

    @r.post("", status_code=201, summary=f"Criar {rotulo[:-1] if rotulo.endswith('s') else rotulo}")
    def criar(dados: CadastroIn, conn: Connection = Depends(get_conn)):
        res = conn.execute(text(f"INSERT INTO {tabela} (nome, ativo) VALUES (:nome, :ativo)"), dados.model_dump())
        return {"id": res.lastrowid}

    @r.patch("/{item_id}", summary="Renomear / ativar / desativar")
    def editar(item_id: int, dados: CadastroAtualizar, conn: Connection = Depends(get_conn)):
        atualizar(conn, tabela, item_id, dados.model_dump(exclude_unset=True))
        return {"id": item_id}

    return r


motivos = _crud_simples("motivos_contato", "/motivos-contato", "motivos de contato")
origens = _crud_simples("origens", "/origens", "origens (como nos conheceu)")

etapas = APIRouter(prefix="/etapas", tags=[TAG], dependencies=admin)


@etapas.get("", summary="Etapas do funil (em ordem)")
def listar_etapas(conn: Connection = Depends(get_conn)):
    return todas(conn.execute(text("SELECT id, nome, ordem, tipo FROM etapas_funil ORDER BY ordem")))


usuarios = APIRouter(prefix="/usuarios", tags=[TAG], dependencies=admin)


@usuarios.get("", summary="Listar usuários / responsáveis")
def listar_usuarios(somente_ativos: bool = False, conn: Connection = Depends(get_conn)):
    filtro = "WHERE ativo = TRUE" if somente_ativos else ""
    return todas(conn.execute(text(f"SELECT id, nome, email, ativo, criado_em FROM usuarios {filtro} ORDER BY nome")))


@usuarios.post("", status_code=201, summary="Criar usuário")
def criar_usuario(dados: UsuarioIn, conn: Connection = Depends(get_conn)):
    p = {**dados.model_dump(), "email": dados.email.lower()}
    res = conn.execute(text("INSERT INTO usuarios (nome, email, ativo) VALUES (:nome, :email, :ativo)"), p)
    return {"id": res.lastrowid}


@usuarios.patch("/{usuario_id}", summary="Atualizar / desativar usuário")
def editar_usuario(usuario_id: int, dados: UsuarioAtualizar, conn: Connection = Depends(get_conn)):
    campos = dados.model_dump(exclude_unset=True)
    if campos.get("email"):
        campos["email"] = campos["email"].lower()
    atualizar(conn, "usuarios", usuario_id, campos)
    return {"id": usuario_id}
