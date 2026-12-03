-- Login individual: colunas de senha e controle de sessão/bloqueio em `usuarios`.
-- Requer MySQL 8.0.16+. Rode UMA vez (o MySQL não tem ADD COLUMN IF NOT EXISTS).
--   mysql -u usuario -p crm_leads < migrations/001_login_individual.sql

ALTER TABLE usuarios
  ADD COLUMN senha_hash       VARCHAR(255)      NULL                 COMMENT 'scrypt (formato próprio da API); NULL = sem acesso ao painel' AFTER email,
  ADD COLUMN token_versao     INT UNSIGNED      NOT NULL DEFAULT 0   COMMENT 'Sobe ao trocar a senha ou encerrar sessões; invalida os JWT antigos',
  ADD COLUMN tentativas_login TINYINT UNSIGNED  NOT NULL DEFAULT 0   COMMENT 'Falhas seguidas de login',
  ADD COLUMN bloqueado_ate    DATETIME          NULL                 COMMENT 'Login bloqueado até este momento (após muitas falhas)',
  ADD COLUMN ultimo_login_em  DATETIME          NULL;

-- Para desfazer:
-- ALTER TABLE usuarios DROP COLUMN senha_hash, DROP COLUMN token_versao,
--   DROP COLUMN tentativas_login, DROP COLUMN bloqueado_ate, DROP COLUMN ultimo_login_em;
