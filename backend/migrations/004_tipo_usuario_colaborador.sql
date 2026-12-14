-- Perfil usado pelas contas criadas pelo app mobile.
--
-- Até aqui todos os 17 registros de `usuarios` eram tipo_id = 1 (admin),
-- porque POST /users/register cravava role = 1. O colaborador que se cadastra
-- pelo app precisa de um perfil SEM acesso às rotas administrativas: as rotas
-- de colaboradores, contratos e prestadores exigem "admin" ou "gerencia", e
-- `obter_acesso_contracheque` só trata tipo_id = 1 como administrador.
--
-- `nivel` segue a escala da tabela (0 = admin, maior = menos privilégio).
--
-- Idempotente: reaplicar não duplica nem sobrescreve.
BEGIN;
SET LOCAL lock_timeout = '3s';
SET LOCAL statement_timeout = '15s';

INSERT INTO public.tipo_usuario (tipo_id, nome_tipo, nivel)
VALUES (5, 'colaborador', 5)
ON CONFLICT (tipo_id) DO NOTHING;

COMMIT;
