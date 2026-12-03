"""Matriz de autorização central do CRM (RBAC + permissões de recurso)."""
from fastapi import Depends, HTTPException, status

from .security import Sessao, autenticar

# Princípio: menor privilégio. Exclusões e administração de equipe ficam com admin.
PERMISSOES_POR_PAPEL: dict[str, set[str]] = {
    "admin": {"*"},
    "coordenador": {
        "leads:read_all", "leads:create", "leads:update_all", "leads:assign", "leads:move_all",
        "contacts:read_all", "contacts:update_all",
        "interactions:read_all", "interactions:create_all",
        "files:read_all", "files:upload_all",
        "agenda:read_all", "reports:read", "users:list", "users:responsibles",
        "catalogs:read", "catalogs:manage", "origins:read", "origins:manage", "audit:read",
    },
    "marketing": {
        "reports:read", "marketing:read", "marketing:write", "origins:read", "catalogs:read",
        "users:responsibles",
    },
    "atendente": {
        "leads:read_assigned", "leads:create", "leads:update_assigned", "leads:move_assigned",
        "contacts:read_assigned", "contacts:update_assigned", "interactions:read_assigned", "interactions:create_assigned",
        "files:read_assigned", "files:upload_assigned", "agenda:read_assigned",
        "catalogs:read", "users:responsibles",
    },
}


def possui(sessao: Sessao, permissao: str) -> bool:
    concedidas = PERMISSOES_POR_PAPEL.get(sessao.papel, set())
    return "*" in concedidas or permissao in concedidas


def exigir_permissao(permissao: str):
    """Dependency FastAPI: autentica e valida a permissão no servidor."""
    def verificar(sessao: Sessao = Depends(autenticar)) -> Sessao:
        if not possui(sessao, permissao):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Seu perfil não tem permissão para executar esta operação.",
            )
        return sessao
    return verificar


def exigir_uma_das(*permissoes: str):
    """Dependency para endpoints de leitura compartilhados por mais de um perfil."""
    def verificar(sessao: Sessao = Depends(autenticar)) -> Sessao:
        if not any(possui(sessao, p) for p in permissoes):
            raise HTTPException(status_code=403, detail="Seu perfil não tem permissão para executar esta operação.")
        return sessao
    return verificar


def exigir_acesso_lead(sessao: Sessao, responsavel_id: int | None) -> None:
    """Limite por registro para atendentes; coordenadores/admins podem ver a carteira toda."""
    if sessao.papel == "atendente" and responsavel_id != sessao.usuario_id:
        raise HTTPException(status_code=404, detail="Lead não encontrado.")
