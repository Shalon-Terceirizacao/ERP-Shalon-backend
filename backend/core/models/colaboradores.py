"""Mapeamento da tabela existente `colaboradores` (PostgreSQL)."""

from sqlalchemy import CHAR, Column, Date, DateTime, Integer, Numeric, String, Text

from core.db import Base


class Colaborador(Base):
    __tablename__ = "colaboradores"

    colaborador_id = Column(Integer, primary_key=True)

    # Dados pessoais
    nome = Column(String(120))
    telefone = Column(String(20))
    data_nascimento = Column(Date)
    email = Column(String(100))
    cpf = Column(String(14))
    rg = Column(String(20))
    sexo = Column(CHAR(1))
    estado_civil = Column(String(20))
    nacionalidade = Column(String(20))
    nome_mae = Column(String(100))
    nome_pai = Column(String(100))
    raca_cor = Column(String(30))
    grau_instrucao = Column(String(50))
    tipo_deficiencia = Column(String(50))
    cidade_origem = Column(String(100))
    linkedin = Column(String(200))

    # Endereço
    cep = Column(String(10))
    logradouro = Column(String(150))
    numero = Column(String(10))
    complemento = Column(String(100))
    bairro = Column(String(100))
    cidade = Column(String(100))
    estado = Column(String(2))

    # Vínculo
    data_admissao = Column(Date)
    data_demissao = Column(Date)
    cargo = Column(String(100))
    cargo_id = Column(Integer)
    # `departamento` é a lotação de fato do colaborador e, na prática, aponta
    # para o posto/contrato: boa parte dos valores embute o número do contrato
    # ('ALEPE 077/2023'). É o campo preenchido (6964 de 6967) e o que a
    # listagem filtra.
    #
    # `codigo_departamento` NÃO é chave: 5 códigos apontam para nomes
    # diferentes (o código 999 cobre 15 nomes). Não use para agrupar.
    #
    # `centro_de_custo` está 100% nulo no banco, e a tabela centro_de_custo
    # está vazia — não serve para filtrar nada hoje.
    departamento = Column(String(100))
    codigo_departamento = Column(String(20))
    centro_de_custo = Column(String(100))
    tipo_contrato = Column(String(100))
    carga_horaria_semanal = Column(Integer)
    horario_trabalho = Column(String(50))
    salario_base = Column(Numeric(12, 2))
    tipo_salario = Column(String(20))
    data_alteracao_salario = Column(Date)
    beneficios = Column(Text)

    # Códigos da folha de origem
    codigo_funcionario = Column(String(20))
    codigo_empresa = Column(String(20))
    codigo_gestor = Column(String(20))

    # Dados bancários
    banco = Column(String(50))
    agencia = Column(String(30))
    conta = Column(String(20))
    tipo_conta = Column(String(50))
    pix_chave = Column(String(100))

    # Contato de emergência
    contato_emergencia_nome = Column(String(50))
    contato_emergencia_telefone = Column(String(30))
    contato_emergencia_parentesco = Column(String(30))

    # Situação e controle
    situacao = Column(String(20))
    data_ultima_avaliacao = Column(Date)
    data_exame_medico = Column(Date)
    validade_cnh = Column(Date)
    observacoes = Column(Text)
    criado_em = Column(DateTime)
    criado_por = Column(String(100))
    atualizado_em = Column(DateTime)
    atualizado_por = Column(String(100))

    def __repr__(self):
        # Não expõe CPF nem outros dados pessoais em logs.
        return f"<Colaborador id={self.colaborador_id}>"
