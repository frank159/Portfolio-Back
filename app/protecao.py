"""Proteção do formulário público e do login: limite por IP, tamanho do corpo e captcha.

Roda como middleware, ANTES de o FastAPI ler o corpo da requisição. Assim um robô que manda um
formulário com 10 anexos de 30 MB é barrado sem que os arquivos sejam recebidos.
Camadas no envio do formulário (POST /public/leads):
  1. tamanho do corpo (Content-Length)   2. limite por IP   3. captcha (se configurado)
  e, dentro da rota: campo isca (honeypot) e limite por e-mail (veja routers/public.py).
"""
import logging

import httpx
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request

from .config import get_settings
from .limitador import ip_cliente, limitador

log = logging.getLogger("crm.protecao")

CAPTCHA_URLS = {
    "turnstile": "https://challenges.cloudflare.com/turnstile/v0/siteverify",
    "hcaptcha": "https://api.hcaptcha.com/siteverify",
    "recaptcha": "https://www.google.com/recaptcha/api/siteverify",
}
HEADER_CAPTCHA = "x-captcha-token"
METODOS_COM_CORPO = {"POST", "PUT", "PATCH"}


class CaptchaIndisponivel(Exception):
    """O serviço de captcha não respondeu."""


async def captcha_valido(provedor: str, segredo: str, token: str, ip: str) -> bool:
    try:
        async with httpx.AsyncClient(timeout=5.0) as http:
            r = await http.post(
                CAPTCHA_URLS[provedor], data={"secret": segredo, "response": token, "remoteip": ip}
            )
            r.raise_for_status()
            return bool(r.json().get("success"))
    except (httpx.HTTPError, ValueError) as e:
        raise CaptchaIndisponivel(str(e)) from e


def _regra(metodo: str, caminho: str, cfg) -> tuple[str, int, int] | None:
    """(nome do balde, limite, janela em segundos) ou None se a rota não é protegida aqui."""
    if metodo == "POST" and caminho in ("/auth/login", "/auth/senha", "/auth/esqueci-senha", "/auth/ativar", "/auth/redefinir-senha"):
        return "login", cfg.rl_login_por_minuto, 60
    if caminho.startswith("/public/"):
        if metodo == "POST" and caminho == "/public/leads":
            return "leads", cfg.rl_leads_por_hora, 3600
        return "public", cfg.rl_public_por_minuto, 60
    return None


def _recusar(status: int, mensagem: str, **headers) -> JSONResponse:
    return JSONResponse(status_code=status, content={"detail": mensagem}, headers=headers)


class ProtecaoMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        cfg = get_settings()
        caminho = request.url.path.rstrip("/") or "/"
        regra = None if request.method == "OPTIONS" else _regra(request.method, caminho, cfg)
        if regra is None:
            return await call_next(request)

        ip = ip_cliente(
            request.client.host if request.client else None,
            request.headers.get("x-forwarded-for"),
            cfg.proxy_saltos,
        )

        if caminho.startswith("/public/") and request.method in METODOS_COM_CORPO:
            try:
                tamanho = int(request.headers.get("content-length", "0"))
            except ValueError:
                return _recusar(400, "Content-Length inválido.")
            if tamanho > cfg.public_max_body_bytes:
                return _recusar(413, "Envio grande demais.")

        nome, limite, janela = regra
        permitido, espera = limitador.permitir(f"{nome}:{ip}", limite, janela)
        if not permitido:
            log.warning("Limite de requisições (%s) excedido por %s em %s", nome, ip, caminho)
            return _recusar(
                429, "Muitas requisições. Aguarde um pouco e tente de novo.", **{"Retry-After": str(espera)}
            )

        if request.method == "POST" and caminho == "/public/leads" and cfg.captcha_provedor != "none":
            token = request.headers.get(HEADER_CAPTCHA, "").strip()
            if not token or len(token) > 4096:
                return _recusar(400, "Confirme que você não é um robô e envie de novo.")
            try:
                ok = await captcha_valido(cfg.captcha_provedor, cfg.captcha_secret, token, ip)
            except CaptchaIndisponivel as e:
                # Falha fechada: sem conseguir validar, não deixa passar.
                log.error("Captcha indisponível: %s", e)
                return _recusar(503, "Não foi possível validar o captcha agora. Tente de novo em instantes.")
            if not ok:
                return _recusar(400, "Não foi possível validar o captcha. Recarregue a verificação e envie de novo.")

        return await call_next(request)
