"""Envio de convites e links de recuperação por SMTP configurado no ambiente."""
import logging
import smtplib
from email.message import EmailMessage

from .config import get_settings

log = logging.getLogger("crm.email")


def smtp_configurado() -> bool:
    cfg = get_settings()
    return bool(cfg.smtp_host and cfg.smtp_from and cfg.smtp_user and cfg.smtp_password)


def enviar_link_acesso(email: str, nome: str, url: str, finalidade: str) -> None:
    """Executado por BackgroundTasks. O token bruto existe apenas no link enviado ao destinatário."""
    cfg = get_settings()
    if not smtp_configurado():
        log.error("SMTP não configurado; link de acesso não enviado para %s", email)
        return

    ativacao = finalidade == "ativacao"
    assunto = "Ative seu acesso ao CRM" if ativacao else "Redefinição de senha do CRM"
    acao = "criar sua senha e ativar o acesso" if ativacao else "definir uma nova senha"
    validade = "24 horas" if ativacao else "1 hora"
    msg = EmailMessage()
    msg["Subject"] = assunto
    msg["From"] = cfg.smtp_from
    msg["To"] = email
    msg.set_content(
        f"Olá, {nome}.\n\nFoi solicitado um link para {acao}.\n"
        f"Use o link abaixo (válido por {validade}):\n\n{url}\n\n"
        "Se você não esperava esta mensagem, ignore o e-mail e avise o administrador.\n"
        "Por segurança, não encaminhe este link a outras pessoas."
    )
    try:
        with smtplib.SMTP(cfg.smtp_host, cfg.smtp_port, timeout=15) as smtp:
            if cfg.smtp_starttls:
                smtp.starttls()
            smtp.login(cfg.smtp_user, cfg.smtp_password)
            smtp.send_message(msg)
    except Exception:
        log.exception("Falha ao enviar e-mail transacional para %s", email)


def enviar_email_teste(destinatario: str) -> None:
    """Envia mensagem simples para validar host, porta, autenticação e remetente SMTP."""
    cfg = get_settings()
    if not smtp_configurado():
        raise RuntimeError("SMTP incompleto. Configure SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASSWORD e SMTP_FROM no .env.")

    msg = EmailMessage()
    msg["Subject"] = "Teste de configuração SMTP — Guará CRM"
    msg["From"] = cfg.smtp_from
    msg["To"] = destinatario
    msg.set_content(
        "Este é um e-mail de teste do Guará CRM.\n\n"
        "Se você recebeu esta mensagem, a conexão SMTP e a autenticação foram concluídas.\n"
    )
    with smtplib.SMTP(cfg.smtp_host, cfg.smtp_port, timeout=15) as smtp:
        if cfg.smtp_starttls:
            smtp.starttls()
        smtp.login(cfg.smtp_user, cfg.smtp_password)
        smtp.send_message(msg)
