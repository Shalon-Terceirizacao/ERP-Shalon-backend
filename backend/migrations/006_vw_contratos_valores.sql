-- View dos valores derivados do contrato: valor mensal, postos e funcionários.
--
-- DEPENDE DA 005 (itens_contrato e contratos.valor_global_mensal).
--
-- Por que existe: o valor do contrato NÃO é gravado — é a soma dos itens,
-- salvo quando `valor_global_mensal` está preenchido. Calcular isso em SQL
-- permite somar, ordenar e paginar por valor sem carregar os itens de todos os
-- contratos na aplicação (listagem e faturamento). A carga inicial também usa
-- esta view para conferir, depois de gravar, se o total bate com o retrato.
--
-- ATENÇÃO — esta view e modules/contratos/regras.py calculam a MESMA coisa e
-- precisam continuar concordando:
--     item POSTO -> postos    x valor_unitario
--     item HORA  -> horas_mes x valor_unitario
--     item sem valor_unitario conta 0
--     valor do contrato = valor_global_mensal, se preenchido; senão a soma
--     postos/funcionarios somam apenas itens do tipo POSTO
-- Zero é valor informado, não ausência: `valor_global_mensal = 0` devolve 0,
-- não cai para a soma dos itens (por isso COALESCE, e não NULLIF).
BEGIN;
SET LOCAL lock_timeout = '3s';
SET LOCAL statement_timeout = '60s';

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM information_schema.tables
                   WHERE table_schema = 'public' AND table_name = 'itens_contrato') THEN
        RAISE EXCEPTION
            'Aplique migrations/005_contratos_itens_eventos.sql antes desta.';
    END IF;
END $$;

CREATE VIEW public.vw_contratos_valores AS
SELECT
    c.contrato_id,
    COALESCE(c.valor_global_mensal, i.soma_itens, 0)      AS valor_mensal,
    COALESCE(c.valor_global_mensal, i.soma_itens, 0) * 12 AS valor_anual,
    COALESCE(i.postos, 0)                                 AS postos,
    COALESCE(i.funcionarios, 0)                           AS funcionarios,
    COALESCE(i.soma_itens, 0)                             AS soma_itens,
    c.valor_global_mensal,
    COALESCE(i.qtd_itens, 0)                              AS qtd_itens
FROM public.contratos c
LEFT JOIN (
    SELECT
        contrato_id,
        COUNT(*) AS qtd_itens,
        SUM(
            CASE tipo_cobranca
                WHEN 'POSTO' THEN COALESCE(postos, 0) * COALESCE(valor_unitario, 0)
                WHEN 'HORA'  THEN COALESCE(horas_mes, 0) * COALESCE(valor_unitario, 0)
                ELSE 0
            END
        ) AS soma_itens,
        SUM(CASE WHEN tipo_cobranca = 'POSTO' THEN COALESCE(postos, 0) ELSE 0 END)
            AS postos,
        SUM(CASE WHEN tipo_cobranca = 'POSTO' THEN COALESCE(funcionarios, 0) ELSE 0 END)
            AS funcionarios
    FROM public.itens_contrato
    GROUP BY contrato_id
) i ON i.contrato_id = c.contrato_id;

COMMENT ON VIEW public.vw_contratos_valores IS
    'Valores derivados do contrato. valor_mensal = valor_global_mensal quando '
    'preenchido, senão a soma dos itens. postos/funcionarios contam só itens '
    'do tipo POSTO. Mantenha em acordo com modules/contratos/regras.py.';

COMMIT;
