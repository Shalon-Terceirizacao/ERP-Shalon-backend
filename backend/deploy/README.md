# deploy/

Units systemd para rodar a API com gunicorn.

| arquivo | máquina | usuário | diretório |
|---|---|---|---|
| `erp-shalon-prod.service` | servidor | `root` | `/root/projetos/backend/backend` |
| `erp-shalon-dev.service` | desenvolvimento | `ti-shalon` | `/home/ti-shalon/Documentos/ERP-Shalon-backend/backend` |

Os dois instalam com o **mesmo nome de serviço**, `erp-shalon`, para que
`systemctl status erp-shalon` e `journalctl -u erp-shalon -f` funcionem igual
nas duas máquinas:

```bash
sudo cp deploy/erp-shalon-prod.service /etc/systemd/system/erp-shalon.service
sudo systemctl daemon-reload
sudo systemctl enable --now erp-shalon
```

Trocando `prod` por `dev` conforme a máquina.

## O que difere, e o que não

Difere: caminhos, `User`/`Group` e `Restart` (`always` em prod, `on-failure` em
dev, para não entrar em laço enquanto se mexe no código).

Não difere: a configuração do gunicorn, que vem de `gunicorn_config.py` nas
duas. Rodar dev com menos workers que prod esconderia problema de concorrência
justamente onde ele aparece.

Para conferir que a diferença é só essa:

```bash
diff <(grep '^[A-Za-z]' deploy/erp-shalon-prod.service) \
     <(grep '^[A-Za-z]' deploy/erp-shalon-dev.service)
```

## Onde fica o log

Dois destinos, e os dois importam:

```bash
journalctl -u erp-shalon -f          # gunicorn: acesso e erro
tail -f /var/log/erp-shalon/app.log  # logger da aplicação
```

`/var/log/erp-shalon` é criado pelo systemd (`LogsDirectory=`), com a posse já
no `User=` da unit, **antes** de o sandbox ser montado. A unit aponta
`LOG_FILE_PATH` para lá, e `core/logger.py` lê essa variável.

Isso substituiu um `ReadWritePaths=` para `logs/` dentro do projeto, que era a
causa do status 226 — veja abaixo.

## Diagnóstico

O `systemctl status` mostra o código de saída. Os três que aparecem aqui:

| status | significa | causa provável |
|---|---|---|
| `226` | `NAMESPACE` | o systemd não montou o sandbox — alguma diretiva de caminho aponta para diretório inexistente |
| `203` | `EXEC` | o caminho do gunicorn não existe — confira o nome da pasta do venv (`ven` em dev, `venv` em prod) |
| `1` | erro da aplicação | `.env`, conexão com o banco, import faltando |

Para o `1`, o traceback está em `journalctl -u erp-shalon -n 50 --no-pager`.

### Sobre o 226, porque custou caro

A primeira versão desta unit tinha:

```ini
ReadWritePaths=/root/projetos/backend/backend/logs
```

`ReadWritePaths=` **exige que o caminho já exista**, e `logs/` está no
`.gitignore` — num clone novo ele não existe. `core/logger.py` cria o diretório,
mas isso roda dentro do processo, que nunca chegava a nascer.

A segunda tentativa foi criar o diretório num `ExecStartPre` com prefixo `+`.
**Não funciona.** O man do systemd diz que o `+` dispensa "the various file
system namespacing options", mas no systemd 255 o próprio `mkdir` morre com 226:

```text
(mkdir)[403670]: Failed to set up mount namespacing: .../logs: No such file or directory
```

Por isso a solução atual não cria diretório nenhum: delega ao `LogsDirectory=`,
que o systemd resolve antes do sandbox existir.

## Antes de instalar em outra máquina

Confira `User`, `WorkingDirectory`, `EnvironmentFile` e `ExecStart`: todos
trazem caminho absoluto. O `LogsDirectory=` é relativo a `/var/log` e não muda.
