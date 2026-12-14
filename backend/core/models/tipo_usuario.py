"""Mapeamento da tabela existente `tipo_usuario` (perfis de acesso).

Conteúdo atual do banco: (1, 'admin', 0), (2, 'rh', 2), (3, 'operacional', 3),
(4, 'financeiro', 4) e, após a migration 004, (5, 'colaborador', 5).

Atenção: os nomes desta tabela NÃO são os papéis que entram no JWT. O token usa
o mapa `ROLES` de core/users/service.py, que hoje traduz 2 -> "gerencia" e
3 -> "usuario". A divergência é anterior a este model e está registrada no
README; `tipo_id` é a fonte da verdade da FK, não o nome.
"""

from sqlalchemy import Column, Integer, String

from core.db import Base


class TipoUsuario(Base):
    __tablename__ = "tipo_usuario"

    tipo_id = Column(Integer, primary_key=True)
    nome_tipo = Column(String(30), nullable=False)
    nivel = Column(Integer, nullable=False)

    def __repr__(self):
        return f"<TipoUsuario id={self.tipo_id} nome={self.nome_tipo}>"
