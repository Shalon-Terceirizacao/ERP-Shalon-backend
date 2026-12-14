"""Vínculo explícito 1:1 usado para autorizar acesso a contra-cheques."""

from uuid import UUID

from sqlalchemy import ForeignKey, Integer
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from core.db import Base


class ContaColaborador(Base):
    __tablename__ = "conta_colaborador"

    conta_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("conta.conta_id", name="fk_conta_colaborador_conta", ondelete="CASCADE"),
        primary_key=True,
    )
    colaborador_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey(
            "colaboradores.colaborador_id",
            name="fk_conta_colaborador_colaborador",
            ondelete="CASCADE",
        ),
        nullable=False,
        unique=True,
    )
