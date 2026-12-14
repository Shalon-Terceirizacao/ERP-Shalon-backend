-- ===========================================================================
-- 003 — Remodelagem de contratos + termos aditivos
--
-- Prepara o schema para receber temp_files/CARGA_INICIAL_contratos_retrato.json
-- (93 contratos, 67 órgãos, 58 CNPJs, 4 leis, 13 sindicatos, 279 repactuações,
--  30 contatos, 18 notas de importação).
--
-- NÃO carrega dados. A carga é feita por scripts/carga_contratos.py.
--
-- Substitui a 002_contratos_carga_inicial.sql, que nunca foi aplicada.
-- Conferido no banco antes de escrever: contratos tinha 6 registros de teste,
-- clientes 48, e centro_de_custo / postos_trabalho / alocacoes /
-- documentos_contrato / ferias_colaborador estavam vazias.
--
-- Decisões registradas:
--  1. Os 6 contratos de teste são apagados (aprovado). Com a tabela vazia,
--     as colunas novas entram NOT NULL sem etapa intermediária.
--  2. Entra o nível `orgaos` entre cliente e contrato (aprovado):
--     cliente = quem é faturado (CNPJ único, integração Omie);
--     órgão    = quem demanda o contrato.
--     Sem esse nível, 67 órgãos não caberiam em 58 CNPJs com clientes.cnpj
--     UNIQUE — a Prefeitura do Cabo sozinha tem 4 órgãos em 4 CNPJs e a UPE
--     tem 3 unidades no mesmo CNPJ 11.022.597.
--  3. ta_vigente_inicio / ta_vigente_termino saem de contratos (aprovado).
--     data_inicio/data_fim passam a ser a vigência ORIGINAL e a vigência
--     atual vem do último termo aditivo, exposta por vw_contratos_vigencia.
-- ===========================================================================
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

-- Necessária para o EXCLUDE de períodos em termos_aditivos (operador = em uuid
-- dentro de índice GiST).
CREATE EXTENSION IF NOT EXISTS btree_gist;

-- ---------------------------------------------------------------------------
-- 1. Limpeza dos registros de teste
--    Guarda: só apaga se nenhuma tabela dependente tiver linhas, para a
--    migration falhar em vez de destruir dado real caso o banco tenha mudado
--    desde a conferência.
-- ---------------------------------------------------------------------------
DO $$
DECLARE
    dependentes INTEGER;
BEGIN
    SELECT (SELECT count(*) FROM public.centro_de_custo)
         + (SELECT count(*) FROM public.postos_trabalho)
         + (SELECT count(*) FROM public.documentos_contrato)
         + (SELECT count(*) FROM public.ferias_colaborador)
      INTO dependentes;

    IF dependentes > 0 THEN
        RAISE EXCEPTION
            'Abortado: % linha(s) dependem de contratos. Revise antes de apagar.',
            dependentes;
    END IF;

    DELETE FROM public.contratos;
    RAISE NOTICE 'Contratos de teste removidos.';
END $$;

-- ---------------------------------------------------------------------------
-- 2. Vocabulários fechados vindos do JSON
-- ---------------------------------------------------------------------------
CREATE TABLE public.leis (
    lei_id            SMALLINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    codigo            VARCHAR(15) NOT NULL UNIQUE,  -- '8.666/93', '14.133/21', 'PRIVADO'
    nome              VARCHAR(60) NOT NULL,
    prazo_meses       SMALLINT,                     -- teto de prorrogação; nulo em contrato privado
    excepcional_meses SMALLINT NOT NULL DEFAULT 0,
    CONSTRAINT chk_lei_prazo CHECK (prazo_meses IS NULL OR prazo_meses > 0)
);

COMMENT ON TABLE public.leis IS
    'Regime legal do contrato. prazo_meses + excepcional_meses definem o teto de vigência.';

CREATE TABLE public.sindicatos (
    sindicato_id SMALLINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    nome         VARCHAR(40) NOT NULL UNIQUE,
    data_base    SMALLINT,                          -- mês da data-base; nulo em 'SEM CCT'
    CONSTRAINT chk_sindicato_data_base
        CHECK (data_base IS NULL OR data_base BETWEEN 1 AND 12)
);

COMMENT ON COLUMN public.sindicatos.data_base IS
    'Mês da data-base da CCT, usado para prever a próxima repactuação.';

-- ---------------------------------------------------------------------------
-- 3. ÓRGÃOS — nível novo entre cliente e contrato
-- ---------------------------------------------------------------------------
CREATE TABLE public.orgaos (
    orgao_id   INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    cliente_id UUID NOT NULL REFERENCES public.clientes(cliente_id) ON DELETE RESTRICT,
    nome       VARCHAR(150) NOT NULL,
    esfera     VARCHAR(10) NOT NULL,
    uf         CHAR(2) NOT NULL,
    cidade     VARCHAR(60) NOT NULL,
    ativo      BOOLEAN NOT NULL DEFAULT TRUE,
    criado_em  TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_orgao_cliente_nome UNIQUE (cliente_id, nome),
    CONSTRAINT chk_orgao_esfera
        CHECK (esfera IN ('FEDERAL', 'ESTADUAL', 'MUNICIPAL', 'PRIVADO'))
);
CREATE INDEX idx_orgaos_cliente ON public.orgaos (cliente_id);

COMMENT ON TABLE public.orgaos IS
    'Quem demanda o contrato. Vários órgãos podem dividir o mesmo CNPJ (cliente).';
COMMENT ON COLUMN public.orgaos.esfera IS
    'FEDERAL/ESTADUAL/MUNICIPAL/PRIVADO. Não confundir com clientes.ambito, que '
    'guarda o ente mantenedor (''Governo de Pernambuco'').';

-- ---------------------------------------------------------------------------
-- 4. CLIENTES — libera os NOT NULL que impedem cadastrar os 14 clientes novos
--    ta_inicio/ta_fim são vigência de termo aditivo: conceito de CONTRATO.
--    Ficam na tabela por ora para não quebrar leitura existente; a remoção
--    entra numa migration posterior, depois de migrar o que já está gravado.
-- ---------------------------------------------------------------------------
ALTER TABLE public.clientes
    ALTER COLUMN ta_inicio DROP NOT NULL,
    ALTER COLUMN ta_fim    DROP NOT NULL,
    ALTER COLUMN endereco  DROP NOT NULL,
    ALTER COLUMN ambito    DROP NOT NULL;

-- ---------------------------------------------------------------------------
-- 5. CONTRATOS — remodelagem
-- ---------------------------------------------------------------------------

-- 5.1 numero_contrato não é único: 8 números se repetem entre órgãos
--     diferentes (010/2024 aparece em 3). A chave natural é (órgão, número).
ALTER TABLE public.contratos DROP CONSTRAINT IF EXISTS contratos_numero_contrato_key;

-- 5.2 Colunas substituídas por formas normalizadas.
--     lei (texto livre)      -> lei_id
--     cct_vigente (texto)    -> cct_faturada
--     ta_vigente_inicio/_termino -> termos_aditivos
ALTER TABLE public.contratos
    DROP COLUMN IF EXISTS lei,
    DROP COLUMN IF EXISTS cct_vigente,
    DROP COLUMN IF EXISTS ta_vigente_inicio,
    DROP COLUMN IF EXISTS ta_vigente_termino;

-- 5.3 Colunas que o JSON traz e não tinham destino.
ALTER TABLE public.contratos
    ADD COLUMN orgao_id             INTEGER      NOT NULL REFERENCES public.orgaos(orgao_id),
    ADD COLUMN lei_id               SMALLINT     NOT NULL REFERENCES public.leis(lei_id),
    ADD COLUMN sindicato_id         SMALLINT     REFERENCES public.sindicatos(sindicato_id),
    ADD COLUMN contrato_analit      VARCHAR(60),   -- maior observado: 57
    ADD COLUMN processo_licitatorio VARCHAR(150),  -- maior observado: 118
    ADD COLUMN cidade_servico       VARCHAR(60),   -- maior observado: 23
    ADD COLUMN endereco_servico     VARCHAR(150),  -- maior observado: 98
    ADD COLUMN limite_vigencia      DATE,          -- teto legal de prorrogação
    ADD COLUMN cct_faturada         VARCHAR(10),   -- '2026', e também '2024/2026'
    ADD COLUMN situacao_manual      VARCHAR(20),
    ADD COLUMN observacao_vigencia  VARCHAR(80),   -- maior observado: 36
    ADD COLUMN observacoes          TEXT,
    ADD COLUMN origem_carga         VARCHAR(60);   -- 'planilha, aba Geral, linha 5'

-- 5.4 Tipos e obrigatoriedade.
ALTER TABLE public.contratos
    ALTER COLUMN numero_contrato TYPE VARCHAR(20),
    ALTER COLUMN status_contrato TYPE VARCHAR(20),
    ALTER COLUMN status_contrato SET DEFAULT 'ATIVO',
    ALTER COLUMN status_contrato SET NOT NULL,
    ALTER COLUMN data_inicio     SET NOT NULL,
    ALTER COLUMN assinado        SET DEFAULT FALSE,
    ALTER COLUMN assinado        SET NOT NULL,
    ALTER COLUMN created_at      SET DEFAULT now(),
    ALTER COLUMN created_at      SET NOT NULL,
    ALTER COLUMN updated_at      SET DEFAULT now(),
    ALTER COLUMN updated_at      SET NOT NULL;

ALTER TABLE public.contratos
    ADD CONSTRAINT chk_contrato_status
        CHECK (status_contrato IN ('ATIVO', 'ENCERRADO', 'SUSPENSO', 'CANCELADO')),
    ADD CONSTRAINT chk_contrato_situacao_manual
        CHECK (situacao_manual IS NULL
               OR situacao_manual IN ('EM RENOVAÇÃO', 'RENOVADO', 'EM FINALIZAÇÃO')),
    -- Vigência original coerente. limite_vigencia >= data_inicio é sempre
    -- verdade; limite >= fim do último termo NÃO entra aqui porque o contrato
    -- 092/2022 (Cabo de Santo Agostinho) viola isso na origem (período até
    -- 2027-11-01, limite 2027-10-25) e precisa ser conferido.
    ADD CONSTRAINT chk_contrato_vigencia
        CHECK (
            (data_fim IS NULL OR data_fim >= data_inicio)
            AND (limite_vigencia IS NULL OR limite_vigencia >= data_inicio)
        ),
    ADD CONSTRAINT chk_contrato_valores
        CHECK ((valor_mensal IS NULL OR valor_mensal >= 0)
               AND (valor_anual IS NULL OR valor_anual >= 0));

-- 5.5 Chave natural (órgão, número).
CREATE UNIQUE INDEX uq_contrato_orgao_numero
    ON public.contratos (orgao_id, numero_contrato);

CREATE INDEX idx_contratos_orgao  ON public.contratos (orgao_id);
CREATE INDEX idx_contratos_lei    ON public.contratos (lei_id);
CREATE INDEX idx_contratos_status ON public.contratos (status_contrato);

COMMENT ON COLUMN public.contratos.data_inicio IS
    'Início da vigência ORIGINAL do contrato. A vigência atual vem do último '
    'termo aditivo — use vw_contratos_vigencia.';
COMMENT ON COLUMN public.contratos.data_fim IS
    'Fim da vigência ORIGINAL. Nulo nos 78 contratos da carga inicial que já '
    'estavam prorrogados e cujo histórico de termos não veio na origem.';
COMMENT ON COLUMN public.contratos.limite_vigencia IS
    'Teto legal de prorrogação, derivado da lei do contrato.';
COMMENT ON COLUMN public.contratos.situacao_manual IS
    'Marcação operacional da renovação, informada por pessoa. Independe de '
    'status_contrato.';

-- ---------------------------------------------------------------------------
-- 6. TERMOS ADITIVOS — 1:N com contratos
--    A carga inicial não traz o histórico de termos (Termo: 0 no JSON); traz
--    apenas o período vigente de cada contrato. Para os 78 contratos em que
--    periodo_inicio != inicio, o script grava UM termo com
--    historico_incompleto = TRUE: a vigência atual é confiável, os termos
--    anteriores a ela não estão representados.
-- ---------------------------------------------------------------------------
CREATE TABLE public.termos_aditivos (
    termo_id             INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    contrato_id          UUID NOT NULL
                            REFERENCES public.contratos(contrato_id) ON DELETE CASCADE,
    sequencia            SMALLINT NOT NULL,
    numero               VARCHAR(30),
    tipo                 VARCHAR(20) NOT NULL,
    vigencia_inicio      DATE NOT NULL,
    vigencia_fim         DATE NOT NULL,
    data_assinatura      DATE,
    valor_mensal         NUMERIC(15, 2),
    valor_anual          NUMERIC(15, 2),
    percentual_reajuste  NUMERIC(7, 4),
    objeto               TEXT,
    justificativa        TEXT,
    observacao           TEXT,
    historico_incompleto BOOLEAN NOT NULL DEFAULT FALSE,
    assinado             BOOLEAN NOT NULL DEFAULT FALSE,
    origem_carga         VARCHAR(60),
    criado_em            TIMESTAMPTZ NOT NULL DEFAULT now(),
    atualizado_em        TIMESTAMPTZ NOT NULL DEFAULT now(),

    CONSTRAINT uq_termo_contrato_sequencia UNIQUE (contrato_id, sequencia),
    CONSTRAINT chk_termo_sequencia CHECK (sequencia > 0),
    CONSTRAINT chk_termo_tipo CHECK (tipo IN (
        'PRORROGACAO', 'REAJUSTE', 'REPACTUACAO', 'ACRESCIMO',
        'SUPRESSAO', 'RETIFICACAO', 'APOSTILAMENTO', 'OUTRO')),
    CONSTRAINT chk_termo_vigencia CHECK (vigencia_fim >= vigencia_inicio),
    CONSTRAINT chk_termo_valores CHECK (
        (valor_mensal IS NULL OR valor_mensal >= 0)
        AND (valor_anual IS NULL OR valor_anual >= 0)),
    -- Dois termos do mesmo contrato não podem cobrir o mesmo dia.
    CONSTRAINT excl_termo_periodo EXCLUDE USING gist (
        contrato_id WITH =,
        daterange(vigencia_inicio, vigencia_fim, '[]') WITH &&)
);

CREATE INDEX idx_termos_contrato ON public.termos_aditivos (contrato_id);
CREATE INDEX idx_termos_vigencia_fim ON public.termos_aditivos (vigencia_fim);
CREATE INDEX idx_termos_historico_incompleto
    ON public.termos_aditivos (contrato_id) WHERE historico_incompleto;

COMMENT ON TABLE public.termos_aditivos IS
    'Termos aditivos do contrato (1:N). A vigência atual do contrato é a do '
    'termo de maior vigencia_fim; sem termos, é data_inicio..data_fim.';
COMMENT ON COLUMN public.termos_aditivos.sequencia IS
    'Ordem do termo no contrato (1 = primeiro aditivo). Único por contrato.';
COMMENT ON COLUMN public.termos_aditivos.historico_incompleto IS
    'TRUE quando o termo representa a vigência vigente importada da carga '
    'inicial e os termos anteriores não estão cadastrados.';

-- ---------------------------------------------------------------------------
-- 7. REPACTUAÇÕES — 279 no JSON, uma por contrato + ano de CCT
-- ---------------------------------------------------------------------------
CREATE TABLE public.repactuacoes (
    repactuacao_id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    contrato_id    UUID NOT NULL
                      REFERENCES public.contratos(contrato_id) ON DELETE CASCADE,
    ano_cct        SMALLINT NOT NULL,
    status         VARCHAR(30) NOT NULL,
    data_protocolo DATE,
    observacao     TEXT,
    criado_em      TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_repactuacao_contrato_ano UNIQUE (contrato_id, ano_cct),
    CONSTRAINT chk_repactuacao_ano CHECK (ano_cct BETWEEN 2015 AND 2100),
    CONSTRAINT chk_repactuacao_status CHECK (status IN (
        'CONCEDIDO', 'INICIADO PELA CCT VIGENTE', 'PENDENTE',
        'NÃO REAJUSTA', 'SEM CCT', 'SOLICITAR'))
);
CREATE INDEX idx_repactuacoes_contrato ON public.repactuacoes (contrato_id);

-- ---------------------------------------------------------------------------
-- 8. CONTATOS DO CONTRATO — 30 no JSON, todos GESTOR
-- ---------------------------------------------------------------------------
CREATE TABLE public.contatos_contrato (
    contato_id  INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    contrato_id UUID NOT NULL
                   REFERENCES public.contratos(contrato_id) ON DELETE CASCADE,
    nome        VARCHAR(80) NOT NULL,
    papel       VARCHAR(20) NOT NULL DEFAULT 'GESTOR',
    telefone    VARCHAR(40),
    email       VARCHAR(120),
    ativo       BOOLEAN NOT NULL DEFAULT TRUE,
    criado_em   TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT chk_contato_papel
        CHECK (papel IN ('GESTOR', 'FISCAL', 'PREPOSTO', 'FINANCEIRO', 'OUTRO'))
);
CREATE INDEX idx_contatos_contrato ON public.contatos_contrato (contrato_id);

-- ---------------------------------------------------------------------------
-- 9. NOTAS DA IMPORTAÇÃO — 18 no JSON: divergências que a origem sinalizou
--    e que precisam de conferência humana antes de confiar nos valores.
-- ---------------------------------------------------------------------------
CREATE TABLE public.notas_importacao_contrato (
    nota_id       INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    contrato_id   UUID NOT NULL
                     REFERENCES public.contratos(contrato_id) ON DELETE CASCADE,
    aba           VARCHAR(30) NOT NULL,
    texto         TEXT NOT NULL,
    conferida     BOOLEAN NOT NULL DEFAULT FALSE,
    conferida_em  TIMESTAMPTZ,
    conferida_por VARCHAR(120),
    criado_em     TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT chk_nota_conferida
        CHECK ((conferida IS FALSE AND conferida_em IS NULL)
               OR (conferida IS TRUE AND conferida_em IS NOT NULL))
);
CREATE INDEX idx_notas_importacao_pendentes
    ON public.notas_importacao_contrato (contrato_id) WHERE NOT conferida;

-- ---------------------------------------------------------------------------
-- 10. VIEW de vigência — única fonte da vigência atual
-- ---------------------------------------------------------------------------
CREATE VIEW public.vw_contratos_vigencia AS
SELECT
    c.contrato_id,
    c.numero_contrato,
    c.orgao_id,
    o.nome                                        AS orgao_nome,
    c.cliente_id,
    c.status_contrato,
    c.situacao_manual,
    c.data_inicio                                 AS vigencia_original_inicio,
    c.data_fim                                    AS vigencia_original_fim,
    COALESCE(t.vigencia_inicio, c.data_inicio)    AS vigencia_inicio,
    COALESCE(t.vigencia_fim, c.data_fim)          AS vigencia_fim,
    c.limite_vigencia,
    CASE WHEN t.termo_id IS NULL THEN 'ORIGINAL' ELSE 'TERMO_ADITIVO' END
                                                  AS origem_vigencia,
    t.termo_id,
    t.sequencia                                   AS termo_sequencia,
    t.historico_incompleto,
    COALESCE(t.vigencia_fim, c.data_fim) - CURRENT_DATE AS dias_para_vencer,
    COALESCE(t.valor_mensal, c.valor_mensal)      AS valor_mensal_vigente
FROM public.contratos c
JOIN public.orgaos o ON o.orgao_id = c.orgao_id
LEFT JOIN LATERAL (
    SELECT ta.termo_id, ta.sequencia, ta.vigencia_inicio, ta.vigencia_fim,
           ta.valor_mensal, ta.historico_incompleto
      FROM public.termos_aditivos ta
     WHERE ta.contrato_id = c.contrato_id
     ORDER BY ta.vigencia_fim DESC, ta.sequencia DESC
     LIMIT 1
) t ON TRUE;

COMMENT ON VIEW public.vw_contratos_vigencia IS
    'Vigência atual de cada contrato. Use esta view em vez de ler data_inicio/'
    'data_fim direto, que são a vigência original.';

COMMIT;
