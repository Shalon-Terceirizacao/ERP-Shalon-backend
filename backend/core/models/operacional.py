"""Models mínimos das tabelas operacionais usadas pelo dashboard.

Apenas as colunas consumidas pelas consultas de resumo; não substituem um
mapeamento completo dessas tabelas, caso venha a ser necessário no futuro.
"""

from sqlalchemy import Boolean, Column, Date, DateTime, Integer, String, Text
from sqlalchemy.dialects.postgresql import UUID

from core.db import Base


class FeriasColaborador(Base):
    __tablename__ = "ferias_colaborador"

    ferias_id = Column(Integer, primary_key=True)
    colaborador_id = Column(Integer, nullable=False)
    contrato_id = Column(UUID(as_uuid=True), nullable=False)
    data_inicio = Column(Date, nullable=False)
    data_fim = Column(Date, nullable=False)
    status_ferias = Column(String(30), nullable=False)


class Substituicao(Base):
    __tablename__ = "substituicoes"

    substituicao_id = Column(Integer, primary_key=True)
    colaborador_titular_id = Column(Integer, nullable=False)
    posto_id = Column(Integer, nullable=False)
    motivo_substituicao = Column(Text, nullable=False)
    data_inicio = Column(Date, nullable=False)
    data_fim = Column(Date, nullable=False)
    status_substituicao = Column(String(30), nullable=False)


class Alocacao(Base):
    __tablename__ = "alocacoes"

    alocacao_id = Column(Integer, primary_key=True)
    colaborador_id = Column(Integer, nullable=False)
    posto_id = Column(Integer, nullable=False)
    data_inicio = Column(Date, nullable=False)
    data_fim = Column(Date, nullable=True)
    status_alocacao = Column(String(30), nullable=False)


class PostoTrabalho(Base):
    __tablename__ = "postos_trabalho"

    posto_id = Column(Integer, primary_key=True)
    nome_posto = Column(String(100), nullable=False)
    ativo = Column(Boolean, nullable=False)
