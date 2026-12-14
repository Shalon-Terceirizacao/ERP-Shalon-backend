"""Mapeamento da tabela existente `prestador_servico` (PostgreSQL).

A tabela já existe no banco e é referenciada por
`designacoes_substituicoes.prestador_id` (FK), onde um prestador pode assumir
uma substituição no lugar de um colaborador — o CHECK `chk_tipo_substituto`
daquela tabela exige exatamente um dos dois.

Constraints aplicados pelo PostgreSQL e não replicados aqui (o model apenas
espelha a tabela; a validação equivalente fica no service):

- `chk_cpf_prestador`: CHECK (cpf IS NULL OR cpf ~ '^[0-9]{11}$') — CPF é
  gravado somente com os 11 dígitos, sem máscara.
- `prestador_servico_cpf_key`: UNIQUE (cpf).
- `prestador_id` tem DEFAULT gen_random_uuid() no banco; o default Python
  abaixo mantém o mesmo comportamento sem depender do servidor.

Não existe coluna de atualização (`atualizado_em`) nem de autoria: edições não
deixam rastro na própria linha.
"""

import uuid

from sqlalchemy import Boolean, Column, DateTime, String, Uuid, func

from core.db import Base


class PrestadorServico(Base):
    __tablename__ = "prestador_servico"

    # `Uuid` usa o tipo uuid nativo no PostgreSQL e CHAR(32) nos bancos que não
    # têm o tipo (SQLite dos testes), sem mudar o valor visto pela aplicação.
    prestador_id = Column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)

    # Identificação
    nome_prestador = Column(String(100), nullable=False)
    cpf = Column(String(11), unique=True)
    telefone = Column(String(30))
    endereco = Column(String(255))

    # Dados de pagamento
    chave_pix = Column(String(100))
    nome_banco = Column(String(50))
    conta_bancaria = Column(String(30))

    # Situação e controle
    ativo = Column(Boolean, nullable=False, default=True)
    criado_em = Column(DateTime, nullable=False, server_default=func.now())

    def __repr__(self):
        # Não expõe CPF, chave PIX nem conta bancária em logs.
        return f"<PrestadorServico id={self.prestador_id}>"
