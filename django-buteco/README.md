# Buteco TI - Django

Projeto Django com backend e frontend web no mesmo stack, mantendo o mesmo banco MySQL e regras principais do sistema original.

## Estrutura

- buteco_django/: projeto principal Django
- core/: API REST compatível com o frontend original
- web/: frontend Django (templates + sessão)

## Requisitos

- Python 3.13+
- MySQL acessível com as variáveis de ambiente existentes

## Dependências

```bash
pip install -r requirements.txt
```

## Configuração de ambiente

O projeto tenta carregar variáveis em:

1. ../.env
2. ../pedidotsxreferencia/.env

Variáveis esperadas:

- MYSQL_HOST
- MYSQL_PORT
- MYSQL_DATABASE
- MYSQL_USER
- MYSQL_PASSWORD
- JWT_SECRET
- CORS_ORIGIN

## Comandos

```bash
python manage.py check
python manage.py migrate
python manage.py runserver 0.0.0.0:3000
```

## Rotas

- Frontend Django: /login, /pedidos, /pagamentos, /clientes, /produtos, /fornecedores, /usuarios, /lancamentos, /relatorios, /mudar-senha
- API: /api/* (mesmos paths do backend anterior)
- Health: /health
