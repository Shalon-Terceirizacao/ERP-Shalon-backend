-- Itens, eventos e avisos conferidos do contrato, mais os ajustes que faltavam
-- para a API ter as mesmas regras do sistema GESTÃO INTEGRADA
-- (temp_files/gestao-integrada-v1, app `contratos`).
--
-- DEPENDE DA 003 e é PRÉ-REQUISITO DA CARGA: scripts/carga_contratos.py grava
-- em funcoes, complementos_funcao, jornadas, itens_contrato, eventos_contrato
-- e avisos_conferidos_contrato. Nomes de tabela, de coluna e limites de texto
-- abaixo seguem exatamente os INSERTs daquele script — ele é a especificação.
--
-- O que entra:
--   1. funcoes, complementos_funcao, jornadas  — listas de referência
--   2. itens_contrato                          — composição por função
--   3. eventos_contrato                        — linha do tempo do contrato
--   4. avisos_conferidos_contrato              — AVISO dado por conferido
--   5. contratos.valor_global_mensal           — valor informado QUANDO não é
--                                                a soma dos itens
--   6. situacao_manual aceita ENCERRADO        — rescisão antes da data
--   7. termos aceitam PRORROGACAO_EXCEPCIONAL
--   8. numero_contrato e observacao_vigencia com o tamanho da origem
--
-- POR QUE OS CHECKS SÃO FROUXOS QUANTO A CAMPO VAZIO:
--   No integrado, dado incompleto NÃO é recusado na gravação — é aceito e
--   reportado como divergência, que desaparece quando alguém corrige
--   (contratos/regras.py). Item POSTO sem `postos` é o ERRO "qtd postos vazia
--   ou zero"; item sem função é "função não informada"; item sem
--   `valor_unitario` é "sem valor unitário". Se o banco proibisse esses casos,
--   essas regras nunca poderiam existir e a carga da planilha quebraria.
--   Os CHECKs daqui só garantem COERÊNCIA (um item de posto não carrega
--   horas/mês), nunca completude.
BEGIN;
SET LOCAL lock_timeout = '3s';
SET LOCAL statement_timeout = '120s';

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM information_schema.tables
                   WHERE table_schema = 'public' AND table_name = 'orgaos') THEN
        RAISE EXCEPTION
            'Aplique migrations/003_contratos_remodelagem.sql antes desta.';
    END IF;
END $$;

-- ---------------------------------------------------------------------------
-- 1. Listas de referência dos itens — identidade pelo nome
--    Tamanhos iguais aos limites de truncagem da carga: 100, 60 e 40.
-- ---------------------------------------------------------------------------
CREATE TABLE public.funcoes (
    funcao_id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    nome      VARCHAR(100) NOT NULL UNIQUE,
    ativo     BOOLEAN NOT NULL DEFAULT TRUE,
    criado_em TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE public.complementos_funcao (
    complemento_id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    nome           VARCHAR(60) NOT NULL UNIQUE,
    ativo          BOOLEAN NOT NULL DEFAULT TRUE,
    criado_em      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE public.jornadas (
    jornada_id  INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    nome        VARCHAR(40) NOT NULL UNIQUE,
    -- 12x36: normalmente 2 funcionários por posto. Alimenta o aviso
    -- "jornada 12x36 com 1 funcionário por posto. Conferir."
    revezamento BOOLEAN NOT NULL DEFAULT FALSE,
    ativo       BOOLEAN NOT NULL DEFAULT TRUE,
    criado_em   TIMESTAMPTZ NOT NULL DEFAULT now()
);

COMMENT ON COLUMN public.jornadas.revezamento IS
    'TRUE para jornada 12x36, em que o normal são 2 funcionários por posto.';

-- ---------------------------------------------------------------------------
-- 2. ITENS DO CONTRATO — a composição por função
--    POSTO: cobrança mensal por posto -> valor = postos x valor_unitario
--    HORA:  cobrança por hora         -> valor = horas_mes x valor_unitario
-- ---------------------------------------------------------------------------
CREATE TABLE public.itens_contrato (
    item_id        INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    contrato_id    UUID NOT NULL
                      REFERENCES public.contratos(contrato_id) ON DELETE CASCADE,
    tipo_cobranca  VARCHAR(6) NOT NULL DEFAULT 'POSTO',
    funcao_id      INTEGER REFERENCES public.funcoes(funcao_id),
    complemento_id INTEGER REFERENCES public.complementos_funcao(complemento_id),
    jornada_id     INTEGER REFERENCES public.jornadas(jornada_id),
    turno          VARCHAR(8),
    postos         INTEGER,
    funcionarios   INTEGER,
    horas_mes      NUMERIC(12, 2),
    valor_unitario NUMERIC(14, 2),
    ordem          INTEGER NOT NULL DEFAULT 0,
    origem_carga   VARCHAR(60),
    criado_em      TIMESTAMPTZ NOT NULL DEFAULT now(),
    atualizado_em  TIMESTAMPTZ NOT NULL DEFAULT now(),

    CONSTRAINT chk_item_tipo_cobranca CHECK (tipo_cobranca IN ('POSTO', 'HORA')),
    CONSTRAINT chk_item_turno CHECK (turno IS NULL OR turno IN ('DIURNO', 'NOTURNO')),
    -- Coerência, não completude (ver cabeçalho).
    CONSTRAINT chk_item_por_tipo CHECK (
        (tipo_cobranca = 'POSTO' AND horas_mes IS NULL)
        OR
        (tipo_cobranca = 'HORA' AND postos IS NULL AND funcionarios IS NULL)
    ),
    CONSTRAINT chk_item_nao_negativo CHECK (
        (postos IS NULL OR postos >= 0)
        AND (funcionarios IS NULL OR funcionarios >= 0)
        AND (horas_mes IS NULL OR horas_mes >= 0)
        AND (valor_unitario IS NULL OR valor_unitario >= 0)
    )
);

CREATE INDEX idx_itens_contrato ON public.itens_contrato (contrato_id, ordem, item_id);

COMMENT ON TABLE public.itens_contrato IS
    'Composição do contrato por função. O valor mensal do contrato é a soma '
    'destes itens, salvo quando contratos.valor_global_mensal estiver '
    'preenchido.';
COMMENT ON COLUMN public.itens_contrato.valor_unitario IS
    'POSTO: R$ por posto por mês. HORA: R$ por hora.';
COMMENT ON COLUMN public.itens_contrato.horas_mes IS
    'Horas por mês. Só para tipo_cobranca = HORA.';

-- ---------------------------------------------------------------------------
-- 3. EVENTOS — a linha do tempo do contrato
--    `tipo` sem CHECK de propósito: a origem usa um vocabulário aberto
--    (CONTATO, PROTOCOLO, OFÍCIO, REUNIÃO, NOTIFICAÇÃO, OBSERVAÇÃO, TERMO).
-- ---------------------------------------------------------------------------
CREATE TABLE public.eventos_contrato (
    evento_id      INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    contrato_id    UUID NOT NULL
                      REFERENCES public.contratos(contrato_id) ON DELETE CASCADE,
    data           DATE NOT NULL,
    tipo           VARCHAR(40) NOT NULL,
    descricao      TEXT NOT NULL,
    contato        VARCHAR(150),
    proximo_passo  VARCHAR(300),
    data_retorno   DATE,
    -- TRUE quando o sistema registrou sozinho (ex.: termo que prorrogou).
    automatico     BOOLEAN NOT NULL DEFAULT FALSE,
    registrado_por VARCHAR(120),
    criado_em      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX idx_eventos_contrato ON public.eventos_contrato (contrato_id, data DESC);
CREATE INDEX idx_eventos_retorno
    ON public.eventos_contrato (data_retorno) WHERE data_retorno IS NOT NULL;

COMMENT ON TABLE public.eventos_contrato IS
    'Linha do tempo do contrato: contatos, protocolos, ofícios e o registro '
    'automático dos termos.';

-- ---------------------------------------------------------------------------
-- 4. AVISOS CONFERIDOS
--    Guarda o TEXTO do aviso, não um id de regra: se o dado mudar, o texto
--    muda e o aviso volta a aparecer sozinho. Só AVISO; ERRO nunca se dá por
--    conferido. UNIQUE (contrato_id, texto) é exigido pelo ON CONFLICT da
--    carga.
-- ---------------------------------------------------------------------------
CREATE TABLE public.avisos_conferidos_contrato (
    aviso_id      INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    contrato_id   UUID NOT NULL
                     REFERENCES public.contratos(contrato_id) ON DELETE CASCADE,
    texto         TEXT NOT NULL,
    conferido_por VARCHAR(120),
    conferido_em  TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_aviso_conferido_contrato_texto UNIQUE (contrato_id, texto)
);

COMMENT ON TABLE public.avisos_conferidos_contrato IS
    'AVISO calculado que alguém deu por conferido. A identidade é o texto: '
    'mudando o dado, muda o texto e o aviso reaparece.';

-- ---------------------------------------------------------------------------
-- 5. VALOR GLOBAL MENSAL
--    No integrado o valor do contrato é SEMPRE derivado: é a soma dos itens,
--    e `valor_global_mensal` só é preenchido quando o valor contratado não
--    corresponde a essa soma. Divergir da soma em mais de R$ 0,05 é ERRO.
--
--    `valor_mensal`/`valor_anual` continuam na tabela por ora, para não
--    quebrar leitura existente; a remoção entra numa migration posterior, no
--    mesmo padrão adotado para clientes.ta_inicio.
-- ---------------------------------------------------------------------------
ALTER TABLE public.contratos
    ADD COLUMN valor_global_mensal NUMERIC(15, 2);

ALTER TABLE public.contratos
    ADD CONSTRAINT chk_contrato_valor_global
        CHECK (valor_global_mensal IS NULL OR valor_global_mensal >= 0);

COMMENT ON COLUMN public.contratos.valor_global_mensal IS
    'Valor mensal informado, usado SOMENTE quando não é a soma dos itens. '
    'Vazio = o valor do contrato é a soma de itens_contrato.';

-- A carga PREENCHE esta coluna com o valor mensal que o retrato informa, e
-- grava o mesmo valor na coluna legada `valor_mensal`. É o que faz a
-- conferência final fechar: em 3 dos 93 contratos o valor informado não é a
-- soma das funções (064/2025 e 004/2023 têm funções sem valor unitário;
-- 025/2023 tem soma menor que o global), e sem esta coluna o banco calcularia
-- R$ 37.202.777,10 em vez dos R$ 42.036.074,66 do retrato.
--
-- Consequência esperada e desejada: o 025/2023 nasce com o ERRO "soma das
-- funções diferente do valor global informado", que é exatamente o que o
-- integrado reporta para ele.

-- ---------------------------------------------------------------------------
-- 6. SITUAÇÃO MANUAL ACEITA ENCERRADO
--    No integrado, ENCERRADO manual é a primeira condição de situacao(): é
--    como se marca o contrato que terminou antes da data (ex.: rescisão).
--    O CHECK da 003 não aceitava o valor.
-- ---------------------------------------------------------------------------
ALTER TABLE public.contratos
    DROP CONSTRAINT IF EXISTS chk_contrato_situacao_manual;

ALTER TABLE public.contratos
    ADD CONSTRAINT chk_contrato_situacao_manual
        CHECK (situacao_manual IS NULL
               OR situacao_manual IN ('EM RENOVAÇÃO', 'RENOVADO',
                                      'EM FINALIZAÇÃO', 'ENCERRADO'));

COMMENT ON COLUMN public.contratos.situacao_manual IS
    'Marcação informada por pessoa. ENCERRADO encerra o contrato antes do fim '
    'do período (rescisão); os demais valores são marcação de renovação. '
    'VIGENTE/ENCERRADO sem marcação são calculados pelo período.';

-- ---------------------------------------------------------------------------
-- 7. TERMO DE PRORROGAÇÃO EXCEPCIONAL
--    A regra "limite maior que o prazo da lei: registrar o termo que a
--    autorizou" procura um termo com esse tipo. Sem o valor no vocabulário,
--    o aviso nunca poderia ser resolvido.
-- ---------------------------------------------------------------------------
ALTER TABLE public.termos_aditivos
    DROP CONSTRAINT IF EXISTS chk_termo_tipo;

ALTER TABLE public.termos_aditivos
    ADD CONSTRAINT chk_termo_tipo CHECK (tipo IN (
        'PRORROGACAO', 'PRORROGACAO_EXCEPCIONAL', 'REAJUSTE', 'REPACTUACAO',
        'ACRESCIMO', 'SUPRESSAO', 'RETIFICACAO', 'APOSTILAMENTO', 'OUTRO'));

-- ---------------------------------------------------------------------------
-- 8. TAMANHOS DE COLUNA IGUAIS À ORIGEM
--    A 003 dimensionou pelo maior valor observado na planilha. O integrado
--    permite mais, e são campos digitados à mão. Só alargamento.
--
--    `vw_contratos_vigencia` projeta numero_contrato, e o PostgreSQL não
--    permite alterar o tipo de coluna usada por uma view. A view é derrubada
--    e recriada com a MESMA definição da 003 (nada muda nela além do tamanho
--    herdado da coluna).
-- ---------------------------------------------------------------------------
DROP VIEW public.vw_contratos_vigencia;

ALTER TABLE public.contratos
    ALTER COLUMN numero_contrato     TYPE VARCHAR(60),
    ALTER COLUMN observacao_vigencia TYPE TEXT;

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
