-- Termo sem período novo: o período passa a ser opcional.
--
-- DEPENDE DA 003 (termos_aditivos, vw_contratos_vigencia) e da 008 (objeto).
--
-- O PROBLEMA
--   A 003 modelou `termos_aditivos` como HISTÓRICO DE PERÍODOS: vigência
--   obrigatória em toda linha, e `excl_termo_periodo` proibindo sobreposição
--   dentro do contrato. Isso descreve bem uma prorrogação — e os 78 termos da
--   carga são todos prorrogação.
--
--   O sistema de origem modela outra coisa: o termo é um DOCUMENTO (aditivo ou
--   apostilamento) com um objeto, e o período novo é OPCIONAL — só a
--   prorrogação o preenche (`TermoForm.clean`: "Prorrogação: informe o início
--   e o término do novo período", exigido apenas nesse caso).
--
--   Com o período obrigatório, registrar um aditivo de REPACTUAÇÃO,
--   ACRÉSCIMO ou SUPRESSÃO é impossível: ele não tem período novo, e repetir o
--   período atual é recusado pelo EXCLUDE por sobreposição. A API só
--   conseguiria cadastrar prorrogações.
--
-- O QUE MUDA
--   1. `vigencia_inicio` e `vigencia_fim` passam a aceitar nulo, juntos.
--   2. O EXCLUDE passa a valer só para as linhas QUE TÊM período, para dois
--      termos sem período não colidirem entre si.
--   3. `vw_contratos_vigencia` ignora os termos sem período ao escolher a
--      vigência atual. Sem isso a view quebraria: `ORDER BY vigencia_fim DESC`
--      no PostgreSQL coloca NULL PRIMEIRO, então um aditivo de repactuação
--      viraria o período vigente do contrato.
--
--   `modules/contratos/regras.py::periodo_atual` já filtrava
--   `vigencia_fim is not None` — o lado Python estava pronto; era o SQL que não.
--
--   Nada é convertido: os 78 termos existentes têm período e seguem iguais.
BEGIN;
SET LOCAL lock_timeout = '3s';
SET LOCAL statement_timeout = '60s';

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM information_schema.columns
                    WHERE table_schema = 'public' AND table_name = 'termos_aditivos'
                      AND column_name = 'objeto' AND data_type = 'character varying') THEN
        RAISE EXCEPTION
            'Aplique migrations/008_termo_tipo_e_objeto.sql antes desta.';
    END IF;
END $$;

-- 1. Período opcional, mas sempre completo: meio período não diz nada.
ALTER TABLE public.termos_aditivos
    ALTER COLUMN vigencia_inicio DROP NOT NULL,
    ALTER COLUMN vigencia_fim    DROP NOT NULL;

ALTER TABLE public.termos_aditivos
    ADD CONSTRAINT chk_termo_periodo_completo CHECK (
        (vigencia_inicio IS NULL AND vigencia_fim IS NULL)
        OR (vigencia_inicio IS NOT NULL AND vigencia_fim IS NOT NULL)
    );

-- 2. A proibição de sobreposição vale só para quem tem período. Dois termos
--    sem período não se sobrepõem — não há período para comparar.
ALTER TABLE public.termos_aditivos
    DROP CONSTRAINT IF EXISTS excl_termo_periodo;

ALTER TABLE public.termos_aditivos
    ADD CONSTRAINT excl_termo_periodo EXCLUDE USING gist (
        contrato_id WITH =,
        daterange(vigencia_inicio, vigencia_fim, '[]') WITH &&
    ) WHERE (vigencia_fim IS NOT NULL);

COMMENT ON COLUMN public.termos_aditivos.vigencia_inicio IS
    'Início do período que ESTE termo passa a valer. Nulo nos termos que não '
    'mexem na vigência (repactuação, acréscimo, supressão).';
COMMENT ON COLUMN public.termos_aditivos.vigencia_fim IS
    'Término do período que ESTE termo passa a valer. Nulo nos termos que não '
    'mexem na vigência. A vigência atual do contrato é a do termo com maior '
    'vigencia_fim entre os que a têm.';

-- 3. A view ignora os termos sem período ao escolher a vigência atual.
--    Único ajuste em relação à definição da 005: o WHERE do LATERAL.
DROP VIEW public.vw_contratos_vigencia;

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
       -- Termo sem período não define vigência. Sem este filtro, NULL vem
       -- primeiro no ORDER BY DESC e o contrato ficaria sem vigência atual.
       AND ta.vigencia_fim IS NOT NULL
     ORDER BY ta.vigencia_fim DESC, ta.sequencia DESC
     LIMIT 1
) t ON TRUE;

COMMENT ON VIEW public.vw_contratos_vigencia IS
    'Vigência atual de cada contrato. Use esta view em vez de ler data_inicio/'
    'data_fim direto, que são a vigência original. Termos sem período '
    '(repactuação, acréscimo) são ignorados na escolha.';

COMMIT;
