-- Termo aditivo: separa `tipo` de `objeto`, como no sistema GESTÃO INTEGRADA.
--
-- DEPENDE DA 003 (termos_aditivos) e da 005 (o CHECK de tipo).
--
-- O PROBLEMA
--   O integrado modela duas dimensões independentes:
--       tipo   = ADITIVO | APOSTILAMENTO          (que instrumento é)
--       objeto = PRORROGACAO | PRORROGACAO_EXCEPCIONAL | REPACTUACAO |
--                ACRESCIMO | SUPRESSAO | OUTRO     (para que serve)
--   A 003/005 fundiu as duas num `tipo` só, o que torna inexpressável
--   "termo de apostilamento cujo objeto é prorrogação" e divergiria do
--   integrado na hora de abrir a escrita de termos.
--
--   Pior: esta tabela JÁ TEM uma coluna `objeto`, criada pela 003 como texto
--   livre, que colide de nome com o `objeto` do integrado (um vocabulário).
--   Quem lesse os dois sistemas trocaria um pelo outro. A coluna está 100%
--   nula e não é lida por nenhum código — por isso dá para reaproveitar o
--   nome para o significado certo, sem perder dado.
--
-- A MIGRAÇÃO DOS 78 TERMOS EXISTENTES
--   Todos têm tipo = 'PRORROGACAO' e historico_incompleto = TRUE: foram
--   inferidos pela carga, que criou UM termo por contrato cuja vigência atual
--   já diferia da original (o retrato trouxe Termo: 0 — a origem não tinha
--   histórico de termos). A conversão é determinística:
--       tipo = 'PRORROGACAO'  ->  tipo = 'ADITIVO', objeto = 'PRORROGACAO'
--   Nenhuma outra combinação existe na base, e o DO abaixo aborta se aparecer.
--
--   `objeto` entra NOT NULL: todo termo serve para alguma coisa, e 'OUTRO'
--   cobre o que não se encaixa. O texto livre que descreve o termo continua em
--   `justificativa` e `observacao`.
BEGIN;
SET LOCAL lock_timeout = '3s';
SET LOCAL statement_timeout = '60s';

-- Guarda: só converte o que foi conferido. Qualquer valor inesperado em `tipo`
-- aborta a migration em vez de virar 'OUTRO' silenciosamente.
DO $$
DECLARE
    inesperados TEXT;
BEGIN
    SELECT string_agg(DISTINCT tipo, ', ')
      INTO inesperados
      FROM public.termos_aditivos
     WHERE tipo <> 'PRORROGACAO';

    IF inesperados IS NOT NULL THEN
        RAISE EXCEPTION
            'Abortado: termos com tipo inesperado (%). Decida a conversão antes.',
            inesperados;
    END IF;

    IF EXISTS (SELECT 1 FROM public.termos_aditivos WHERE objeto IS NOT NULL) THEN
        RAISE EXCEPTION
            'Abortado: a coluna objeto tem conteúdo. Ela era texto livre e '
            'precisa ser preservada antes de virar vocabulário.';
    END IF;
END $$;

-- 1. O CHECK antigo sai ANTES do UPDATE. Ele só aceita o vocabulário fundido
--    ('PRORROGACAO', ...), então gravar 'ADITIVO' com ele ativo é recusado — foi
--    o que o dry-run acusou.
ALTER TABLE public.termos_aditivos
    DROP CONSTRAINT IF EXISTS chk_termo_tipo;

-- 2. `objeto` deixa de ser texto livre e passa a ser o vocabulário.
ALTER TABLE public.termos_aditivos
    ALTER COLUMN objeto TYPE VARCHAR(25);

UPDATE public.termos_aditivos
   SET objeto = 'PRORROGACAO',
       tipo = 'ADITIVO'
 WHERE tipo = 'PRORROGACAO';

ALTER TABLE public.termos_aditivos
    ALTER COLUMN objeto SET NOT NULL;

-- 3. Os dois vocabulários, cada um no seu campo.
ALTER TABLE public.termos_aditivos
    ADD CONSTRAINT chk_termo_tipo
        CHECK (tipo IN ('ADITIVO', 'APOSTILAMENTO'));

ALTER TABLE public.termos_aditivos
    ADD CONSTRAINT chk_termo_objeto
        CHECK (objeto IN ('PRORROGACAO', 'PRORROGACAO_EXCEPCIONAL',
                          'REPACTUACAO', 'REAJUSTE', 'ACRESCIMO', 'SUPRESSAO',
                          'RETIFICACAO', 'OUTRO'));

-- `tipo` cabia 20; 'APOSTILAMENTO' tem 13, folga suficiente.
COMMENT ON COLUMN public.termos_aditivos.tipo IS
    'Que instrumento é: ADITIVO ou APOSTILAMENTO.';
COMMENT ON COLUMN public.termos_aditivos.objeto IS
    'Para que serve o termo. PRORROGACAO e PRORROGACAO_EXCEPCIONAL alteram a '
    'vigência do contrato ao serem gravadas; a segunda alarga também o limite '
    'de vigência. Era texto livre (sempre nulo) antes da 008.';

COMMIT;
