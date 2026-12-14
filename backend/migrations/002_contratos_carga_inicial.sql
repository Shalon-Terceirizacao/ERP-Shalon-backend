-- SUPERSEDED: nunca aplicada. Substituída por 003_contratos_remodelagem.sql.
-- Mantida apenas como histórico da análise. NÃO EXECUTAR.
-- Reestruturação de contratos/clientes para receber o CARGA_INICIAL_contratos_retrato.json
-- (93 contratos, 67 órgãos, 58 CNPJs, 449 itens, 234 funções).
-- Não carrega dados: só prepara o schema. A carga é feita por script à parte.
BEGIN;
SET LOCAL lock_timeout = '3s';
SET LOCAL statement_timeout = '30s';

-- ---------------------------------------------------------------------------
-- 1. BLOQUEADOR: numero_contrato não é único.
--    8 números se repetem entre órgãos diferentes (010/2024 aparece em 3).
--    A chave natural é (órgão, número).
-- ---------------------------------------------------------------------------
ALTER TABLE public.contratos DROP CONSTRAINT IF EXISTS contratos_numero_contrato_key;

-- ---------------------------------------------------------------------------
-- 2. Tabelas de apoio (vocabulários fechados vindos do JSON)
-- ---------------------------------------------------------------------------
CREATE TABLE public.leis (
    lei_id            SMALLINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    codigo            VARCHAR(15) NOT NULL UNIQUE,   -- '8.666/93', '14.133/21', 'PRIVADO'
    nome              VARCHAR(60) NOT NULL,
    prazo_meses       SMALLINT,                      -- nulo em contrato privado
    excepcional_meses SMALLINT NOT NULL DEFAULT 0
);

CREATE TABLE public.sindicatos (
    sindicato_id SMALLINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    nome         VARCHAR(40) NOT NULL UNIQUE,
    data_base    SMALLINT,                           -- mês da data-base; nulo em 'SEM CCT'
    CONSTRAINT chk_data_base CHECK (data_base IS NULL OR data_base BETWEEN 1 AND 12)
);

-- ---------------------------------------------------------------------------
-- 3. ÓRGÃOS: nível novo entre cliente e contrato.
--    clientes.cnpj é UNIQUE, mas 67 órgãos dividem 58 CNPJs — a Prefeitura do
--    Recife sozinha tem 7 secretarias no CNPJ 10.565.000/0001-92. Sem este
--    nível, ou o unique de CNPJ cai, ou 9 órgãos ficam de fora.
--    cliente = quem é faturado (CNPJ/Omie); órgão = quem demanda o contrato.
-- ---------------------------------------------------------------------------
CREATE TABLE public.orgaos (
    orgao_id   INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    cliente_id UUID NOT NULL REFERENCES public.clientes(cliente_id) ON DELETE RESTRICT,
    nome       VARCHAR(150) NOT NULL,
    esfera     VARCHAR(10) NOT NULL,
    uf         CHAR(2) NOT NULL,
    cidade     VARCHAR(60) NOT NULL,
    ativo      BOOLEAN NOT NULL DEFAULT TRUE,
    CONSTRAINT uq_orgao_cliente_nome UNIQUE (cliente_id, nome),
    CONSTRAINT chk_orgao_esfera CHECK (esfera IN ('FEDERAL', 'ESTADUAL', 'MUNICIPAL', 'PRIVADO'))
);
CREATE INDEX idx_orgaos_cliente ON public.orgaos (cliente_id);

-- ---------------------------------------------------------------------------
-- 4. CLIENTES
--    4.1 Campos que o JSON traz e a tabela não tem.
--        `esfera` é coluna nova e NÃO substitui `ambito`: hoje `ambito` guarda
--        o ente mantenedor ('Governo de Pernambuco', 'Prefeitura de Caruaru'),
--        que é outra informação.
-- ---------------------------------------------------------------------------
ALTER TABLE public.clientes
    ADD COLUMN IF NOT EXISTS uf     CHAR(2),
    ADD COLUMN IF NOT EXISTS cidade VARCHAR(60),
    ADD COLUMN IF NOT EXISTS esfera VARCHAR(10);

ALTER TABLE public.clientes
    ADD CONSTRAINT chk_cliente_esfera
    CHECK (esfera IS NULL OR esfera IN ('FEDERAL', 'ESTADUAL', 'MUNICIPAL', 'PRIVADO'));

--    4.2 NOT NULL que impede cadastrar os 14 órgãos novos.
--        ta_inicio/ta_fim são vigência de termo aditivo — conceito de CONTRATO,
--        não de cliente (contratos já tem ta_vigente_inicio/ta_vigente_termino).
--        Liberados aqui; a remoção fica para depois de migrar o que existe.
ALTER TABLE public.clientes
    ALTER COLUMN ta_inicio DROP NOT NULL,
    ALTER COLUMN ta_fim    DROP NOT NULL,
    ALTER COLUMN endereco  DROP NOT NULL,
    ALTER COLUMN ambito    DROP NOT NULL;

-- ---------------------------------------------------------------------------
-- 5. CONTRATOS: colunas que o JSON traz e não têm destino hoje
-- ---------------------------------------------------------------------------
ALTER TABLE public.contratos
    ADD COLUMN IF NOT EXISTS orgao_id             INTEGER REFERENCES public.orgaos(orgao_id),
    ADD COLUMN IF NOT EXISTS lei_id               SMALLINT REFERENCES public.leis(lei_id),
    ADD COLUMN IF NOT EXISTS sindicato_id         SMALLINT REFERENCES public.sindicatos(sindicato_id),
    ADD COLUMN IF NOT EXISTS contrato_analit      VARCHAR(80),    -- observado: 57
    ADD COLUMN IF NOT EXISTS processo_licitatorio VARCHAR(150),   -- observado: 118
    ADD COLUMN IF NOT EXISTS cidade_servico       VARCHAR(60),    -- observado: 23
    ADD COLUMN IF NOT EXISTS endereco_servico     VARCHAR(150),   -- observado: 98
    ADD COLUMN IF NOT EXISTS limite_vigencia      DATE,           -- teto legal de prorrogação
    ADD COLUMN IF NOT EXISTS cct_faturada         VARCHAR(15),    -- '2024/2026' existe
    ADD COLUMN IF NOT EXISTS situacao_manual      VARCHAR(20),
    ADD COLUMN IF NOT EXISTS observacao_vigencia  TEXT,
    ADD COLUMN IF NOT EXISTS observacoes          TEXT,
    ADD COLUMN IF NOT EXISTS origem_carga         VARCHAR(80);    -- 'planilha, aba Geral, linha 5'

ALTER TABLE public.contratos
    ADD CONSTRAINT chk_situacao_manual
    CHECK (situacao_manual IS NULL
           OR situacao_manual IN ('EM RENOVAÇÃO', 'RENOVADO', 'EM FINALIZAÇÃO'));

-- Chave natural. Parcial porque os registros antigos ficam sem órgão.
CREATE UNIQUE INDEX uq_contrato_orgao_numero
    ON public.contratos (orgao_id, numero_contrato)
    WHERE orgao_id IS NOT NULL;

CREATE INDEX idx_contratos_orgao ON public.contratos (orgao_id);

-- Vigência coerente. NÃO inclui limite_vigencia >= ta_vigente_termino: o
-- contrato 092/2022 (Cabo de Santo Agostinho) viola isso na origem
-- (período até 2027-11-01, limite 2027-10-25) e precisa ser conferido antes.
ALTER TABLE public.contratos
    ADD CONSTRAINT chk_contrato_vigencia
    CHECK (
        (ta_vigente_inicio IS NULL OR data_inicio IS NULL OR ta_vigente_inicio >= data_inicio)
        AND (ta_vigente_inicio IS NULL OR ta_vigente_termino IS NULL
             OR ta_vigente_termino >= ta_vigente_inicio)
    ) NOT VALID;
-- NOT VALID: os 6 contratos de teste hoje na tabela ("asdasd", "Teste") violam
-- a regra. Vale para linhas novas desde já. Depois de limpá-los, rodar:
--   ALTER TABLE public.contratos VALIDATE CONSTRAINT chk_contrato_vigencia;

-- ---------------------------------------------------------------------------
-- 6. REPACTUAÇÕES (279 no JSON, uma por contrato+ano de CCT)
-- ---------------------------------------------------------------------------
CREATE TABLE public.repactuacoes (
    repactuacao_id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    contrato_id    UUID NOT NULL REFERENCES public.contratos(contrato_id) ON DELETE CASCADE,
    ano_cct        SMALLINT NOT NULL,
    status         VARCHAR(30) NOT NULL,
    data_protocolo DATE,
    observacao     TEXT,
    CONSTRAINT uq_repactuacao_contrato_ano UNIQUE (contrato_id, ano_cct),
    CONSTRAINT chk_repactuacao_status CHECK (status IN (
        'CONCEDIDO', 'INICIADO PELA CCT VIGENTE', 'PENDENTE',
        'NÃO REAJUSTA', 'SEM CCT', 'SOLICITAR'))
);
CREATE INDEX idx_repactuacoes_contrato ON public.repactuacoes (contrato_id);

-- ---------------------------------------------------------------------------
-- 7. CONTATOS DO CONTRATO (30 no JSON, todos GESTOR)
-- ---------------------------------------------------------------------------
CREATE TABLE public.contatos_contrato (
    contato_id  INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    contrato_id UUID NOT NULL REFERENCES public.contratos(contrato_id) ON DELETE CASCADE,
    nome        VARCHAR(80) NOT NULL,
    papel       VARCHAR(20) NOT NULL DEFAULT 'GESTOR',
    telefone    VARCHAR(40),
    email       VARCHAR(120),
    ativo       BOOLEAN NOT NULL DEFAULT TRUE
);
CREATE INDEX idx_contatos_contrato ON public.contatos_contrato (contrato_id);

-- ---------------------------------------------------------------------------
-- 8. NOTAS DA IMPORTAÇÃO (18 no JSON): divergências que a origem já sinalizou
--    e que precisam de conferência humana antes de confiar nos valores.
-- ---------------------------------------------------------------------------
CREATE TABLE public.notas_importacao_contrato (
    nota_id      INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    contrato_id  UUID NOT NULL REFERENCES public.contratos(contrato_id) ON DELETE CASCADE,
    aba          VARCHAR(20) NOT NULL,
    texto        TEXT NOT NULL,
    conferida    BOOLEAN NOT NULL DEFAULT FALSE,
    conferida_em TIMESTAMP,
    conferida_por VARCHAR(120)
);
CREATE INDEX idx_notas_importacao_contrato ON public.notas_importacao_contrato (contrato_id)
    WHERE NOT conferida;

COMMIT;
