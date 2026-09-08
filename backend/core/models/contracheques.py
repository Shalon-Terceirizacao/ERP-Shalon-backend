import uuid
from sqlalchemy import (Column, String, LargeBinary ,Boolean, Date, DateTime, Text, func, Integer, ForeignKey)
from core.db import Base
from sqlalchemy.dialects.postgresql import UUID, VARCHAR, JSONB




class contracheques(Base):
    __tablename__="contra_cheques"

    contra_cheque_id      = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    colaborador_id = Column(
        Integer,
        ForeignKey(
            "colaboradores.colaborador_id",
            name="fk_colaborador_contra_cheque",
            ondelete="CASCADE",
        ),
        nullable=False,
    )
    vigencia_mes =      Column(Integer, nullable=False)
    vigencia_ano =     Column(Integer, nullable=False)
    metadados = Column(JSONB, nullable=True)
    pdf  = Column(LargeBinary, nullable=True)
