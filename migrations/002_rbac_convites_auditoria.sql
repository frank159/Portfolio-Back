-- RBAC, ativação/recuperação segura de acesso e auditoria do CRM.
-- MySQL 8.0.16+. Fazer backup antes de aplicar. Executar UMA vez após 001_login_individual.sql.

ALTER TABLE usuarios
  ADD COLUMN papel VARCHAR(32) NOT NULL DEFAULT 'atendente'
    COMMENT 'admin | coordenador | marketing | atendente';

ALTER TABLE usuarios
  ADD CONSTRAINT chk_usuarios_papel
    CHECK (papel IN ('admin', 'coordenador', 'marketing', 'atendente'));

-- O primeiro administrador deve ser promovido explicitamente após a migração.
-- Substitua o e-mail pela conta administrativa real da implantação:
-- UPDATE usuarios SET papel = 'admin' WHERE email = 'admin@empresa.com';

CREATE TABLE usuario_tokens_acesso (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  usuario_id BIGINT UNSIGNED NOT NULL,
  finalidade VARCHAR(20) NOT NULL COMMENT 'ativacao | redefinicao',
  token_hash CHAR(64) NOT NULL,
  expira_em DATETIME NOT NULL,
  usado_em DATETIME NULL,
  criado_por BIGINT UNSIGNED NULL,
  criado_em DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uq_usuario_token_hash (token_hash),
  KEY ix_usuario_finalidade_expira (usuario_id, finalidade, expira_em),
  -- Sem FK nesta migração: o CRM legado não padroniza o tipo de usuarios.id entre instalações.
  -- A integridade é validada pela API; usuários são desativados, não apagados fisicamente.
  CONSTRAINT ck_token_finalidade CHECK (finalidade IN ('ativacao', 'redefinicao'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE auditoria_crm (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  ator_id BIGINT UNSIGNED NULL,
  ator_nome VARCHAR(150) NOT NULL,
  ator_papel VARCHAR(32) NOT NULL,
  acao VARCHAR(60) NOT NULL,
  entidade VARCHAR(60) NOT NULL,
  entidade_id VARCHAR(80) NULL,
  antes_json LONGTEXT NULL,
  depois_json LONGTEXT NULL,
  justificativa VARCHAR(500) NULL,
  criado_em DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  KEY ix_auditoria_criado (criado_em, id),
  KEY ix_auditoria_entidade (entidade, entidade_id, id),
  KEY ix_auditoria_ator (ator_id, id)
  -- Sem FK intencional: a trilha precisa sobreviver à remoção futura de contas desativadas.
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Proteção operacional: o administrador inicial é uma ação manual e obrigatória.
-- Não conceda esse papel a mais de uma pessoa sem política interna aprovada.

-- Defesa adicional: a conta de execução não deve poder editar/remover eventos da trilha.
-- Também mantenha o usuário SQL da aplicação sem privilégios UPDATE/DELETE/ALTER/DROP
-- sobre auditoria_crm; migrations devem ser executadas com uma conta administrativa separada.
DELIMITER //
CREATE TRIGGER trg_auditoria_crm_bloquear_update
BEFORE UPDATE ON auditoria_crm
FOR EACH ROW
BEGIN
  SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'A trilha de auditoria é somente de acréscimo.';
END//

CREATE TRIGGER trg_auditoria_crm_bloquear_delete
BEFORE DELETE ON auditoria_crm
FOR EACH ROW
BEGIN
  SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'A trilha de auditoria é somente de acréscimo.';
END//
DELIMITER ;
