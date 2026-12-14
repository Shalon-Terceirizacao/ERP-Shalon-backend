# AGENTS.md — Shalon API

## 1. Contexto do projeto

Esta é a API backend do sistema Shalon.

A API é responsável por fornecer os serviços utilizados pelo sistema web e pelo aplicativo mobile, incluindo:

* Autenticação;
* Colaboradores;
* Contra-cheques;
* Documentos;
* Clientes;
* Contratos;
* Fornecedores;
* Financeiro;
* Operacional;
* Jurídico;
* Departamento Pessoal;
* Outras funcionalidades do ERP.

O backend deve priorizar:

* Código simples;
* Manutenibilidade;
* Segurança;
* Separação de responsabilidades;
* Reutilização;
* Testabilidade;
* Baixo acoplamento.

Evitar complexidade desnecessária.

---

# 2. Stack

## Backend

* Python
* Flask
* SQLAlchemy
* PostgreSQL
* JWT para autenticação
* JSON como formato padrão de comunicação

## Banco de dados

PostgreSQL.

O banco pode estar hospedado remotamente.

Nunca assumir que arquivos locais estão disponíveis no servidor PostgreSQL.

---

# 3. Arquitetura

Utilizar separação de responsabilidades.

Preferir uma estrutura semelhante a:

```text
app/
├── __init__.py
│
├── routes/
│   ├── auth.py
│   ├── colaboradores.py
│   ├── contra_cheques.py
│   └── ...
│
├── models/
│   ├── colaborador.py
│   ├── contra_cheque.py
│   └── ...
│
├── services/
│   ├── auth_service.py
│   ├── colaborador_service.py
│   ├── contra_cheque_service.py
│   └── ...
│
├── schemas/
│   ├── auth.py
│   ├── colaborador.py
│   └── ...
│
├── extensions/
│   └── ...
│
├── utils/
│   ├── security.py
│   └── ...
│
└── config/
    └── ...
```

A estrutura existente do projeto deve ser respeitada.

Antes de criar uma nova pasta ou camada, verificar se já existe uma equivalente.

Não reorganizar o projeto inteiro para implementar uma funcionalidade pequena.

---

# 4. Rotas

As rotas devem possuir responsabilidade limitada.

A rota deve ser responsável principalmente por:

1. Receber a requisição;
2. Validar/interpretar os dados recebidos;
3. Chamar o service apropriado;
4. Retornar a resposta HTTP.

Evitar colocar regras de negócio complexas diretamente dentro da rota.

Evitar:

```python
@app.route("/contra-cheques")
def listar():
    # dezenas de linhas de regra de negócio
    # queries
    # validações
    # processamento
    # transformação
```

Preferir:

```python
@app.route("/contra-cheques", methods=["GET"])
def listar():
    dados = contra_cheque_service.listar(...)
    return jsonify(dados), 200
```

---

# 5. REST

Utilizar HTTP de forma consistente.

Preferir:

```text
GET     /colaboradores
GET     /colaboradores/{id}

POST    /colaboradores

PUT     /colaboradores/{id}
PATCH   /colaboradores/{id}

DELETE  /colaboradores/{id}
```

Para recursos relacionados:

```text
GET /colaboradores/{id}/contra-cheques
GET /contra-cheques/{id}
GET /contra-cheques/{id}/pdf
```

Evitar endpoints como:

```text
/getColaborador
/listarColaboradores
/criarColaborador
/deletarColaborador
```

quando uma estrutura REST equivalente for adequada.

---

# 6. Métodos HTTP

Utilizar:

### GET

Para consulta.

```text
GET /colaboradores
GET /colaboradores/10
```

### POST

Para criação.

```text
POST /colaboradores
```

### PUT

Para substituição completa de um recurso quando necessário.

### PATCH

Para alteração parcial.

### DELETE

Para exclusão.

---

# 7. Status HTTP

Utilizar códigos HTTP apropriados.

## Sucesso

```text
200 OK
```

Consulta ou alteração realizada com sucesso.

```text
201 Created
```

Recurso criado.

```text
204 No Content
```

Operação realizada sem conteúdo para retornar.

## Erros do cliente

```text
400 Bad Request
```

Requisição inválida.

```text
401 Unauthorized
```

Usuário não autenticado ou token inválido.

```text
403 Forbidden
```

Usuário autenticado, mas sem permissão.

```text
404 Not Found
```

Recurso inexistente.

```text
409 Conflict
```

Conflito, como registro duplicado.

```text
422 Unprocessable Entity
```

Dados semanticamente inválidos, quando esse padrão for adotado pelo projeto.

## Erros internos

```text
500 Internal Server Error
```

Erro inesperado no servidor.

---

# 8. Respostas JSON

As respostas da API devem possuir estrutura consistente.

Sucesso:

```json
{
    "data": {},
    "message": "Operação realizada com sucesso"
}
```

Lista:

```json
{
    "data": [],
    "message": "Registros encontrados"
}
```

Erro:

```json
{
    "error": {
        "code": "RESOURCE_NOT_FOUND",
        "message": "Colaborador não encontrado"
    }
}
```

Não retornar estruturas diferentes para o mesmo tipo de situação sem necessidade.

---

# 9. Validação

Dados recebidos pela API devem ser validados antes de serem utilizados.

Validar:

* Tipos;
* Campos obrigatórios;
* Tamanho;
* Formato;
* Valores permitidos;
* Relacionamentos;
* Arquivos enviados;
* Parâmetros de URL;
* Query parameters.

Nunca confiar que os dados enviados pelo cliente são válidos.

---

# 10. Query Parameters

Filtros devem utilizar query parameters.

Exemplo:

```text
GET /contra-cheques?colaborador_id=1
```

Ou:

```text
GET /contra-cheques?ano=2026&mes=9
```

Evitar criar endpoints diferentes para cada filtro.

Exemplo a evitar:

```text
/contra-cheques/colaborador/1
/contra-cheques/ano/2026
/contra-cheques/mes/9
```

quando query parameters forem suficientes.

---

# 11. Paginação

Endpoints que retornam grandes quantidades de dados devem utilizar paginação.

Exemplo:

```text
GET /colaboradores?page=1&per_page=20
```

Resposta:

```json
{
    "data": [],
    "pagination": {
        "page": 1,
        "per_page": 20,
        "total": 150,
        "pages": 8
    }
}
```

Não carregar milhares de registros desnecessariamente.

---

# 12. SQLAlchemy

Utilizar SQLAlchemy para acesso ao PostgreSQL.

Evitar SQL manual quando o ORM for suficiente.

Preferir:

```python
Colaborador.query.filter_by(
    colaborador_id=colaborador_id
).first()
```

ou o padrão de acesso utilizado pelo projeto.

SQL explícito pode ser utilizado quando houver uma justificativa técnica, como:

* Queries complexas;
* Performance;
* Recursos específicos do PostgreSQL;
* Operações em massa.

Nunca montar SQL utilizando concatenação de strings com dados fornecidos pelo usuário.

Nunca fazer:

```python
query = f"""
SELECT *
FROM colaboradores
WHERE nome = '{nome}'
"""
```

Utilizar parâmetros vinculados ou SQLAlchemy.

---

# 13. Transações

Operações que modificam múltiplos registros relacionados devem utilizar transações.

Exemplo:

```python
try:
    ...
    db.session.commit()
except Exception:
    db.session.rollback()
    raise
```

Evitar commits parciais.

Quando uma operação falhar, o estado do banco deve permanecer consistente.

---

# 14. Models

Models devem representar entidades do banco.

Exemplo:

```python
class ContraCheque(db.Model):

    __tablename__ = "contra_cheques"

    contra_cheque_id = db.Column(
        UUID(as_uuid=True),
        primary_key=True
    )

    colaborador_id = db.Column(
        db.Integer,
        nullable=False
    )
```

Relacionamentos devem ser utilizados quando fizer sentido.

Não colocar regras complexas de negócio no model sem necessidade.

---

# 15. Services

Regras de negócio devem preferencialmente ficar nos services.

Exemplo:

```python
def listar_contra_cheques(colaborador_id):
    ...
```

A rota não deve precisar conhecer detalhes da implementação do banco.

Exemplo:

```text
Route
  ↓
Service
  ↓
Repository/SQLAlchemy
  ↓
PostgreSQL
```

Quando o projeto não possuir repositories, não criar essa camada apenas por obrigação.

---

# 16. Autenticação

Endpoints protegidos devem exigir autenticação.

Exemplo conceitual:

```python
@jwt_required()
def listar():
    ...
```

Nunca confiar em um `colaborador_id` enviado pelo cliente para determinar a identidade do usuário autenticado.

Quando a operação for relacionada ao usuário autenticado, obter a identidade através do token.

Exemplo:

```python
current_user_id = get_jwt_identity()
```

e utilizar esse valor para autorização.

---

# 17. Autorização

Autenticação e autorização são conceitos diferentes.

Estar autenticado não significa necessariamente ter permissão para acessar determinado recurso.

Verificar:

* Usuário;
* Perfil;
* Permissões;
* Relação com o recurso;
* Regras específicas do módulo.

Um colaborador não deve conseguir consultar o contra-cheque de outro colaborador simplesmente alterando:

```text
/contra-cheques?colaborador_id=2
```

se a regra de negócio não permitir.

---

# 18. Contra-cheques

Contra-cheques possuem informações sensíveis e devem possuir proteção adequada.

A listagem deve retornar metadados, não o conteúdo binário do PDF.

Exemplo:

```text
GET /contra-cheques
```

Resposta:

```json
{
    "data": [
        {
            "contra_cheque_id": "...",
            "vigencia_mes": 8,
            "vigencia_ano": 2026
        }
    ]
}
```

O PDF deve ser recuperado separadamente:

```text
GET /contra-cheques/{id}/pdf
```

Não retornar `BYTEA` diretamente em JSON.

---

# 19. Upload de arquivos

Uploads devem utilizar:

```text
multipart/form-data
```

e não Base64 sem necessidade.

Para PDFs:

```python
arquivo = request.files.get("pdf")
```

Validar:

* Existência;
* Extensão;
* MIME type;
* Tamanho;
* Conteúdo quando necessário.

Nunca confiar apenas na extensão:

```text
arquivo.pdf
```

não garante que o arquivo realmente seja um PDF.

---

# 20. BYTEA

Arquivos binários armazenados em PostgreSQL utilizando `BYTEA` devem ser manipulados como bytes.

Exemplo:

```python
pdf_bytes = arquivo.read()
```

Salvar:

```python
contra_cheque.pdf = pdf_bytes
```

Não converter para Base64 apenas para armazenar no PostgreSQL.

Para download:

```python
return Response(
    pdf_bytes,
    mimetype="application/pdf"
)
```

Não carregar arquivos binários durante endpoints de listagem.

---

# 21. Configurações e secrets

Nunca colocar no código:

* Senhas;
* JWT secrets;
* Database URLs;
* API keys;
* Tokens;
* Credenciais.

Utilizar variáveis de ambiente.

Exemplo:

```python
DATABASE_URL = os.getenv("DATABASE_URL")
JWT_SECRET_KEY = os.getenv("JWT_SECRET_KEY")
```

Nunca commitar arquivos contendo secrets.

---

# 22. Logs

Logs devem ser úteis para diagnóstico.

Não registrar informações sensíveis.

Evitar:

```python
print(password)
print(token)
print(pdf)
```

Nunca registrar:

* Senhas;
* JWTs;
* Dados bancários;
* CPF completo;
* Conteúdo de contra-cheques;
* Documentos pessoais;
* Arquivos binários.

---

# 23. Tratamento de exceções

Não utilizar:

```python
except:
    pass
```

Erros devem ser tratados de forma explícita.

Preferir:

```python
try:
    ...
except SpecificException as error:
    ...
```

Erros inesperados devem ser registrados adequadamente e retornar uma resposta genérica ao cliente.

Nunca retornar stack trace para o usuário em produção.

---

# 24. Rotas de upload

Para arquivos, considerar limites de tamanho.

Exemplo:

```python
app.config["MAX_CONTENT_LENGTH"] = 10 * 1024 * 1024
```

O limite deve ser definido de acordo com o tipo de arquivo e necessidade do sistema.

Arquivos grandes não devem ser carregados desnecessariamente em memória.

Quando o volume justificar, considerar processamento em streaming ou armazenamento externo.

---

# 25. Nomenclatura

Utilizar:

```python
snake_case
```

para Python.

Exemplo:

```python
listar_contra_cheques()
obter_colaborador()
criar_documento()
```

Classes:

```python
ContraCheque
Colaborador
Documento
```

Endpoints devem utilizar nomes de recursos no plural:

```text
/colaboradores
/contra-cheques
/documentos
/contratos
```

---

# 26. Documentação

Novas rotas devem possuir documentação suficiente para outro desenvolvedor entender:

* Método HTTP;
* Endpoint;
* Autenticação necessária;
* Parâmetros;
* Body;
* Resposta;
* Possíveis erros.

Exemplo:

```text
GET /contra-cheques

Autenticação:
Bearer JWT

Query:
ano: opcional
mes: opcional

Response:
200 OK
```

---

# 27. Antes de criar uma nova rota

Antes de implementar:

1. Procurar se já existe uma rota semelhante;
2. Verificar o model relacionado;
3. Verificar services existentes;
4. Verificar padrões de resposta;
5. Verificar autenticação;
6. Verificar permissões;
7. Verificar relacionamentos do banco;
8. Verificar se a rota realmente precisa existir.

Não criar endpoints duplicados.

---

# 28. Processo para criação de uma nova funcionalidade

Ao receber uma solicitação como:

> Criar uma rota para listar os contra-cheques.

seguir:

```text
1. Analisar models existentes
        ↓
2. Verificar estrutura das rotas
        ↓
3. Verificar autenticação
        ↓
4. Definir contrato da API
        ↓
5. Criar/ajustar service
        ↓
6. Criar rota
        ↓
7. Adicionar validações
        ↓
8. Adicionar tratamento de erros
        ↓
9. Criar testes
        ↓
10. Revisar implementação
```

---

# 29. Testes

Novas funcionalidades devem possuir testes quando a infraestrutura do projeto permitir.

Testar principalmente:

* Sucesso;
* Dados inválidos;
* Não autenticado;
* Sem permissão;
* Recurso inexistente;
* Conflitos;
* Erros do banco;
* Casos de borda.

Para uma rota:

```text
GET /contra-cheques
```

considerar pelo menos:

```text
✓ usuário autenticado
✓ usuário não autenticado
✓ colaborador existente
✓ colaborador inexistente
✓ nenhum contra-cheque
✓ vários contra-cheques
✓ filtros
✓ paginação
```

---

# 30. Não alterar código não relacionado

Ao implementar uma tarefa:

* Alterar somente o necessário;
* Não refatorar o projeto inteiro;
* Não atualizar dependências sem necessidade;
* Não alterar configurações sem justificativa;
* Não modificar endpoints existentes sem verificar impacto.

Se uma refatoração maior for necessária, informar antes de realizá-la.

---

# 31. Checklist antes de finalizar

Antes de considerar uma tarefa concluída:

* [ ] Rota implementada;
* [ ] Método HTTP correto;
* [ ] Validação implementada;
* [ ] Autenticação verificada;
* [ ] Autorização verificada;
* [ ] Service utilizado quando necessário;
* [ ] Tratamento de erros;
* [ ] Status HTTP correto;
* [ ] Resposta consistente;
* [ ] SQL seguro;
* [ ] Sem secrets no código;
* [ ] Testes executados;
* [ ] Type checking executado;
* [ ] Linter executado quando disponível;
* [ ] Git diff revisado.

---

# 32. Princípio geral

Ao implementar qualquer funcionalidade, seguir esta prioridade:

```text
Segurança
    ↓
Corretude
    ↓
Manutenibilidade
    ↓
Simplicidade
    ↓
Performance
```

Não adicionar complexidade antecipadamente.

Sempre preferir a solução mais simples que atenda corretamente ao requisito atual e permita evolução futura.

