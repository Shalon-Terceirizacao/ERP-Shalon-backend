"""Models de contratos, órgãos, termos aditivos e tabelas de apoio.

Espelha migrations/003_contratos_remodelagem.sql.

A vigência ATUAL de um contrato não está em `data_inicio`/`data_fim`: essas
colunas guardam a vigência original. A atual vem do último termo aditivo —
leia pela view `vw_contratos_vigencia` (model `ContratoVigencia`).
"""

import uuid
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CHAR,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship

from core.db import Base

# Importado para registrar `Clientes` no mapper: `Orgao.cliente` resolve a
# classe por nome e o CNPJ do contratante é lido por essa relação.
from core.models.clientes import Clientes  # noqa: F401

# ENCERRADO encerra o contrato antes do fim do período (rescisão); os demais
# são marcação de renovação. Ver migration 005 e modules/contratos/regras.py.
SITUACOES_MANUAIS = ("EM RENOVAÇÃO", "RENOVADO", "EM FINALIZAÇÃO", "ENCERRADO")
STATUS_CONTRATO = ("ATIVO", "ENCERRADO", "SUSPENSO", "CANCELADO")
ESFERAS = ("FEDERAL", "ESTADUAL", "MUNICIPAL", "PRIVADO")
# Duas dimensões independentes do termo, como no sistema de origem (ver
# migration 008). Fundidas num campo só, "termo de apostilamento cujo objeto é
# prorrogação" ficava inexpressável.
#
# TIPOS_TERMO  = que instrumento é
# OBJETOS_TERMO = para que serve
TIPOS_TERMO = ("ADITIVO", "APOSTILAMENTO")

OBJETOS_TERMO = (
    # Altera a vigência do contrato ao ser gravado.
    "PRORROGACAO",
    # Prorrogação além do prazo comum da lei, que a própria lei permite em
    # caráter excepcional. Alarga também o limite de vigência, e é procurado
    # por nome pela regra de limite — por isso é valor próprio, não descrição.
    "PRORROGACAO_EXCEPCIONAL",
    "REPACTUACAO",
    "REAJUSTE",
    "ACRESCIMO",
    "SUPRESSAO",
    "RETIFICACAO",
    "OUTRO",
)

# Os objetos que movem o período vigente do contrato ao serem gravados.
OBJETOS_QUE_PRORROGAM = ("PRORROGACAO", "PRORROGACAO_EXCEPCIONAL")

# Itens do contrato: POSTO cobra por posto/mês, HORA cobra por hora.
TIPOS_ITEM = ("POSTO", "HORA")
TURNOS = ("DIURNO", "NOTURNO")

# Status de repactuação em que não se espera CCT: suprimem o aviso de
# sindicato não informado.
STATUS_SEM_CCT = ("SEM CCT", "NÃO REAJUSTA")


class Lei(Base):
    """Regime legal do contrato: define o teto de prorrogação."""

    __tablename__ = "leis"

    lei_id = Column(SmallInteger, primary_key=True)
    codigo = Column(String(15), nullable=False, unique=True)
    nome = Column(String(60), nullable=False)
    prazo_meses = Column(SmallInteger)
    excepcional_meses = Column(SmallInteger, nullable=False, default=0)

    def __repr__(self):
        return f"<Lei {self.codigo}>"


class Sindicato(Base):
    """Sindicato da categoria; `data_base` é o mês da CCT."""

    __tablename__ = "sindicatos"

    sindicato_id = Column(SmallInteger, primary_key=True)
    nome = Column(String(40), nullable=False, unique=True)
    data_base = Column(SmallInteger)

    def __repr__(self):
        return f"<Sindicato {self.nome}>"


class Orgao(Base):
    """Quem demanda o contrato.

    Vários órgãos podem dividir o mesmo CNPJ (cliente): a Prefeitura do Recife
    tem 7 secretarias no mesmo CNPJ. `esfera` não é `clientes.ambito`, que
    guarda o ente mantenedor.
    """

    __tablename__ = "orgaos"

    orgao_id = Column(Integer, primary_key=True)
    cliente_id = Column(
        UUID(as_uuid=True),
        ForeignKey("clientes.cliente_id", ondelete="RESTRICT"),
        nullable=False,
    )
    nome = Column(String(150), nullable=False)
    esfera = Column(String(10), nullable=False)
    uf = Column(CHAR(2), nullable=False)
    cidade = Column(String(60), nullable=False)
    ativo = Column(Boolean, nullable=False, default=True)
    criado_em = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

    contratos = relationship("Contratos", back_populates="orgao")
    # O CNPJ do contratante fica em `clientes`: a regra que confere o formato
    # do CNPJ lê por aqui (contrato -> orgao -> cliente).
    cliente = relationship("Clientes")

    __table_args__ = (
        UniqueConstraint("cliente_id", "nome", name="uq_orgao_cliente_nome"),
        CheckConstraint(
            "esfera IN ('FEDERAL', 'ESTADUAL', 'MUNICIPAL', 'PRIVADO')",
            name="chk_orgao_esfera",
        ),
    )

    def __repr__(self):
        return f"<Orgao id={self.orgao_id} nome={self.nome!r}>"


class Contratos(Base):
    """Contrato.

    `data_inicio`/`data_fim` são a vigência ORIGINAL. Para a vigência atual use
    `ContratoVigencia` (view vw_contratos_vigencia). `data_fim` é nulo nos
    contratos da carga inicial que já estavam prorrogados: o fim da vigência
    original não constava na origem.
    """

    __tablename__ = "contratos"

    contrato_id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)

    # Partes
    cliente_id = Column(
        UUID(as_uuid=True),
        ForeignKey("clientes.cliente_id", ondelete="CASCADE"),
        nullable=False,
    )
    orgao_id = Column(Integer, ForeignKey("orgaos.orgao_id"), nullable=False)

    # Identificação
    # VARCHAR(60) desde a 005: números como '4801.4024/2024' (Prefeitura do
    # Recife) não cabem em 20.
    numero_contrato = Column(String(60), nullable=False)
    contrato_analit = Column(String(60))
    processo_licitatorio = Column(String(150))
    ordem_servico = Column(String(50))
    objeto = Column(Text)
    descricao = Column(Text)

    # Regime
    lei_id = Column(SmallInteger, ForeignKey("leis.lei_id"), nullable=False)
    sindicato_id = Column(SmallInteger, ForeignKey("sindicatos.sindicato_id"))
    cct_faturada = Column(String(10))

    # Vigência original
    data_inicio = Column(Date, nullable=False)
    data_fim = Column(Date)
    limite_vigencia = Column(Date)

    # Local de prestação
    cidade_servico = Column(String(60))
    endereco_servico = Column(String(150))

    # Situação
    status_contrato = Column(String(20), nullable=False, default="ATIVO")
    situacao_manual = Column(String(20))
    # TEXT desde a 005.
    observacao_vigencia = Column(Text)
    assinado = Column(Boolean, nullable=False, default=False)

    # Valores
    #
    # O valor do contrato é DERIVADO: é a soma de `itens`. `valor_global_mensal`
    # só é preenchido quando o valor contratado não corresponde a essa soma —
    # use regras.mensal(contrato), nunca estas colunas diretamente.
    valor_global_mensal = Column(Numeric(15, 2))
    # Gravados pela carga inicial; mantidos para leitura existente e previstos
    # para remoção numa migration posterior (ver 005).
    valor_mensal = Column(Numeric(15, 2))
    valor_anual = Column(Numeric(15, 2))

    # Garantia
    apolice_seguro_garantia_numero = Column(String)
    apolice_seguro_garantia_vigencia = Column(String)
    vinculo_apolice = Column(String)

    # Controle
    observacoes = Column(Text)
    origem_carga = Column(String(60))
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = Column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    orgao = relationship("Orgao", back_populates="contratos")
    lei = relationship("Lei")
    sindicato = relationship("Sindicato")
    termos = relationship(
        "TermoAditivo",
        back_populates="contrato",
        cascade="all, delete-orphan",
        order_by="TermoAditivo.sequencia",
    )
    repactuacoes = relationship(
        "Repactuacao", back_populates="contrato", cascade="all, delete-orphan"
    )
    contatos = relationship(
        "ContatoContrato", back_populates="contrato", cascade="all, delete-orphan"
    )
    itens = relationship(
        "ItemContrato",
        back_populates="contrato",
        cascade="all, delete-orphan",
        order_by="(ItemContrato.ordem, ItemContrato.item_id)",
    )
    notas = relationship(
        "NotaImportacaoContrato", cascade="all, delete-orphan"
    )

    __table_args__ = (
        UniqueConstraint("orgao_id", "numero_contrato", name="uq_contrato_orgao_numero"),
        CheckConstraint(
            "status_contrato IN ('ATIVO', 'ENCERRADO', 'SUSPENSO', 'CANCELADO')",
            name="chk_contrato_status",
        ),
        CheckConstraint(
            "situacao_manual IS NULL OR situacao_manual IN ("
            + ", ".join(f"'{s}'" for s in SITUACOES_MANUAIS)
            + ")",
            name="chk_contrato_situacao_manual",
        ),
        Index("idx_contratos_orgao", "orgao_id"),
    )

    def __repr__(self):
        return f"<Contrato {self.numero_contrato} orgao={self.orgao_id}>"


class _ListaReferencia(Base):
    """Base das listas de referência dos itens (nome único)."""

    __abstract__ = True

    # Tamanho é redefinido em cada subclasse: 100 (funcao), 60
    # (complemento) e 40 (jornada), iguais aos limites da carga.
    nome = Column(String(100), nullable=False, unique=True)
    ativo = Column(Boolean, nullable=False, default=True)
    criado_em = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

    def __str__(self):
        return self.nome or ""


class Funcao(_ListaReferencia):
    __tablename__ = "funcoes"

    funcao_id = Column(Integer, primary_key=True)

    def __repr__(self):
        return f"<Funcao {self.nome!r}>"


class Complemento(_ListaReferencia):
    """Complemento da função (tabela `complementos_funcao`)."""

    __tablename__ = "complementos_funcao"

    complemento_id = Column(Integer, primary_key=True)
    nome = Column(String(60), nullable=False, unique=True)

    def __repr__(self):
        return f"<Complemento {self.nome!r}>"


class Jornada(_ListaReferencia):
    __tablename__ = "jornadas"

    jornada_id = Column(Integer, primary_key=True)
    nome = Column(String(40), nullable=False, unique=True)
    # 12x36: o normal são 2 funcionários por posto.
    revezamento = Column(Boolean, nullable=False, default=False)

    def __repr__(self):
        return f"<Jornada {self.nome!r}>"


class ItemContrato(Base):
    """Uma função contratada: o contrato é composto por estes itens.

    `tipo` decide quais colunas valem:
      POSTO -> postos, funcionarios          (quantidade é sempre nula)
      HORA  -> quantidade (horas/mês)        (postos/funcionarios sempre nulos)

    Campos vazios são permitidos de propósito: dado incompleto é aceito na
    gravação e reportado como divergência, não recusado (ver migration 005 e
    modules/contratos/regras.py).
    """

    __tablename__ = "itens_contrato"

    item_id = Column(Integer, primary_key=True)
    contrato_id = Column(
        UUID(as_uuid=True),
        ForeignKey("contratos.contrato_id", ondelete="CASCADE"),
        nullable=False,
    )

    tipo_cobranca = Column(String(6), nullable=False, default="POSTO")
    funcao_id = Column(Integer, ForeignKey("funcoes.funcao_id"))
    complemento_id = Column(Integer, ForeignKey("complementos_funcao.complemento_id"))
    jornada_id = Column(Integer, ForeignKey("jornadas.jornada_id"))
    turno = Column(String(8))

    postos = Column(Integer)
    funcionarios = Column(Integer)
    horas_mes = Column(Numeric(12, 2))
    valor_unitario = Column(Numeric(14, 2))

    ordem = Column(Integer, nullable=False, default=0)
    origem_carga = Column(String(60))
    criado_em = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    atualizado_em = Column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    contrato = relationship("Contratos", back_populates="itens")
    funcao = relationship("Funcao")
    complemento = relationship("Complemento")
    jornada = relationship("Jornada")

    __table_args__ = (
        CheckConstraint(
            "tipo_cobranca IN ('POSTO', 'HORA')", name="chk_item_tipo_cobranca"
        ),
        CheckConstraint(
            "turno IS NULL OR turno IN ('DIURNO', 'NOTURNO')", name="chk_item_turno"
        ),
        CheckConstraint(
            "(tipo_cobranca = 'POSTO' AND horas_mes IS NULL) OR "
            "(tipo_cobranca = 'HORA' AND postos IS NULL AND funcionarios IS NULL)",
            name="chk_item_por_tipo",
        ),
        Index("idx_itens_contrato", "contrato_id", "ordem", "item_id"),
    )

    @property
    def valor_mensal(self):
        """POSTO: postos x unitário. HORA: horas/mês x unitário. None sem unitário."""
        if self.valor_unitario is None:
            return None
        if self.tipo_cobranca == "POSTO":
            return Decimal(self.postos or 0) * self.valor_unitario
        if self.tipo_cobranca == "HORA":
            return (self.horas_mes or Decimal(0)) * self.valor_unitario
        return None

    @property
    def valor_anual(self):
        mensal = self.valor_mensal
        return None if mensal is None else mensal * 12

    def __str__(self):
        partes = [str(x) for x in (self.funcao, self.complemento, self.jornada) if x]
        return " · ".join(partes) or "(sem função)"

    def __repr__(self):
        return f"<ItemContrato id={self.item_id} contrato={self.contrato_id}>"


class EventoContrato(Base):
    """Linha do tempo do contrato: contatos, protocolos, ofícios, termos.

    `tipo` é vocabulário aberto (CONTATO, PROTOCOLO, OFÍCIO, REUNIÃO,
    NOTIFICAÇÃO, OBSERVAÇÃO, TERMO) e não tem CHECK, como na origem.
    `automatico` marca o que o sistema registrou sozinho.
    """

    __tablename__ = "eventos_contrato"

    evento_id = Column(Integer, primary_key=True)
    contrato_id = Column(
        UUID(as_uuid=True),
        ForeignKey("contratos.contrato_id", ondelete="CASCADE"),
        nullable=False,
    )
    data = Column(Date, nullable=False)
    tipo = Column(String(40), nullable=False)
    descricao = Column(Text, nullable=False)
    contato = Column(String(150))
    proximo_passo = Column(String(300))
    data_retorno = Column(Date)
    automatico = Column(Boolean, nullable=False, default=False)
    registrado_por = Column(String(120))
    criado_em = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

    __table_args__ = (Index("idx_eventos_contrato", "contrato_id", "data"),)

    def __repr__(self):
        return f"<EventoContrato id={self.evento_id} tipo={self.tipo!r}>"


class AvisoConferidoContrato(Base):
    """AVISO calculado que alguém deu por conferido.

    A identidade é o TEXTO do aviso, não um id de regra: se o dado mudar, o
    texto muda e o aviso reaparece sozinho. Só AVISO entra aqui; ERRO nunca se
    dá por conferido.
    """

    __tablename__ = "avisos_conferidos_contrato"

    aviso_id = Column(Integer, primary_key=True)
    contrato_id = Column(
        UUID(as_uuid=True),
        ForeignKey("contratos.contrato_id", ondelete="CASCADE"),
        nullable=False,
    )
    texto = Column(Text, nullable=False)
    conferido_por = Column(String(120))
    conferido_em = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

    __table_args__ = (
        UniqueConstraint(
            "contrato_id", "texto", name="uq_aviso_conferido_contrato_texto"
        ),
    )

    def __repr__(self):
        return f"<AvisoConferidoContrato id={self.aviso_id}>"


class TermoAditivo(Base):
    """Termo aditivo do contrato (1:N).

    Duas dimensões: `tipo` é o instrumento (ADITIVO/APOSTILAMENTO) e `objeto`
    é para que serve. Ver migration 008.

    O período (`vigencia_inicio`/`vigencia_fim`) é OPCIONAL: só a prorrogação o
    preenche. Termo de repactuação, acréscimo ou supressão não mexe na
    vigência. Ver migration 009.

    A vigência atual do contrato é a do termo com maior `vigencia_fim` **entre
    os que o têm** — gravar uma prorrogação move a vigência sem escrever nada
    em `contratos`.

    `historico_incompleto` marca os termos criados pela carga inicial, em que
    o período vigente é confiável mas os termos anteriores não foram
    cadastrados por não constarem na origem.
    """

    __tablename__ = "termos_aditivos"

    termo_id = Column(Integer, primary_key=True)
    contrato_id = Column(
        UUID(as_uuid=True),
        ForeignKey("contratos.contrato_id", ondelete="CASCADE"),
        nullable=False,
    )
    sequencia = Column(SmallInteger, nullable=False)
    numero = Column(String(30))
    # Que instrumento é: ADITIVO ou APOSTILAMENTO.
    tipo = Column(String(20), nullable=False)
    # Para que serve. PRORROGACAO e PRORROGACAO_EXCEPCIONAL movem a vigência do
    # contrato ao serem gravadas. Era texto livre (sempre nulo) antes da 008.
    objeto = Column(String(25), nullable=False)

    # Nulos (juntos) nos termos que não mexem na vigência: repactuação,
    # acréscimo, supressão. Ver migration 009.
    vigencia_inicio = Column(Date)
    vigencia_fim = Column(Date)
    data_assinatura = Column(Date)

    valor_mensal = Column(Numeric(15, 2))
    valor_anual = Column(Numeric(15, 2))
    percentual_reajuste = Column(Numeric(7, 4))

    justificativa = Column(Text)
    observacao = Column(Text)

    historico_incompleto = Column(Boolean, nullable=False, default=False)
    assinado = Column(Boolean, nullable=False, default=False)
    origem_carga = Column(String(60))
    criado_em = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    atualizado_em = Column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    contrato = relationship("Contratos", back_populates="termos")

    __table_args__ = (
        UniqueConstraint("contrato_id", "sequencia", name="uq_termo_contrato_sequencia"),
        CheckConstraint("sequencia > 0", name="chk_termo_sequencia"),
        CheckConstraint("vigencia_fim >= vigencia_inicio", name="chk_termo_vigencia"),
        # Meio período não diz nada: ou o termo tem período, ou não tem.
        CheckConstraint(
            "(vigencia_inicio IS NULL AND vigencia_fim IS NULL) OR "
            "(vigencia_inicio IS NOT NULL AND vigencia_fim IS NOT NULL)",
            name="chk_termo_periodo_completo",
        ),
        CheckConstraint(
            "tipo IN (" + ", ".join(f"'{v}'" for v in TIPOS_TERMO) + ")",
            name="chk_termo_tipo",
        ),
        CheckConstraint(
            "objeto IN (" + ", ".join(f"'{v}'" for v in OBJETOS_TERMO) + ")",
            name="chk_termo_objeto",
        ),
        Index("idx_termos_contrato", "contrato_id"),
    )

    def __repr__(self):
        return (
            f"<TermoAditivo contrato={self.contrato_id} seq={self.sequencia} "
            f"{self.tipo}/{self.objeto}>"
        )


class Repactuacao(Base):
    """Repactuação por ano de CCT (uma por contrato + ano)."""

    __tablename__ = "repactuacoes"

    repactuacao_id = Column(Integer, primary_key=True)
    contrato_id = Column(
        UUID(as_uuid=True),
        ForeignKey("contratos.contrato_id", ondelete="CASCADE"),
        nullable=False,
    )
    ano_cct = Column(SmallInteger, nullable=False)
    status = Column(String(30), nullable=False)
    data_protocolo = Column(Date)
    observacao = Column(Text)
    criado_em = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

    contrato = relationship("Contratos", back_populates="repactuacoes")

    __table_args__ = (
        UniqueConstraint("contrato_id", "ano_cct", name="uq_repactuacao_contrato_ano"),
    )

    def __repr__(self):
        return f"<Repactuacao contrato={self.contrato_id} ano={self.ano_cct}>"


class ContatoContrato(Base):
    """Contato do contrato (gestor, fiscal, preposto)."""

    __tablename__ = "contatos_contrato"

    contato_id = Column(Integer, primary_key=True)
    contrato_id = Column(
        UUID(as_uuid=True),
        ForeignKey("contratos.contrato_id", ondelete="CASCADE"),
        nullable=False,
    )
    nome = Column(String(80), nullable=False)
    papel = Column(String(20), nullable=False, default="GESTOR")
    telefone = Column(String(40))
    email = Column(String(120))
    ativo = Column(Boolean, nullable=False, default=True)
    criado_em = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

    contrato = relationship("Contratos", back_populates="contatos")

    def __repr__(self):
        return f"<ContatoContrato id={self.contato_id} papel={self.papel}>"


class NotaImportacaoContrato(Base):
    """Divergência sinalizada pela origem, pendente de conferência humana."""

    __tablename__ = "notas_importacao_contrato"

    nota_id = Column(Integer, primary_key=True)
    contrato_id = Column(
        UUID(as_uuid=True),
        ForeignKey("contratos.contrato_id", ondelete="CASCADE"),
        nullable=False,
    )
    aba = Column(String(30), nullable=False)
    texto = Column(Text, nullable=False)
    conferida = Column(Boolean, nullable=False, default=False)
    conferida_em = Column(DateTime(timezone=True))
    conferida_por = Column(String(120))
    criado_em = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

    def __repr__(self):
        return f"<NotaImportacao id={self.nota_id} conferida={self.conferida}>"


class DepartamentoContrato(Base):
    """De-para do texto livre `colaboradores.departamento` para o contrato.

    Substituto temporário do vínculo real (`alocacoes` -> `postos_trabalho`),
    que exige `cargos` populada e não existe ainda. Ver migration 007.

    A chave é o texto EXATO do cadastro, erro de digitação inclusive. Vários
    departamentos apontam para o mesmo contrato; cada departamento aponta para
    um só.

    `confirmado=False` significa derivado por
    `scripts/gerar_depara_departamento.py`, não conferido por pessoa. Quem
    expõe esses dados precisa informar a cobertura junto do resultado.
    """

    __tablename__ = "departamento_contrato"

    departamento = Column(String(100), primary_key=True)
    contrato_id = Column(
        UUID(as_uuid=True),
        ForeignKey("contratos.contrato_id", ondelete="CASCADE"),
        nullable=False,
    )
    confirmado = Column(Boolean, nullable=False, default=False)
    origem = Column(String(60))
    conferido_por = Column(String(120))
    conferido_em = Column(DateTime(timezone=True))
    observacao = Column(Text)
    criado_em = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    atualizado_em = Column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    contrato = relationship("Contratos")

    __table_args__ = (
        CheckConstraint(
            "confirmado IS FALSE OR "
            "(conferido_por IS NOT NULL AND btrim(conferido_por) <> '')",
            name="chk_depara_confirmado_tem_autor",
        ),
        CheckConstraint(
            "btrim(departamento) <> ''",
            name="chk_depara_departamento_nao_vazio",
        ),
        Index("idx_depara_contrato", "contrato_id"),
    )

    def __repr__(self):
        return (
            f"<DepartamentoContrato {self.departamento!r} -> "
            f"{self.contrato_id} confirmado={self.confirmado}>"
        )


class ContratoVigencia(Base):
    """View vw_contratos_vigencia: vigência atual de cada contrato.

    Somente leitura. `origem_vigencia` diz se a vigência veio do contrato
    original ou de um termo aditivo.
    """

    __tablename__ = "vw_contratos_vigencia"

    contrato_id = Column(UUID(as_uuid=True), primary_key=True)
    numero_contrato = Column(String(60))
    orgao_id = Column(Integer)
    orgao_nome = Column(String(150))
    cliente_id = Column(UUID(as_uuid=True))
    status_contrato = Column(String(20))
    situacao_manual = Column(String(20))
    vigencia_original_inicio = Column(Date)
    vigencia_original_fim = Column(Date)
    vigencia_inicio = Column(Date)
    vigencia_fim = Column(Date)
    limite_vigencia = Column(Date)
    origem_vigencia = Column(String(13))
    termo_id = Column(Integer)
    termo_sequencia = Column(SmallInteger)
    historico_incompleto = Column(Boolean)
    dias_para_vencer = Column(Integer)
    valor_mensal_vigente = Column(Numeric(15, 2))

    def __repr__(self):
        return f"<ContratoVigencia {self.numero_contrato} ate={self.vigencia_fim}>"


class ContratoValores(Base):
    """View vw_contratos_valores: valores derivados do contrato.

    Somente leitura. Existe para somar, ordenar e paginar por valor sem
    carregar os itens de todos os contratos na aplicação.

    `valor_mensal` é `valor_global_mensal` quando preenchido e a soma dos itens
    caso contrário — a mesma regra de `modules.contratos.regras.mensal()`. As
    duas implementações precisam continuar concordando; há teste que compara as
    duas sobre os mesmos dados.
    """

    __tablename__ = "vw_contratos_valores"

    contrato_id = Column(UUID(as_uuid=True), primary_key=True)
    valor_mensal = Column(Numeric(15, 2))
    valor_anual = Column(Numeric(15, 2))
    postos = Column(Integer)
    funcionarios = Column(Integer)
    soma_itens = Column(Numeric(15, 2))
    valor_global_mensal = Column(Numeric(15, 2))
    qtd_itens = Column(Integer)

    def __repr__(self):
        return f"<ContratoValores contrato={self.contrato_id} mensal={self.valor_mensal}>"
