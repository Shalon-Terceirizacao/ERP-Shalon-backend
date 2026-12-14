"""Regras de montagem do resumo do dashboard operacional."""

from calendar import monthrange
from datetime import date, timedelta

from modules.dashboard import repository as dashboard_repository

JANELA_PROXIMAS_FERIAS_DIAS = 7
LIMITE_DESTAQUES = 5


def _intervalo_do_mes(referencia: date) -> tuple[date, date]:
    primeiro = referencia.replace(day=1)
    ultimo = referencia.replace(day=monthrange(referencia.year, referencia.month)[1])
    return primeiro, ultimo


def montar_resumo(hoje: date | None = None) -> dict:
    """Retorna os indicadores diretos e a lista de destaque de próximas férias."""
    hoje = hoje or date.today()
    mes_inicio, mes_fim = _intervalo_do_mes(hoje)
    fim_janela = hoje + timedelta(days=JANELA_PROXIMAS_FERIAS_DIAS)

    proximas_total = dashboard_repository.contar_proximas_ferias(hoje, fim_janela)
    destaques = dashboard_repository.listar_proximas_ferias(hoje, fim_janela, LIMITE_DESTAQUES)

    return {
        "success": True,
        "data": {
            "colaboradores_ativos": dashboard_repository.contar_colaboradores_ativos(),
            "em_ferias_no_mes": dashboard_repository.contar_ferias_no_periodo(mes_inicio, mes_fim),
            "substituicoes_em_andamento": dashboard_repository.contar_substituicoes_em_andamento(),
            "proximas_ferias": {
                "total": proximas_total,
                "janela_dias": JANELA_PROXIMAS_FERIAS_DIAS,
                "destaques": destaques,
            },
        },
        "meta": {
            "referencia": hoje.isoformat(),
            "mes": {"inicio": mes_inicio.isoformat(), "fim": mes_fim.isoformat()},
        },
        "message": "Resumo do dashboard gerado com sucesso",
    }
