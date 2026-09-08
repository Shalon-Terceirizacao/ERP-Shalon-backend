"""Contrato de metadados de contra-cheque, sem conteúdo binário."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING, cast
from uuid import UUID

if TYPE_CHECKING:
    from core.models.contracheques import contracheques


@dataclass(frozen=True)
class ContraChequeMetadadosDTO:
    """Competência usa o dia 1 para representar o mês de referência.

    Valores e data de envio são opcionais: não existem colunas correspondentes
    nem um contrato definido para essas informações no JSONB do model atual.
    """

    id: UUID
    colaborador_id: int
    competencia: date
    valor_bruto: Decimal | None = None
    valor_liquido: Decimal | None = None
    data_envio: date | None = None

    @classmethod
    def from_model(cls, model: "contracheques") -> "ContraChequeMetadadosDTO":
        """Converte um registro sem ler pdf ou propagar o JSONB arbitrário.

        Uma competência inválida gera ValueError. Os campos opcionais ficam
        ausentes (None) até que sua origem seja definida no contrato de dados.
        """
        return cls(
            # O model legado declara Column; na instância, os valores são escalares.
            id=cast(UUID, model.contra_cheque_id),
            colaborador_id=cast(int, model.colaborador_id),
            competencia=date(model.vigencia_ano, model.vigencia_mes, 1),
        )

    def to_dict(self) -> dict[str, str | int | None]:
        """Retorna dados JSON; decimais são strings para preservar precisão."""
        return {
            "id": str(self.id),
            "colaborador_id": self.colaborador_id,
            "competencia": self.competencia.isoformat(),
            "valor_bruto": str(self.valor_bruto) if self.valor_bruto is not None else None,
            "valor_liquido": str(self.valor_liquido) if self.valor_liquido is not None else None,
            "data_envio": self.data_envio.isoformat() if self.data_envio is not None else None,
        }
