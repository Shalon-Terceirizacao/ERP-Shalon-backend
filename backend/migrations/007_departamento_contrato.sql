-- De-para `colaboradores.departamento` -> contrato.
--
-- DEPENDE DA 003 (tabela contratos com a chave natural órgão+número).
--
-- POR QUE EXISTE
--   Não há vínculo entre colaborador e contrato no banco. A cadeia prevista no
--   schema é colaboradores -> alocacoes -> postos_trabalho -> contratos, e as
--   três do meio estão vazias (cargos também, e ela é NOT NULL em
--   postos_trabalho). O único vínculo de fato é `colaboradores.departamento`,
--   texto livre digitado à mão, preenchido em 6.964 de 6.967 registros, que na
--   prática aponta para o contrato ('ALEPE 077/2023').
--
--   Esta tabela transforma esse texto em chave. Uma linha por departamento
--   distinto; vários departamentos apontam para o mesmo contrato (o 057/2025
--   tem 4: a lotação principal, a administração, o ferista e o jovem aprendiz).
--
-- A CHAVE É O TEXTO EXATO DO CADASTRO
--   Inclusive com o erro de digitação: 'ALECE 642025' (200 pessoas) é a chave,
--   não 'ALECE 64/2025'. Se o RH corrigir o cadastro, a linha deixa de casar e
--   essas pessoas voltam a aparecer como não mapeadas — é o comportamento
--   desejado, porque o de-para passa a estar errado e precisa de revisão. O
--   casamento é exato, sem normalizar caixa: 'seduc ipojuca' está minúsculo no
--   banco e é assim que entra aqui.
--
-- `confirmado` É O CAMPO QUE IMPEDE MENTIRA
--   FALSE  = derivado por script (scripts/gerar_depara_departamento.py)
--   TRUE   = uma pessoa da operação conferiu, e `conferido_por` diz quem
--   A carga inicial entra toda com FALSE. A API informa a cobertura junto do
--   resultado, para 36% de mapeamento não circular como se fosse 100%.
BEGIN;
SET LOCAL lock_timeout = '3s';
SET LOCAL statement_timeout = '60s';

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM information_schema.tables
                   WHERE table_schema = 'public' AND table_name = 'contratos') THEN
        RAISE EXCEPTION
            'Aplique migrations/003_contratos_remodelagem.sql antes desta.';
    END IF;
END $$;

CREATE TABLE public.departamento_contrato (
    -- O texto exato de colaboradores.departamento. VARCHAR(100) é o tamanho
    -- daquela coluna; TEXT aceitaria chave que nunca casaria com nada.
    departamento  VARCHAR(100) PRIMARY KEY,
    contrato_id   UUID NOT NULL
                     REFERENCES public.contratos(contrato_id) ON DELETE CASCADE,

    confirmado    BOOLEAN NOT NULL DEFAULT FALSE,
    -- De onde veio a sugestão ('número no texto', 'órgão com um único
    -- contrato', 'de-para anterior'). Serve para quem revisa saber de que
    -- desconfiar.
    origem        VARCHAR(60),
    conferido_por VARCHAR(120),
    conferido_em  TIMESTAMPTZ,
    observacao    TEXT,

    criado_em     TIMESTAMPTZ NOT NULL DEFAULT now(),
    atualizado_em TIMESTAMPTZ NOT NULL DEFAULT now(),

    -- Confirmação sem autor não serve para auditoria: quem confirmou responde
    -- pelo vínculo. Coerência, não completude — a linha não confirmada entra
    -- sem exigir nada.
    CONSTRAINT chk_depara_confirmado_tem_autor CHECK (
        confirmado IS FALSE
        OR (conferido_por IS NOT NULL AND btrim(conferido_por) <> '')
    ),
    CONSTRAINT chk_depara_departamento_nao_vazio CHECK (btrim(departamento) <> '')
);

-- A consulta principal é a inversa: dado um contrato, quais departamentos —
-- e daí quais colaboradores.
CREATE INDEX idx_depara_contrato ON public.departamento_contrato (contrato_id);

-- Para listar o que falta revisar sem varrer a tabela inteira.
CREATE INDEX idx_depara_nao_confirmado
    ON public.departamento_contrato (departamento) WHERE confirmado IS FALSE;

COMMENT ON TABLE public.departamento_contrato IS
    'De-para do texto livre colaboradores.departamento para o contrato. '
    'Substituto temporário do vínculo real (alocacoes/postos_trabalho), que '
    'exige cargos populada. confirmado=FALSE significa derivado por script.';
COMMENT ON COLUMN public.departamento_contrato.departamento IS
    'Texto EXATO de colaboradores.departamento, erros de digitação inclusive. '
    'Corrigido o cadastro, a linha deixa de casar — e deve ser revisada.';
COMMENT ON COLUMN public.departamento_contrato.confirmado IS
    'FALSE: derivado por scripts/gerar_depara_departamento.py. TRUE: conferido '
    'por pessoa, nomeada em conferido_por.';

COMMIT;
