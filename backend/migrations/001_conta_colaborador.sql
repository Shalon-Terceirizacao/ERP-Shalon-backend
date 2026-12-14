-- TASK-014: associação explícita 1:1. Não preenche vínculos automaticamente.
BEGIN;
SET LOCAL lock_timeout = '3s';
SET LOCAL statement_timeout = '15s';
CREATE TABLE public.conta_colaborador (
    conta_id UUID PRIMARY KEY,
    colaborador_id INTEGER NOT NULL UNIQUE,
    CONSTRAINT fk_conta_colaborador_conta FOREIGN KEY (conta_id)
        REFERENCES public.conta(conta_id) ON DELETE CASCADE,
    CONSTRAINT fk_conta_colaborador_colaborador FOREIGN KEY (colaborador_id)
        REFERENCES public.colaboradores(colaborador_id) ON DELETE CASCADE
);
COMMIT;
