# CRM Leads API

API REST em **Python (FastAPI + SQLAlchemy)** para o banco MySQL `crm_leads` (captação e rastreio de leads).
A integração usa a procedure `sp_registrar_lead`, os triggers legados de histórico de etapas/`fechado_em` e as views de métricas. O indicador `primeira_resposta_em` é mantido pela própria API ao incluir/excluir interações de saída que não sejam notas; não depende de trigger externo.

Documentação interativa (Swagger) gerada automaticamente: **`/docs`** e **`/redoc`**.

---

## 1. Como rodar

Requisitos: Python 3.10+ e o banco criado com o seu script SQL.

```bash
cd crm-api
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                                    # edite DATABASE_URL, ADMIN_API_KEY e JWT_SECRET
uvicorn app.main:app --reload
```

Abra http://localhost:8000/docs. Teste a conexão com `GET /saude`.

### Variáveis de ambiente (`.env`)

| Variável | Obrigatória | Descrição |
|---|---|---|
| `DATABASE_URL` | sim | `mysql+pymysql://usuario:senha@host:3306/crm_leads?charset=utf8mb4` |
| `ADMIN_API_KEY` | **sim** | Chave única do sistema (header `X-API-Key`). A API não sobe sem ela. |
| `JWT_SECRET` | **sim** | Segredo (mín. 32 caracteres) que assina os tokens de login. A API não sobe sem ele. |
| `JWT_EXPIRA_MINUTOS` | não | Validade do login. Padrão 480 (8 h). |
| `PERMITIR_API_KEY` | não | `false` (padrão). Se `true`, a chave assume o papel técnico `integracao`, sem permissões RBAC de negócio. Mantenha `false` em produção do painel. |
| `LOGIN_MAX_TENTATIVAS` / `LOGIN_BLOQUEIO_MINUTOS` | não | Falhas seguidas até bloquear a conta (5) e por quanto tempo (15 min). |
| `RL_LOGIN_POR_MINUTO` | não | Limite por IP no login. Padrão 10. |
| `RL_PUBLIC_POR_MINUTO` | não | Limite por IP em `/public/*`, exceto o envio do formulário. Padrão 60. |
| `RL_LEADS_POR_HORA` | não | Limite por IP no envio do formulário. Padrão 5. |
| `MAX_LEADS_POR_EMAIL_HORA` | não | Envios por e-mail na última hora. Padrão 3. |
| `PUBLIC_MAX_BODY_BYTES` | não | Corpo máximo de POST em `/public/*`. Padrão 100 MB. |
| `PROXY_SALTOS` | não | Quantos proxies de confiança ficam na frente da API (0 = nenhum). Veja a seção 8. |
| `CAPTCHA_PROVEDOR` / `CAPTCHA_SECRET` | não | `none` (padrão), `turnstile`, `hcaptcha` ou `recaptcha`, e a chave secreta do provedor. |
| `PUBLIC_API_KEY` | não | Se preenchida, `/public/*` passa a exigir `X-Public-Key`. |
| `CORS_ORIGINS` | não | Domínios permitidos, separados por vírgula. |
| `UPLOAD_DIR` | não | Pasta dos anexos (padrão `./uploads`). |
| `EXIGIR_CONSENTIMENTO` | não | `true` (padrão): o formulário público só aceita com o aceite LGPD. |
| `MAX_ARQUIVOS_POR_LEAD` | não | Padrão 10. |

---

## 2. Estrutura do projeto

```
app/
  main.py          # app, CORS, tratamento de erros, registro das rotas
  config.py        # variáveis de ambiente
  db.py            # engine e conexão por requisição (1 transação por request)
  security.py      # login (JWT), X-API-Key (legado), X-Public-Key, X-Usuario-Id
  senhas.py        # hash de senha (scrypt)
  tokens.py        # criação e leitura do JWT
  limitador.py     # limite de requisições por IP e descoberta do IP do cliente
  protecao.py      # middleware: limite por IP, tamanho do corpo e captcha em /public/* e no login
  cli.py           # criar usuário e definir senha pelo terminal
  schemas.py       # validação das entradas (Pydantic)
  services.py      # chamada da procedure, variável @usuario_id, validações de FK
  queries.py       # SELECT reaproveitado da listagem de leads
  files.py         # upload: valida extensão/tamanho, grava no disco
  utils.py         # paginação, UPDATE parcial, telefone, LIKE seguro
  routers/         # auth, public, leads, contatos, interacoes, arquivos,
                   # relatorios, investimentos, cadastros
migrations/        # SQL de evolução do banco (001_login_individual.sql e 002_rbac_convites_auditoria.sql)
tests/             # pytest
```

---

## 3. Autenticação

### Primeira vez: ativar o login individual

```bash
# 1) Colunas novas em `usuarios` (uma vez só)
mysql -u usuario -p crm_leads < migrations/001_login_individual.sql

# 2) Coloque JWT_SECRET no .env (gere com: python -c "import secrets; print(secrets.token_urlsafe(48))")

# 3) Crie a primeira pessoa com senha (ou defina a senha de quem já existe)
python -m app.cli criar-usuario voce@empresa.com --nome "Seu Nome"
python -m app.cli definir-senha voce@empresa.com
```

### Como o painel se identifica

| Header | Onde | Para quê |
|---|---|---|
| `Authorization: Bearer <token>` | todas as rotas do painel | **Login individual.** O token vem de `POST /auth/login`. O operador é o dono do token. |
| `X-API-Key` | somente se `PERMITIR_API_KEY=true` | Compatibilidade técnica legada. Assume o papel `integracao`, sem permissões RBAC sobre dados privados do CRM. Não usar para colaboradores nem para o dashboard. |
| `X-Public-Key` | `/public/*`, só se `PUBLIC_API_KEY` estiver definida | Chave do site |

Com login, `X-Usuario-Id` é **ignorado**: ninguém age em nome de outra pessoa.
`/public/*`, `/auth/login` e `/saude` não pedem token.

* O token (JWT, HS256) vale `JWT_EXPIRA_MINUTOS`. A cada requisição a API confere no banco se o usuário
  continua ativo e se a `token_versao` bate. Desativar a pessoa, trocar a senha, alterar e-mail/perfil ou chamar
  `POST /auth/encerrar-sessoes` derruba os tokens antigos na hora; links de ativação/recuperação pendentes também são invalidados nas alterações de identidade/acesso.
* Senhas ficam em `usuarios.senha_hash` (scrypt, com sal por usuário). Mínimo de 10 caracteres.
* Após `LOGIN_MAX_TENTATIVAS` senhas erradas seguidas, a conta fica bloqueada por `LOGIN_BLOQUEIO_MINUTOS`.
  A mensagem de erro é a mesma para e-mail inexistente, senha errada e usuário inativo.
* Quem ainda não definiu `senha_hash` não entra no painel nem pode ser selecionado como novo responsável. O seletor de responsáveis lista somente colaboradores ativos que já ativaram a conta.
* **Nunca coloque `ADMIN_API_KEY` em JavaScript de navegador.** O token de login também deve ficar fora do alcance do
  JavaScript: o dashboard de exemplo (`crm-dashboard`) o guarda em cookie `httpOnly` e fala com a API por um servidor intermediário.

### Perfis, permissões e inicialização

A autorização é aplicada pela API com papéis `admin`, `coordenador`, `marketing` e `atendente`. Alterar o menu do dashboard não concede nem revoga permissão: o backend valida cada endpoint e, para atendentes, também restringe os registros à carteira atribuída.

Após executar as migrações `001` e `002`, configure o primeiro administrador:

```bash
python -m app.cli bootstrap-admin admin@empresa.com
```

O comando solicita a senha sem mostrá-la no terminal e só funciona se a conta existir, estiver ativa e ainda não houver administrador ativo. `promover-admin` pode conceder o perfil a uma conta ativa que já tenha senha definida. A tabela de auditoria deve ter triggers ativos; a conta SQL da API deve possuir somente `SELECT` e `INSERT` nela.

Mantenha `PERMITIR_API_KEY=false` em produção. Mesmo que a chave legada seja habilitada, ela não herda papel de administrador. Configure SMTP e `APP_PUBLIC_URL` para ativação/recuperação; o envio atual usa `BackgroundTasks` em memória e ainda não tem fila persistente nem garantia de entrega.


---

## 4. Convenções

* **Paginação** (`page`, `per_page` ≤ 100) devolve:
  `{"items": [...], "total": 134, "page": 1, "per_page": 20, "pages": 7}`
* **Datas**: `YYYY-MM-DD` nos filtros; `YYYY-MM-DDTHH:MM:SS` nos campos de data e hora. Envie **sem fuso horário** (o MySQL grava `DATETIME` sem fuso).
* **Dinheiro**: número com até 2 casas decimais (`DECIMAL(12,2)`).
* **Atualização parcial** (`PATCH`): só os campos enviados mudam. Envie `null` para limpar (quando a coluna permite).
* **Códigos de erro**

| Código | Quando |
|---|---|
| 400 | Nada para atualizar; `X-Usuario-Id` inválido; captcha ausente ou inválido |
| 401 | Sem login, token inválido/expirado ou senha incorreta |
| 404 | Registro não encontrado |
| 409 | Duplicado (ex.: e-mail já existe) ou referência em uso |
| 413 / 415 / 422 | Arquivo ou envio grande demais / extensão não permitida / dados inválidos |
| 429 | Muitas requisições (limite por IP ou por e-mail) ou conta bloqueada. Veja o header `Retry-After` |
| 503 | Banco indisponível; serviço de captcha fora do ar |

Erros vêm como `{"detail": "mensagem"}`.

---

## 5. Referência dos endpoints

### 5.0 Autenticação

| Método | Rota | Descrição |
|---|---|---|
| POST | `/auth/login` | `{"email","senha"}` → `{"access_token","token_type":"bearer","expires_in":28800,"usuario":{...}}` |
| GET | `/auth/eu` | Quem está logado |
| POST | `/auth/senha` | `{"senha_atual","nova_senha"}`: troca a senha, derruba as outras sessões e devolve um token novo |
| POST | `/auth/encerrar-sessoes` | Sai de todos os dispositivos (204) |
| POST | `/auth/esqueci-senha` | Solicita e-mail de recuperação sem revelar existência da conta |
| POST | `/auth/ativar` | Consome convite de uso único e define senha inicial |
| POST | `/auth/redefinir-senha` | Consome link temporário e redefine senha |

### 5.1 Público (site)

| Método | Rota | Descrição |
|---|---|---|
| GET | `/public/opcoes` | Motivos e origens **ativos** para preencher os selects do formulário |
| POST | `/public/sessoes` | Inicia sessão de visitante (UTMs, referrer, página de entrada, dispositivo). Devolve `sessao_id` |
| POST | `/public/eventos` | Registra `pagina_vista`, `formulario_inicio`, `formulario_erro` ou `clique` |
| POST | `/public/leads` | Envia o formulário (**multipart/form-data**) com anexos opcionais |

**`POST /public/leads`**: campos do formulário

| Campo | Tipo | Obrigatório | Observação |
|---|---|---|---|
| `nome_completo` | texto | sim | 2–150 caracteres |
| `email` | e-mail | sim | Mesmo e-mail = mesmo contato |
| `telefone` | texto | sim | Aceita máscara; é gravado só com dígitos (e `+`) |
| `motivo_id` | inteiro | sim | Vem de `/public/opcoes` |
| `origem_id` | inteiro | sim | Vem de `/public/opcoes` |
| `descricao` | texto | não | |
| `consentimento` | booleano | sim* | *Obrigatório `true` se `EXIGIR_CONSENTIMENTO=true` |
| `sessao_id` | inteiro | não | Liga o lead à sessão (origem de tráfego). **Omita o campo** se não houver |
| `website` | texto | não | **Campo isca (honeypot).** Deixe escondido e vazio no site. Se vier preenchido, o envio é descartado em silêncio |
| `arquivos` | arquivo(s) | não | Repita o campo para vários. Extensões: pdf, doc, docx, txt, jpg, jpeg, png, tif, psd, ai, cdr. Até 30 MB cada |

Header opcional `X-Captcha-Token`: token do captcha. **Obrigatório** quando `CAPTCHA_PROVEDOR` está ativo.

Resposta `201`: `{"lead_id": 57, "mensagem": "..."}`

### 5.2 Leads

| Método | Rota | Descrição |
|---|---|---|
| GET | `/leads` | Lista com filtros e paginação |
| GET | `/leads/kanban` | Colunas por etapa, com total e soma de `valor_estimado` |
| POST | `/leads` | Cadastro manual (pelo painel) |
| GET | `/leads/{id}` | Detalhe: contato, arquivos, histórico de etapas, interações e origem de tráfego |
| PATCH | `/leads/{id}` | Edita `descricao`, `motivo_id`, `origem_id`, `responsavel_id`, `valor_estimado`, `valor_fechado`, `motivo_perda` |
| POST | `/leads/{id}/etapa` | Move de etapa |
| DELETE | `/leads/{id}` | Exclui lead (cascata: arquivos, interações, histórico) |

**Filtros de `GET /leads`**: `q` (nome/e-mail/telefone), `etapa_id`, `tipo_etapa` (`aberto|ganho|perdido`),
`responsavel_id`, `sem_responsavel`, `origem_id`, `motivo_id`, `sem_resposta` (abertos ainda não respondidos),
`de`, `ate`, `ordenar` (`criado_em|valor_estimado|nome|etapa`), `direcao` (`asc|desc`), `page`, `per_page`.

**`POST /leads/{id}/etapa`**: corpo `{"etapa_id": 5, "valor_fechado": 4500.00, "motivo_perda": null}`

Regras desta rota (fáceis de remover em `routers/leads.py` se não quiser):

* Para etapa do tipo **perdido**: exige `motivo_perda` (no corpo ou já gravado).
* Para etapa do tipo **ganho**: exige `valor_fechado` (no corpo ou já gravado), porque a receita nas views vem desse campo.
* O histórico e o `fechado_em` são preenchidos pelos **triggers**. Com login, o histórico registra quem moveu automaticamente (com a chave única, envie `X-Usuario-Id`).

### 5.3 Contatos

| Método | Rota | Descrição |
|---|---|---|
| GET | `/contatos` | Lista (busca `q`) com `total_leads` |
| GET | `/contatos/{id}` | Contato + todos os seus leads |
| PATCH | `/contatos/{id}` | Edita nome, e-mail, telefone (e-mail duplicado → 409) |
| DELETE | `/contatos/{id}` | **Eliminação LGPD**: remove contato, leads, arquivos (inclusive do disco), interações e histórico |

### 5.4 Interações e agenda

| Método | Rota | Descrição |
|---|---|---|
| GET | `/leads/{id}/interacoes` | Linha do tempo |
| POST | `/leads/{id}/interacoes` | Registra `email|telefone|whatsapp|reuniao|nota`, `direcao` (`entrada|saida`), `resumo`, `proximo_contato_em`; `ocorrido_em` retroativo é reservado ao admin e exige `justificativa_ocorrido_em` |
| DELETE | `/interacoes/{id}` | Exclui e recalcula `primeira_resposta_em` |
| GET | `/agenda?de=&ate=&responsavel_id=` | Follow-ups atrasados, de hoje e futuros derivados de leads **abertos** cuja **última** interação tem `proximo_contato_em`. Sem filtro de data, retorna todas as datas; inclui `responsavel_id` e `responsavel`. Atendente fica limitado à própria carteira. |

Ao registrar uma interação de **saída** que não seja `nota`, a API recalcula `primeira_resposta_em` como a menor data/hora de saída real da linha do tempo. Notas e entradas não contam. Ao excluir uma interação, o indicador é recalculado novamente. Saída significa que a equipe iniciou o contato; entrada significa que o lead procurou a equipe. Uma `nota` é um registro interno e não conta como primeira resposta.
Isso alimenta `aguardando_resposta` e `horas_ate_1a_resposta`. O endpoint de agenda também devolve `responsavel_id` para permitir a troca de responsável diretamente na tela de Atendimento.

### 5.5 Arquivos

| Método | Rota | Descrição |
|---|---|---|
| GET | `/leads/{id}/arquivos` | Lista metadados |
| POST | `/leads/{id}/arquivos` | Anexa (multipart, campo `arquivos`) |
| GET | `/arquivos/{id}/download` | Baixa o arquivo |
| DELETE | `/arquivos/{id}` | Remove registro e arquivo do disco |

### 5.6 Relatórios

| Rota | Fonte | Descrição |
|---|---|---|
| `/relatorios/resumo?de=&ate=` | consulta própria | KPIs do período (padrão: 30 dias): leads, em aberto, ganhos, perdidos, conversão, receita, pipeline estimado, aguardando resposta |
| `/relatorios/leads-por-mes?meses=12` | `vw_leads_por_mes` | Volume, conversão e receita por mês |
| `/relatorios/origens` | `vw_desempenho_origem` | Leads, ganhos, conversão e receita por origem |
| `/relatorios/motivos` | `vw_desempenho_motivo` | Leads e conversão por motivo |
| `/relatorios/funil` | `vw_funil` | Leads que já passaram por cada etapa |
| `/relatorios/atendimento` | `vw_atendimento` | Tempo até 1ª resposta e até fechar, por responsável |
| `/relatorios/conversao-formulario?de=&ate=` | `vw_conversao_formulario` | Sessões → iniciaram → enviaram, por dia e fonte |
| `/relatorios/custo-aquisicao?de=&ate=` | `vw_custo_aquisicao` | Investido, CPL e custo por cliente, por mês e origem |

### 5.7 Investimentos (base do CPL/CAC)

| Método | Rota | Descrição |
|---|---|---|
| GET | `/investimentos` | Filtros `origem_id`, `de`, `ate` |
| PUT | `/investimentos` | Upsert `{"origem_id":1,"mes":"2026-11-15","valor":1500}`; o mês é normalizado para o dia 1 |
| DELETE | `/investimentos/{origem_id}/{YYYY-MM-01}` | Exclui |

### 5.8 Auditoria

| Método | Rota | Descrição |
|---|---|---|
| GET | `/auditoria` | Consulta filtrada de alterações, transferências, exclusões e ações sensíveis; admin/coordenador |

### 5.9 Cadastros de apoio

| Método | Rota | Descrição |
|---|---|---|
| GET / POST | `/motivos-contato` | Lista (`somente_ativos`) / cria |
| PATCH | `/motivos-contato/{id}` | Renomeia, ativa ou desativa |
| GET / POST | `/origens` | Idem |
| PATCH | `/origens/{id}` | Idem |
| GET | `/etapas` | Etapas do funil em ordem |
| GET / POST | `/usuarios` | Lista / cria responsáveis |
| PATCH | `/usuarios/{id}` | Edita ou desativa |

Não há `DELETE` em motivos e origens: leads referenciam essas linhas. Desative com `{"ativo": false}`.
As **etapas** são só leitura, porque o `id` não é auto incremento e as views dependem do `tipo`. Altere-as por SQL.

---

## 6. Exemplos

```bash
# Login: guarda o token
TOKEN=$(curl -s -X POST http://localhost:8000/auth/login -H "Content-Type: application/json" \
  -d '{"email":"voce@empresa.com","senha":"sua-senha"}' | python -c "import sys,json; print(json.load(sys.stdin)['access_token'])")

# Painel: leads abertos sem resposta, mais novos primeiro
curl -H "Authorization: Bearer $TOKEN" \
  "http://localhost:8000/leads?tipo_etapa=aberto&sem_resposta=true&per_page=10"

# Registrar uma ligação e agendar o próximo contato (como usuário 2)
curl -X POST http://localhost:8000/leads/57/interacoes \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"tipo":"telefone","direcao":"saida","resumo":"Pediu orçamento","proximo_contato_em":"2026-12-03T10:00:00"}'

# Marcar como ganho
curl -X POST http://localhost:8000/leads/57/etapa \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"etapa_id":5,"valor_fechado":4500}'
```

### Integração com o site (rastreio + formulário)

```js
// 1) Na primeira visita: cria a sessão com as UTMs
const p = new URLSearchParams(location.search);
const uuid = localStorage.visitante ??= crypto.randomUUID();
const { sessao_id } = await (await fetch(`${API}/public/sessoes`, {
  method: "POST", headers: { "Content-Type": "application/json" },
  body: JSON.stringify({
    visitante_uuid: uuid,
    utm_source: p.get("utm_source"), utm_medium: p.get("utm_medium"),
    utm_campaign: p.get("utm_campaign"), utm_term: p.get("utm_term"),
    utm_content: p.get("utm_content"),
    referrer: document.referrer || null, pagina_entrada: location.href,
    dispositivo: /Mobi/i.test(navigator.userAgent) ? "mobile" : "desktop",
  }),
})).json();

// 2) Quando o visitante começa a preencher
fetch(`${API}/public/eventos`, { method: "POST", headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ sessao_id, tipo: "formulario_inicio" }) });

// 3) No envio: FormData (não defina Content-Type; o navegador cuida do multipart)
const fd = new FormData(formEl);       // inputs com name igual aos campos da seção 5.1
fd.append("sessao_id", sessao_id);
// Se o captcha estiver ligado (CAPTCHA_PROVEDOR): o token vem do widget, no header X-Captcha-Token.
// O widget gera um token por envio: depois de um erro, reinicie-o (ex.: turnstile.reset()).
// Inclua no formulário o campo isca <input name="website" tabindex="-1" autocomplete="off"> escondido por CSS.
await fetch(`${API}/public/leads`, { method: "POST", body: fd, headers: { "X-Captcha-Token": captchaToken } });
```

---

## 7. O que vem do banco

| Ação na API | O que o banco faz |
|---|---|
| `POST /public/leads`, `POST /leads` | `sp_registrar_lead`: reaproveita o contato pelo e-mail, cria o lead, grava o evento `formulario_envio`; `trg_lead_criado` abre o histórico |
| `POST /leads/{id}/etapa` | `trg_lead_fechamento` ajusta `fechado_em`; `trg_lead_historico` grava a mudança, com `@usuario_id` |
| `POST/DELETE /leads/{id}/interacoes` | A própria API recalcula `primeira_resposta_em` a partir da linha do tempo; não depende de trigger externo para esse indicador |
| `GET /relatorios/*` | Views `vw_*` |

A API sempre redefine `@usuario_id` antes de mover uma etapa (até como `NULL`), porque o pool reaproveita conexões e
a variável de sessão de uma requisição anterior poderia atribuir a mudança ao usuário errado.

---

## 8. Segurança e produção

### Proteção do formulário público e do login

Camadas, da mais barata para a mais cara (tudo em `app/protecao.py`, **antes** de a API ler o corpo ou os anexos):

| Camada | Onde | Padrão |
|---|---|---|
| Tamanho do corpo | `POST /public/*` | 100 MB (`PUBLIC_MAX_BODY_BYTES`) |
| Limite por IP | `POST /public/leads` | 5 por hora (`RL_LEADS_POR_HORA`) |
| Limite por IP | demais `/public/*` | 60 por minuto (`RL_PUBLIC_POR_MINUTO`) |
| Limite por IP | `/auth/login` e `/auth/senha` | 10 por minuto (`RL_LOGIN_POR_MINUTO`) |
| Captcha | `POST /public/leads` | desligado até você definir `CAPTCHA_PROVEDOR` |
| Campo isca (`website`) | `POST /public/leads` | sempre ligado; envio descartado em silêncio |
| Limite por e-mail | `POST /public/leads` | 3 por hora (`MAX_LEADS_POR_EMAIL_HORA`), contado no banco |

Pontos de atenção:

* **O captcha só protege depois de configurado.** Crie o widget (Cloudflare Turnstile é gratuito), ponha a chave
  secreta em `CAPTCHA_SECRET` e envie o token do widget em `X-Captcha-Token`. Se o serviço do captcha cair, o envio é
  recusado (falha fechada).
* **`PROXY_SALTOS`**: atrás de nginx, Cloudflare ou do servidor do dashboard, a API só enxerga o IP do proxy. Com
  `PROXY_SALTOS=0` todo mundo parece ser um único IP e o limite vira global. Com `PROXY_SALTOS=1` a API usa o último IP de
  `X-Forwarded-For`. Só ligue se a API **não for alcançável sem passar pelo proxy**; senão um cliente forja o header e
  escapa do limite.
* O limite por IP é **em memória, por processo**. Com `--workers N` o limite efetivo é N vezes maior. Para
  produção maior, repita o limite no proxy (nginx `limit_req`) ou troque `app/limitador.py` por Redis.
* A checagem de tamanho usa `Content-Length`. Limite também no proxy (nginx: `client_max_body_size`), que
  cobre envios sem esse header.
* O limite por IP também protege contra tentativa de senha em massa; a trava por conta (5 falhas = 15 min) cobre quem
  troca de IP. O lado ruim: alguém que digite o e-mail de um colega várias vezes consegue bloqueá-lo por 15 minutos.

### Geral

* Rode atrás de HTTPS (nginx, Caddy ou o proxy da plataforma).
* Em produção, use `PERMITIR_API_KEY=false` assim que nada mais depender da chave única.
* Restrinja `CORS_ORIGINS` ao seu domínio. Se o dashboard usa servidor intermediário, o navegador nem chama a API: o CORS vale só para o site público.
* Os anexos **não passam por antivírus** e o `mime_type` vem do cliente. Os arquivos são salvos com nome aleatório, fora de qualquer pasta pública, e só saem por `/arquivos/{id}/download` com login. Se for expô-los a mais gente, adicione varredura.
* `DELETE /contatos/{id}` apaga dados pessoais de forma definitiva e em cascata. A auditoria guarda apenas metadados mínimos da eliminação; mantenha política própria de retenção/expurgo também para **backups**.
* Com mais de um servidor, `UPLOAD_DIR` precisa ser um volume compartilhado ou trocado por S3/similar (ajuste `app/files.py`).

## 9. Limitações operacionais conhecidas

* A agenda ainda é derivada da última interação; uma interação posterior sem `proximo_contato_em` substitui a referência anterior. Criar tabela própria de follow-ups é prioridade.
* Convites/recuperação enviam e-mail via `BackgroundTasks`; não há outbox persistente, retry ou estado de entrega.
* Upload valida extensão, tamanho e assinatura básica; não substitui antivírus/sandbox. Os arquivos ficam em `UPLOAD_DIR`, que precisa de volume persistente e backup.
* O limitador de requisições é em memória por processo; para múltiplas instâncias, usar Redis ou rate limit do gateway.
* `DATETIME` não tem fuso. Padronizar `UTC` ou `America/Sao_Paulo` entre banco, API e interface.
* Algumas views de relatórios não recebem intervalo de datas; validar as métricas antes de usá-las para remuneração/decisões.
* O sistema é de uma organização por instalação. Não compartilhar entre empresas sem `organization_id` e isolamento tenant-aware.

A matriz RBAC, convite/ativação, recuperação de senha e trilha de auditoria já estão implementados no código, mas só entram em vigor após as migrações e testes no banco real.
