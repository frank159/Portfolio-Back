from functools import lru_cache
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "mysql+pymysql://root:senha@localhost:3306/crm_leads?charset=utf8mb4"
    admin_api_key: str                      # obrigatória: a API não sobe sem ela
    public_api_key: str | None = None       # opcional: protege /public/*
    cors_origins: str = "http://localhost:3000"
    upload_dir: str = "./uploads"
    exigir_consentimento: bool = True       # formulário público exige aceite LGPD
    max_arquivos_por_lead: int = 10
    max_upload_bytes: int = 31_457_280      # 30 MB, igual ao CHECK da tabela `arquivos`

    # ---- Login individual (JWT) ----
    jwt_secret: str = Field(min_length=32)  # obrigatória; gere com secrets.token_urlsafe(48)
    jwt_expira_minutos: int = Field(480, ge=5, le=60 * 24 * 7)   # 8 h = um dia de trabalho
    permitir_api_key: bool = False          # modo legado deve permanecer desligado em produção
    login_max_tentativas: int = Field(5, ge=1)      # falhas seguidas até bloquear a conta
    login_bloqueio_minutos: int = Field(15, ge=1)

    # ---- Convites e recuperação de senha ----
    app_public_url: str = "http://localhost:3000"
    smtp_host: str | None = None
    smtp_port: int = Field(587, ge=1, le=65535)
    smtp_user: str | None = None
    smtp_password: str | None = None
    smtp_from: str | None = None
    smtp_starttls: bool = True
    convite_expira_horas: int = Field(24, ge=1, le=168)
    redefinicao_expira_minutos: int = Field(60, ge=5, le=240)

    # ---- Proteção do formulário público e do login ----
    rl_login_por_minuto: int = Field(10, ge=1)      # por IP: /auth/login e /auth/senha
    rl_public_por_minuto: int = Field(60, ge=1)     # por IP: /public/* (menos o envio do formulário)
    rl_leads_por_hora: int = Field(5, ge=1)         # por IP: POST /public/leads
    max_leads_por_email_hora: int = Field(3, ge=1)  # por e-mail, contado no banco
    public_max_body_bytes: int = 104_857_600        # 100 MB: corpo máximo de POST em /public/*
    proxy_saltos: int = Field(0, ge=0)              # proxies de confiança na frente da API (0 = nenhum)

    captcha_provedor: Literal["none", "turnstile", "hcaptcha", "recaptcha"] = "none"
    captcha_secret: str | None = None

    @model_validator(mode="after")
    def _captcha_precisa_de_segredo(self):
        if self.captcha_provedor != "none" and not self.captcha_secret:
            raise ValueError("CAPTCHA_SECRET é obrigatória quando CAPTCHA_PROVEDOR está ativo.")
        return self

    @property
    def origens_cors(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
