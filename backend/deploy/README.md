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

## Diagnóstico

O `systemctl status` mostra o código de saída. Os três que aparecem aqui:

| status | significa | causa provável |
|---|---|---|
| `226` | `NAMESPACE` | `ReadWritePaths` aponta para diretório inexistente (é o `logs/`, que o git ignora) |
| `203` | `EXEC` | o caminho do gunicorn não existe — confira o nome da pasta do venv (`ven` em dev, `venv` em prod) |
| `1` | erro da aplicação | `.env`, conexão com o banco, import faltando |

As duas units já criam o `logs/` num `ExecStartPre` com prefixo `+`, que roda
fora do sandbox — sem o `+`, o `mkdir` cairia no mesmo `ProtectHome=read-only`
que ele existe para contornar.

## Antes de instalar em outra máquina

Confira `User`, `WorkingDirectory`, `EnvironmentFile`, `ExecStartPre`,
`ExecStart` e `ReadWritePaths`: todos trazem caminho absoluto.
