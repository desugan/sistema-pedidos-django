import hashlib
import re
from datetime import datetime
from typing import Any

import bcrypt
import jwt
from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import F, Sum
from django.http import JsonResponse
from django.utils import timezone
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response

from .models import (
    AppConfig as AppConfigModel,
    Cliente,
    Financeiro,
    Fornecedor,
    Lancamento,
    LancamentoItem,
    Pagamento,
    PagamentoPedido,
    Pedido,
    PedidoItem,
    Perfil,
    Produto,
    Usuario,
)

LOGIN_LOG: list[dict[str, Any]] = []


def _append_login_log(entry: dict[str, Any]) -> None:
    LOGIN_LOG.insert(0, entry)
    if len(LOGIN_LOG) > 200:
        del LOGIN_LOG[200:]


def _now() -> datetime:
    return timezone.now().replace(tzinfo=None) if settings.USE_TZ is False else timezone.now()


def _is_bcrypt(value: str) -> bool:
    return bool(re.match(r"^\$2[abxy]\$", value or ""))


def _md5(value: str) -> str:
    return hashlib.md5(value.encode("utf-8")).hexdigest().lower()


def _is_valid_password(db_value: str, input_value: str) -> bool:
    db_password = (db_value or "").strip()
    raw_input = (input_value or "").strip()
    if not db_password or not raw_input:
        return False

    if _is_bcrypt(db_password):
        try:
            return bcrypt.checkpw(raw_input.encode("utf-8"), db_password.encode("utf-8"))
        except ValueError:
            return False

    db_lower = db_password.lower()
    return db_lower == raw_input.lower() or db_lower == _md5(raw_input)


def _hash_password(raw: str) -> str:
    return bcrypt.hashpw(raw.strip().encode("utf-8"), bcrypt.gensalt(rounds=12)).decode("utf-8")


def _financeiro_for_cliente(cliente_id: int) -> Financeiro:
    financeiro, _ = Financeiro.objects.get_or_create(
        cliente_id=cliente_id,
        defaults={
            "limite_credito": 0,
            "saldo_utilizado": 0,
            "ultimo_limite": 0,
            "data_criacao": _now(),
            "usuario_alteracao": "SISTEMA",
        },
    )
    return financeiro


def _cliente_payload(cliente: Cliente) -> dict[str, Any]:
    financeiro = Financeiro.objects.filter(cliente_id=cliente.id_cliente).first()
    limite = float(financeiro.limite_credito) if financeiro else 0.0
    saldo_utilizado = float(financeiro.saldo_utilizado) if financeiro else 0.0
    saldo_restante = limite - saldo_utilizado

    pagamentos = list(Pagamento.objects.filter(cliente_id=cliente.id_cliente).values())
    pedidos = list(Pedido.objects.filter(cliente_id=cliente.id_cliente).values())

    return {
        "id_cliente": cliente.id_cliente,
        "nome": cliente.nome,
        "status": cliente.status,
        "contato": cliente.contato,
        "pagamento": pagamentos,
        "pedido": pedidos,
        "financeiro": {
            "id_financeiro": financeiro.id_financeiro if financeiro else None,
            "limite_credito": limite,
            "saldo_utilizado": saldo_utilizado,
            "ultimo_limite": float(financeiro.ultimo_limite) if financeiro else 0.0,
        }
        if financeiro
        else None,
        "limite_credito": limite,
        "credito_utilizado": saldo_utilizado,
        "saldo_restante": saldo_restante,
    }


def _cliente_list_payload(cliente: Cliente) -> dict[str, Any]:
    financeiro = Financeiro.objects.filter(cliente_id=cliente.id_cliente).first()
    limite = float(financeiro.limite_credito) if financeiro else 0.0
    saldo_utilizado = float(financeiro.saldo_utilizado) if financeiro else 0.0
    saldo_restante = limite - saldo_utilizado
    pedido_count = Pedido.objects.filter(cliente_id=cliente.id_cliente).count()
    pagamento_count = Pagamento.objects.filter(cliente_id=cliente.id_cliente).count()

    return {
        "id_cliente": cliente.id_cliente,
        "nome": cliente.nome,
        "status": cliente.status,
        "contato": cliente.contato,
        "financeiro": {
            "id_financeiro": financeiro.id_financeiro if financeiro else None,
            "limite_credito": limite,
            "saldo_utilizado": saldo_utilizado,
        }
        if financeiro
        else None,
        "limite_credito": limite,
        "credito_utilizado": saldo_utilizado,
        "saldo_restante": saldo_restante,
        "pedido": [{"id": 1}] * pedido_count,
        "pagamento": [{"id": 1}] * pagamento_count,
    }


def _pedido_itens_payload(pedido_id: int) -> list[dict[str, Any]]:
    itens = (
        PedidoItem.objects.select_related("produto")
        .filter(pedido_id=pedido_id)
        .order_by("id_item_pedido")
    )
    data: list[dict[str, Any]] = []
    for item in itens:
        data.append(
            {
                "id": item.id_item_pedido,
                "pedidoId": item.pedido_id,
                "produtoNome": item.produto.nome if item.produto else "",
                "quantidade": float(item.qtd),
                "precoUnitario": float(item.vlr_item),
                "subtotal": float(item.vlr_total),
            }
        )
    return data


def _pedido_payload(pedido: Pedido) -> dict[str, Any]:
    return {
        "id": pedido.id_pedido,
        "clienteId": pedido.cliente_id,
        "clienteNome": pedido.cliente.nome if pedido.cliente else None,
        "status": pedido.status,
        "total": float(pedido.total),
        "createdAt": pedido.data.isoformat() if pedido.data else None,
        "updatedAt": pedido.data.isoformat() if pedido.data else None,
        "itens": _pedido_itens_payload(pedido.id_pedido),
    }


def _pedido_list_payload(pedido: Pedido) -> dict[str, Any]:
    itens_count = PedidoItem.objects.filter(pedido_id=pedido.id_pedido).count()
    return {
        "id": pedido.id_pedido,
        "clienteId": pedido.cliente_id,
        "clienteNome": pedido.cliente.nome if pedido.cliente else None,
        "status": pedido.status,
        "total": float(pedido.total),
        "createdAt": pedido.data.isoformat() if pedido.data else None,
        "updatedAt": pedido.data.isoformat() if pedido.data else None,
        "itens": [{"id": 1}] * itens_count,
    }


def _apply_estoque_for_pedido(pedido_id: int, operation: str) -> None:
    itens = PedidoItem.objects.filter(pedido_id=pedido_id)
    for item in itens:
        qtd = float(item.qtd)
        if qtd <= 0:
            continue
        produto = item.produto
        if operation == "subtract":
            if float(produto.saldo) < qtd:
                raise ValueError(f"Estoque insuficiente para o produto {produto.id_produto}")
            produto.saldo = float(produto.saldo) - qtd
        else:
            produto.saldo = float(produto.saldo) + qtd
        produto.save(update_fields=["saldo"])


def _adjust_credito(cliente_id: int, amount: float, operation: str) -> None:
    financeiro = _financeiro_for_cliente(cliente_id)
    atual = float(financeiro.saldo_utilizado)
    if operation == "add":
        financeiro.saldo_utilizado = atual + amount
    else:
        financeiro.saldo_utilizado = max(atual - amount, 0)
    financeiro.usuario_alteracao = "SISTEMA"
    financeiro.save(update_fields=["saldo_utilizado", "usuario_alteracao"])


def _pedido_total_from_items(itens: list[dict[str, Any]]) -> float:
    return float(sum(float(i.get("quantidade", 0)) * float(i.get("precoUnitario", 0)) for i in itens))


@api_view(["GET"])
@permission_classes([AllowAny])
def health(_request: Request) -> Response:
    from django.db import connection

    database = True
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
    except Exception:
        database = False

    status_code = 200 if database else 503
    return Response(
        {
            "api": True,
            "database": database,
            "status": "ok" if database else "degraded",
            "timestamp": timezone.now().isoformat(),
        },
        status=status_code,
    )


@api_view(["POST"])
@permission_classes([AllowAny])
def auth_login(request: Request) -> Response:
    usuario_raw = str(request.data.get("usuario", "")).strip()
    senha_raw = str(request.data.get("senha", "")).strip()

    if not usuario_raw or not senha_raw:
        return Response({"error": "Usuário e senha são obrigatórios"}, status=400)

    user = (
        Usuario.objects.filter(usuario__iexact=usuario_raw)
        .select_related("perfil", "cliente")
        .first()
    )
    ip = request.META.get("HTTP_X_FORWARDED_FOR") or request.META.get("REMOTE_ADDR") or ""

    if not user:
        _append_login_log(
            {
                "timestamp": timezone.now().isoformat(),
                "usuario": usuario_raw,
                "status": "failed",
                "reason": "Usuário não encontrado",
                "ip": ip,
            }
        )
        return Response({"error": "Usuário ou senha inválidos"}, status=401)

    if not _is_valid_password(user.senha, senha_raw):
        _append_login_log(
            {
                "timestamp": timezone.now().isoformat(),
                "usuario": usuario_raw,
                "status": "failed",
                "reason": "Senha incorreta",
                "id_usuario": user.id_usuario,
                "ip": ip,
            }
        )
        return Response({"error": "Usuário ou senha inválidos"}, status=401)

    payload = {
        "id_usuario": user.id_usuario,
        "usuario": user.usuario,
        "id_perfil": user.perfil_id,
        "id_cliente": user.cliente_id,
        "exp": datetime.utcnow().timestamp() + 12 * 3600,
    }
    token = jwt.encode(payload, settings.JWT_SECRET, algorithm="HS256")

    _append_login_log(
        {
            "timestamp": timezone.now().isoformat(),
            "usuario": usuario_raw,
            "status": "success",
            "reason": "Sucesso",
            "id_usuario": user.id_usuario,
            "ip": ip,
        }
    )

    return Response(
        {
            "token": token,
            "user": {
                "id_usuario": user.id_usuario,
                "usuario": user.usuario,
                "id_perfil": user.perfil_id,
                "perfil": user.perfil.perfil if user.perfil else None,
                "id_cliente": user.cliente_id,
                "cliente_nome": user.cliente.nome if user.cliente else None,
            },
        }
    )


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def auth_alterar_senha(request: Request) -> Response:
    user_id = getattr(request.user, "id_usuario", None)
    if not user_id:
        return Response({"error": "Não autenticado"}, status=401)

    senha_atual = str(request.data.get("senhaAtual", ""))
    nova_senha = str(request.data.get("novaSenha", ""))
    confirmar_senha = str(request.data.get("confirmarSenha", ""))

    if not senha_atual or not nova_senha or not confirmar_senha:
        return Response({"error": "Todos os campos são obrigatórios"}, status=400)
    if nova_senha != confirmar_senha:
        return Response({"error": "A confirmação da senha não confere"}, status=400)
    if len(nova_senha.strip()) < 4:
        return Response({"error": "A nova senha deve ter ao menos 4 caracteres"}, status=400)

    user = Usuario.objects.filter(id_usuario=user_id).first()
    if not user:
        return Response({"error": "Usuário não encontrado"}, status=404)

    if not _is_valid_password(user.senha, senha_atual):
        return Response({"error": "Senha atual inválida"}, status=401)

    user.senha = _hash_password(nova_senha)
    user.save(update_fields=["senha"])
    return Response({"message": "Senha alterada com sucesso"})


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def auth_login_log(_request: Request) -> Response:
    return Response(LOGIN_LOG)


@api_view(["GET", "POST"])
@permission_classes([IsAuthenticated])
def clientes_list_create(request: Request) -> Response:
    if request.method == "GET":
        clientes = Cliente.objects.order_by("-id_cliente")[:100]
        return Response([_cliente_list_payload(c) for c in clientes])

    nome = str(request.data.get("nome", "")).strip()
    status = str(request.data.get("status", "ativo")).strip() or "ativo"
    limite_credito = float(request.data.get("limite_credito", 0) or 0)

    if not nome:
        return Response({"error": "Nome é obrigatório"}, status=400)
    if limite_credito < 0:
        return Response({"error": "Limite de crédito inválido"}, status=400)

    with transaction.atomic():
        cliente = Cliente.objects.create(nome=nome, status=status)
        Financeiro.objects.update_or_create(
            cliente_id=cliente.id_cliente,
            defaults={
                "limite_credito": limite_credito,
                "saldo_utilizado": 0,
                "ultimo_limite": limite_credito,
                "data_criacao": _now(),
                "usuario_alteracao": "SISTEMA",
            },
        )

    return Response(_cliente_payload(cliente), status=201)


@api_view(["GET", "PUT", "DELETE"])
@permission_classes([IsAuthenticated])
def clientes_detail(request: Request, cliente_id: int) -> Response:
    cliente = Cliente.objects.filter(id_cliente=cliente_id).first()
    if not cliente:
        return Response({"error": "Cliente não encontrado"}, status=404)

    if request.method == "GET":
        return Response(_cliente_payload(cliente))

    if request.method == "PUT":
        nome = request.data.get("nome")
        status = request.data.get("status")
        limite_credito = request.data.get("limite_credito")

        if nome is not None:
            nome = str(nome).strip()
            if not nome:
                return Response({"error": "Nome é obrigatório"}, status=400)
            cliente.nome = nome

        if status is not None:
            status_upper = str(status).strip().upper()
            if status_upper == "INADIMPLENTE":
                return Response({"error": "Status INADIMPLENTE é definido automaticamente ao inativar cliente com débitos"}, status=400)
            if status_upper == "INATIVO":
                financeiro = Financeiro.objects.filter(cliente_id=cliente_id).first()
                saldo_utilizado = float(financeiro.saldo_utilizado) if financeiro else 0
                pedidos_pendentes = Pedido.objects.filter(cliente_id=cliente_id, status__in=["pendente", "PENDENTE", "aberto", "ABERTO"]).count()
                cliente.status = "INADIMPLENTE" if saldo_utilizado > 0 or pedidos_pendentes > 0 else "INATIVO"
            elif status_upper == "ATIVO":
                cliente.status = "ATIVO"
            else:
                cliente.status = str(status)

        cliente.save(update_fields=["nome", "status"])

        if limite_credito is not None:
            limite_val = float(limite_credito)
            if limite_val < 0:
                return Response({"error": "Limite de crédito inválido"}, status=400)
            financeiro = _financeiro_for_cliente(cliente_id)
            financeiro.ultimo_limite = float(financeiro.limite_credito)
            financeiro.limite_credito = limite_val
            financeiro.usuario_alteracao = "SISTEMA"
            financeiro.save(update_fields=["ultimo_limite", "limite_credito", "usuario_alteracao"])

        return Response(_cliente_payload(cliente))

    if Usuario.objects.filter(cliente_id=cliente_id).exists():
        return Response({"error": "Cliente possui usuários vinculados e não pode ser excluído"}, status=400)
    if Pedido.objects.filter(cliente_id=cliente_id).exists() or Pagamento.objects.filter(cliente_id=cliente_id).exists():
        return Response({"error": "Cliente possui pedidos/pagamentos vinculados e não pode ser excluído"}, status=400)

    payload = _cliente_payload(cliente)
    cliente.delete()
    return Response({"message": "Cliente deletado com sucesso", "cliente": payload})


@api_view(["GET", "POST"])
@permission_classes([IsAuthenticated])
def produtos_list_create(request: Request) -> Response:
    if request.method == "GET":
        produtos = list(Produto.objects.order_by("-id_produto").values())
        return Response(produtos)

    nome = str(request.data.get("nome", "")).strip()
    marca = str(request.data.get("marca", "")).strip()
    valor = float(request.data.get("valor", 0) or 0)
    saldo = float(request.data.get("saldo", 0) or 0)

    if not nome or not marca:
        return Response({"error": "Nome e marca são obrigatórios"}, status=400)
    if valor <= 0:
        return Response({"error": "Valor deve ser maior que zero"}, status=400)
    if saldo < 0:
        return Response({"error": "Saldo não pode ser negativo"}, status=400)

    produto = Produto.objects.create(nome=nome, marca=marca, valor=valor, saldo=saldo)
    return Response({
        "id_produto": produto.id_produto,
        "nome": produto.nome,
        "valor": float(produto.valor),
        "oldvalor": produto.oldvalor,
        "marca": produto.marca,
        "saldo": float(produto.saldo),
    }, status=201)


@api_view(["GET", "PUT", "DELETE"])
@permission_classes([IsAuthenticated])
def produtos_detail(request: Request, produto_id: int) -> Response:
    produto = Produto.objects.filter(id_produto=produto_id).first()
    if not produto:
        return Response({"error": "Produto não encontrado"}, status=404)

    if request.method == "GET":
        return Response({
            "id_produto": produto.id_produto,
            "nome": produto.nome,
            "valor": float(produto.valor),
            "oldvalor": produto.oldvalor,
            "marca": produto.marca,
            "saldo": float(produto.saldo),
        })

    if request.method == "PUT":
        for field in ["nome", "marca"]:
            if field in request.data:
                setattr(produto, field, str(request.data.get(field, "")).strip())

        if "valor" in request.data:
            valor = float(request.data.get("valor") or 0)
            if valor <= 0:
                return Response({"error": "Valor deve ser maior que zero"}, status=400)
            produto.valor = valor

        if "saldo" in request.data:
            saldo = float(request.data.get("saldo") or 0)
            if saldo < 0:
                return Response({"error": "Saldo não pode ser negativo"}, status=400)
            produto.saldo = saldo

        produto.save()
        return Response({
            "id_produto": produto.id_produto,
            "nome": produto.nome,
            "valor": float(produto.valor),
            "oldvalor": produto.oldvalor,
            "marca": produto.marca,
            "saldo": float(produto.saldo),
        })

    try:
        produto.delete()
    except IntegrityError:
        return Response({"error": "Não é possível excluir este produto, pois ele está vinculado a pedidos."}, status=400)
    return Response({"message": "Produto deletado com sucesso"})


@api_view(["GET", "POST"])
@permission_classes([IsAuthenticated])
def pedidos_list_create(request: Request) -> Response:
    if request.method == "GET":
        status = request.query_params.get("status")
        month = request.query_params.get("month")
        queryset = Pedido.objects.select_related("cliente").order_by("-id_pedido")
        if status:
            queryset = queryset.filter(status=status)
        if month:
            try:
                year, m = month.split('-')
                queryset = queryset.filter(data__year=int(year), data__month=int(m))
            except (ValueError, IndexError):
                pass
        return Response([_pedido_list_payload(p) for p in queryset])

    cliente_id = int(request.data.get("clienteId") or 0)
    itens = request.data.get("itens") or []

    if cliente_id <= 0:
        return Response({"error": "Cliente ID inválido"}, status=400)
    if not itens:
        return Response({"error": "Pedido deve ter pelo menos um item"}, status=400)

    cliente = Cliente.objects.filter(id_cliente=cliente_id).first()
    if not cliente:
        return Response({"error": "Cliente não encontrado"}, status=400)

    total_pedido = _pedido_total_from_items(itens)
    financeiro = _financeiro_for_cliente(cliente_id)
    saldo_restante = float(financeiro.limite_credito) - float(financeiro.saldo_utilizado)

    if saldo_restante < total_pedido:
        return Response({"error": f"Saldo restante insuficiente para este pedido. Disponível: R$ {saldo_restante:.2f} | Pedido: R$ {total_pedido:.2f}"}, status=400)

    with transaction.atomic():
        pedido = Pedido.objects.create(cliente_id=cliente_id, total=total_pedido, data=_now(), status="pendente")

        for item in itens:
            produto_nome = str(item.get("produtoNome", "")).strip()
            qtd = float(item.get("quantidade", 0) or 0)
            preco = float(item.get("precoUnitario", 0) or 0)
            if not produto_nome or qtd <= 0 or preco < 0:
                raise ValueError("Itens inválidos")

            produto = Produto.objects.filter(nome=produto_nome).first()
            if not produto:
                produto = Produto.objects.create(nome=produto_nome, valor=preco, marca="indefinida", saldo=qtd)

            PedidoItem.objects.create(
                pedido_id=pedido.id_pedido,
                produto_id=produto.id_produto,
                qtd=qtd,
                vlr_item=preco,
                vlr_total=qtd * preco,
                vlr_custo=0,
            )

        _adjust_credito(cliente_id, total_pedido, "add")

    return Response(_pedido_payload(pedido), status=201)


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def pedidos_by_cliente(_request: Request, cliente_id: int) -> Response:
    month = _request.query_params.get("month")
    pedidos = Pedido.objects.filter(cliente_id=cliente_id).select_related("cliente").order_by("-id_pedido")
    if month:
        try:
            year, m = month.split('-')
            pedidos = pedidos.filter(data__year=int(year), data__month=int(m))
        except (ValueError, IndexError):
            pass
    return Response([_pedido_list_payload(p) for p in pedidos])


@api_view(["GET", "DELETE"])
@permission_classes([IsAuthenticated])
def pedidos_detail(_request: Request, pedido_id: int) -> Response:
    pedido = Pedido.objects.filter(id_pedido=pedido_id).select_related("cliente").first()
    if not pedido:
        return Response({"error": "Pedido não encontrado"}, status=404)

    if _request.method == "GET":
        return Response(_pedido_list_payload(pedido))

    with transaction.atomic():
        status = (pedido.status or "").lower()
        total = float(pedido.total)

        if status not in ["cancelado", "pago"]:
            _adjust_credito(pedido.cliente_id, total, "subtract")

        if status in ["confirmado", "em_pagamento", "pago"]:
            _apply_estoque_for_pedido(pedido.id_pedido, "add")

        PedidoItem.objects.filter(pedido_id=pedido.id_pedido).delete()
        pedido.delete()

    return Response({"message": "Pedido deletado com sucesso"})


@api_view(["PATCH"])
@permission_classes([IsAuthenticated])
def pedidos_status(request: Request, pedido_id: int) -> Response:
    pedido = Pedido.objects.filter(id_pedido=pedido_id).select_related("cliente").first()
    if not pedido:
        return Response({"error": "Pedido não encontrado"}, status=404)

    new_status = str(request.data.get("status", "")).strip()
    if new_status not in ["confirmado", "em_pagamento", "pago", "cancelado", "pendente"]:
        return Response({"error": "Status inválido"}, status=400)

    with transaction.atomic():
        old_status = (pedido.status or "").lower()
        ns = new_status.lower()

        old_final = old_status in ["cancelado", "pago"]
        new_final = ns in ["cancelado", "pago"]
        if (not old_final) and new_final:
            _adjust_credito(pedido.cliente_id, float(pedido.total), "subtract")
        if old_final and (not new_final):
            _adjust_credito(pedido.cliente_id, float(pedido.total), "add")

        old_stock = old_status in ["confirmado", "em_pagamento", "pago"]
        new_stock = ns in ["confirmado", "em_pagamento", "pago"]
        if (not old_stock) and new_stock:
            _apply_estoque_for_pedido(pedido.id_pedido, "subtract")
        if old_stock and (not new_stock):
            _apply_estoque_for_pedido(pedido.id_pedido, "add")

        pedido.status = new_status
        pedido.save(update_fields=["status"])

    return Response(_pedido_list_payload(pedido))


@api_view(["GET", "POST"])
@permission_classes([IsAuthenticated])
def pedidos_itens(request: Request, pedido_id: int) -> Response:
    pedido = Pedido.objects.filter(id_pedido=pedido_id).first()
    if not pedido:
        return Response({"error": "Pedido não encontrado"}, status=404)

    if request.method == "GET":
        return Response(_pedido_itens_payload(pedido_id))

    produto_nome = str(request.data.get("produtoNome", "")).strip()
    qtd = float(request.data.get("quantidade", 0) or 0)
    preco = float(request.data.get("precoUnitario", 0) or 0)

    if qtd <= 0:
        return Response({"error": "Quantidade deve ser maior que zero"}, status=400)
    if preco < 0:
        return Response({"error": "Preço não pode ser negativo"}, status=400)

    with transaction.atomic():
        produto = Produto.objects.filter(nome=produto_nome).first()
        if not produto:
            produto = Produto.objects.create(nome=produto_nome, valor=preco, marca="indefinida", saldo=qtd)

        item = PedidoItem.objects.create(
            pedido_id=pedido_id,
            produto_id=produto.id_produto,
            qtd=qtd,
            vlr_item=preco,
            vlr_total=qtd * preco,
            vlr_custo=0,
        )

        total = float(
            PedidoItem.objects.filter(pedido_id=pedido_id).aggregate(total=Sum("vlr_total")).get("total") or 0
        )
        pedido.total = total
        pedido.save(update_fields=["total"])

        status = (pedido.status or "").lower()
        subtotal = qtd * preco
        if status not in ["cancelado", "pago"]:
            _adjust_credito(pedido.cliente_id, subtotal, "add")

        if status in ["confirmado", "em_pagamento", "pago"]:
            if float(produto.saldo) < qtd:
                raise ValueError("Estoque insuficiente para adicionar item ao pedido")
            produto.saldo = float(produto.saldo) - qtd
            produto.save(update_fields=["saldo"])

    return Response(
        {
            "id": item.id_item_pedido,
            "pedidoId": item.pedido_id,
            "produtoNome": produto_nome,
            "quantidade": float(item.qtd),
            "precoUnitario": float(item.vlr_item),
            "subtotal": float(item.vlr_total),
        },
        status=201,
    )


@api_view(["DELETE"])
@permission_classes([IsAuthenticated])
def pedidos_item_detail(_request: Request, pedido_id: int, item_id: int) -> Response:
    item = PedidoItem.objects.filter(id_item_pedido=item_id, pedido_id=pedido_id).select_related("produto").first()
    if not item:
        return Response({"error": "Item não encontrado"}, status=404)

    pedido = Pedido.objects.filter(id_pedido=pedido_id).first()
    if not pedido:
        return Response({"error": "Pedido não encontrado"}, status=404)

    with transaction.atomic():
        subtotal = float(item.vlr_total)
        qtd = float(item.qtd)
        produto = item.produto

        item.delete()

        total = float(
            PedidoItem.objects.filter(pedido_id=pedido_id).aggregate(total=Sum("vlr_total")).get("total") or 0
        )
        pedido.total = total
        pedido.save(update_fields=["total"])

        status = (pedido.status or "").lower()
        if status not in ["cancelado", "pago"]:
            _adjust_credito(pedido.cliente_id, subtotal, "subtract")

        if status in ["confirmado", "em_pagamento", "pago"]:
            produto.saldo = float(produto.saldo) + qtd
            produto.save(update_fields=["saldo"])

    return Response({"message": "Item removido com sucesso"})


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def pedidos_total(_request: Request, pedido_id: int) -> Response:
    total = float(PedidoItem.objects.filter(pedido_id=pedido_id).aggregate(total=Sum("vlr_total")).get("total") or 0)
    return Response({"total": total})


@api_view(["GET", "POST"])
@permission_classes([IsAuthenticated])
def pagamentos_list_create(request: Request) -> Response:
    if request.method == "GET":
        status = request.query_params.get("status")
        month = request.query_params.get("month")
        queryset = Pagamento.objects.select_related("cliente").order_by("-id_pagamento")
        if status:
            queryset = queryset.filter(status=status)
        if month:
            try:
                year, m = month.split('-')
                queryset = queryset.filter(data_criacao__year=int(year), data_criacao__month=int(m))
            except (ValueError, IndexError):
                pass

        data = []
        for pagamento in queryset:
            pagamento_pedido_count = PagamentoPedido.objects.filter(pagamento_id=pagamento.id_pagamento).count()
            data.append(
                {
                    "id_pagamento": pagamento.id_pagamento,
                    "valor": float(pagamento.valor),
                    "qrcode": pagamento.qrcode,
                    "chavepix": pagamento.chavepix,
                    "status": pagamento.status,
                    "data_criacao": pagamento.data_criacao.isoformat() if pagamento.data_criacao else None,
                    "id_cliente": pagamento.cliente_id,
                    "data_pagamento": pagamento.data_pagamento.isoformat() if pagamento.data_pagamento else None,
                    "cliente": {
                        "id_cliente": pagamento.cliente.id_cliente,
                        "nome": pagamento.cliente.nome,
                        "status": pagamento.cliente.status,
                    }
                    if pagamento.cliente
                    else None,
                    "pagamentopedido": [{"id": 1}] * pagamento_pedido_count,
                }
            )
        return Response(data)

    cliente_id = int(request.data.get("id_cliente") or 0)
    valor = float(request.data.get("valor") or 0)
    qrcode = str(request.data.get("qrcode", ""))
    chavepix = str(request.data.get("chavepix", ""))
    pedido_ids = list({int(p) for p in (request.data.get("pedidoIds") or []) if int(p) > 0})

    if cliente_id <= 0:
        return Response({"error": "Cliente ID inválido"}, status=400)
    if valor <= 0:
        return Response({"error": "Valor deve ser maior que zero"}, status=400)
    if not qrcode or not chavepix:
        return Response({"error": "QR Code e Chave PIX são obrigatórios"}, status=400)

    with transaction.atomic():
        if pedido_ids:
            valid_count = Pedido.objects.filter(id_pedido__in=pedido_ids, id_cliente=cliente_id, status="confirmado").count()
            if valid_count != len(pedido_ids):
                return Response({"error": "Há pedidos inválidos para pagamento (cliente/status)."}, status=400)

        pagamento = Pagamento.objects.create(
            valor=valor,
            qrcode=qrcode,
            chavepix=chavepix,
            status="pendente",
            data_criacao=_now(),
            cliente_id=cliente_id,
        )

        for pid in pedido_ids:
            PagamentoPedido.objects.create(id_pedido=pid, id_pagamento=pagamento.id_pagamento)

        if pedido_ids:
            Pedido.objects.filter(id_pedido__in=pedido_ids, status="confirmado").update(status="em_pagamento")

    return Response(
        {
            "id_pagamento": pagamento.id_pagamento,
            "valor": float(pagamento.valor),
            "qrcode": pagamento.qrcode,
            "chavepix": pagamento.chavepix,
            "status": pagamento.status,
            "data_criacao": pagamento.data_criacao.isoformat(),
            "id_cliente": pagamento.cliente_id,
            "data_pagamento": None,
            "pagamentopedido": list(PagamentoPedido.objects.filter(id_pagamento=pagamento.id_pagamento).values()),
        },
        status=201,
    )


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def pagamentos_by_cliente(_request: Request, cliente_id: int) -> Response:
    month = _request.query_params.get("month")
    pagamentos = Pagamento.objects.filter(cliente_id=cliente_id).order_by("-id_pagamento")
    if month:
        try:
            year, m = month.split('-')
            pagamentos = pagamentos.filter(data_criacao__year=int(year), data_criacao__month=int(m))
        except (ValueError, IndexError):
            pass
    data = []
    for pagamento in pagamentos:
        pagamento_pedido_count = PagamentoPedido.objects.filter(id_pagamento=pagamento.id_pagamento).count()
        data.append(
            {
                "id_pagamento": pagamento.id_pagamento,
                "valor": float(pagamento.valor),
                "qrcode": pagamento.qrcode,
                "chavepix": pagamento.chavepix,
                "status": pagamento.status,
                "data_criacao": pagamento.data_criacao.isoformat() if pagamento.data_criacao else None,
                "id_cliente": pagamento.cliente_id,
                "data_pagamento": pagamento.data_pagamento.isoformat() if pagamento.data_pagamento else None,
                "pagamentopedido": [{"id": 1}] * pagamento_pedido_count,
            }
        )
    return Response(data)


@api_view(["GET", "DELETE"])
@permission_classes([IsAuthenticated])
def pagamentos_detail(request: Request, pagamento_id: int) -> Response:
    pagamento = Pagamento.objects.filter(id_pagamento=pagamento_id).first()
    if not pagamento:
        return Response({"error": "Pagamento não encontrado"}, status=404)

    if request.method == "GET":
        return Response(
            {
                "id_pagamento": pagamento.id_pagamento,
                "valor": float(pagamento.valor),
                "qrcode": pagamento.qrcode,
                "chavepix": pagamento.chavepix,
                "status": pagamento.status,
                "data_criacao": pagamento.data_criacao.isoformat() if pagamento.data_criacao else None,
                "id_cliente": pagamento.cliente_id,
                "data_pagamento": pagamento.data_pagamento.isoformat() if pagamento.data_pagamento else None,
                "pagamentopedido": list(PagamentoPedido.objects.filter(id_pagamento=pagamento.id_pagamento).values()),
            }
        )

    with transaction.atomic():
        old_status = (pagamento.status or "").lower()
        pedido_ids = list(PagamentoPedido.objects.filter(id_pagamento=pagamento_id).values_list("pedido_id", flat=True))
        pagamento.status = "excluido"
        pagamento.save(update_fields=["status"])

        if pedido_ids:
            pedidos = list(Pedido.objects.filter(id_pedido__in=pedido_ids))
            Pedido.objects.filter(id_pedido__in=pedido_ids, status__in=["em_pagamento", "pago"]).update(status="confirmado")
            if old_status == "aprovado":
                consumo_por_cliente: dict[int, float] = {}
                for pedido in pedidos:
                    if (pedido.status or "").lower() == "pago":
                        consumo_por_cliente[pedido.cliente_id] = consumo_por_cliente.get(pedido.cliente_id, 0) + float(pedido.total)
                for cliente_id, valor in consumo_por_cliente.items():
                    _adjust_credito(cliente_id, valor, "add")

    return Response({"message": "Pagamento excluído com sucesso"})


@api_view(["PATCH"])
@permission_classes([IsAuthenticated])
def pagamentos_status(request: Request, pagamento_id: int) -> Response:
    pagamento = Pagamento.objects.filter(id_pagamento=pagamento_id).first()
    if not pagamento:
        return Response({"error": "Pagamento não encontrado"}, status=404)

    status = str(request.data.get("status", "")).strip()
    if status not in ["pendente", "aprovado", "rejeitado", "cancelado", "excluido"]:
        return Response({"error": "Status inválido"}, status=400)

    with transaction.atomic():
        old_status = (pagamento.status or "").lower()
        new_status = status.lower()
        was_aprovado = old_status == "aprovado"
        is_aprovado = new_status == "aprovado"

        pagamento.status = status
        if status == "aprovado":
            pagamento.data_pagamento = _now()
        pagamento.save(update_fields=["status", "data_pagamento"])

        pedido_ids = list(PagamentoPedido.objects.filter(id_pagamento=pagamento_id).values_list("pedido_id", flat=True))

        if pedido_ids and (not was_aprovado) and is_aprovado:
            pedidos = list(Pedido.objects.filter(id_pedido__in=pedido_ids))
            Pedido.objects.filter(id_pedido__in=pedido_ids, status__in=["confirmado", "em_pagamento"]).update(status="pago")
            consumo_por_cliente: dict[int, float] = {}
            for pedido in pedidos:
                ps = (pedido.status or "").lower()
                if ps in ["pago", "cancelado"]:
                    continue
                consumo_por_cliente[pedido.cliente_id] = consumo_por_cliente.get(pedido.cliente_id, 0) + float(pedido.total)
            for cliente_id, valor in consumo_por_cliente.items():
                _adjust_credito(cliente_id, valor, "subtract")

        rollback_status = new_status in ["cancelado", "rejeitado", "excluido", "pendente"]
        if pedido_ids and rollback_status:
            pedidos = list(Pedido.objects.filter(id_pedido__in=pedido_ids))
            Pedido.objects.filter(id_pedido__in=pedido_ids, status__in=["em_pagamento", "pago"]).update(status="confirmado")
            if was_aprovado:
                consumo_por_cliente: dict[int, float] = {}
                for pedido in pedidos:
                    if (pedido.status or "").lower() == "pago":
                        consumo_por_cliente[pedido.cliente_id] = consumo_por_cliente.get(pedido.cliente_id, 0) + float(pedido.total)
                for cliente_id, valor in consumo_por_cliente.items():
                    _adjust_credito(cliente_id, valor, "add")

    return Response(
        {
            "id_pagamento": pagamento.id_pagamento,
            "valor": float(pagamento.valor),
            "qrcode": pagamento.qrcode,
            "chavepix": pagamento.chavepix,
            "status": pagamento.status,
            "data_criacao": pagamento.data_criacao.isoformat() if pagamento.data_criacao else None,
            "id_cliente": pagamento.cliente_id,
            "data_pagamento": pagamento.data_pagamento.isoformat() if pagamento.data_pagamento else None,
            "pagamentopedido": list(PagamentoPedido.objects.filter(id_pagamento=pagamento.id_pagamento).values()),
        }
    )


@api_view(["GET", "POST"])
@permission_classes([IsAuthenticated])
def usuarios_list_create(request: Request) -> Response:
    if request.method == "GET":
        usuarios = Usuario.objects.select_related("cliente", "perfil").order_by("-id_usuario")
        data = []
        for u in usuarios:
            data.append(
                {
                    "id_usuario": u.id_usuario,
                    "id_cliente": u.cliente_id,
                    "id_perfil": u.perfil_id,
                    "usuario": u.usuario,
                    "cliente_nome": u.cliente.nome if u.cliente else None,
                    "perfil_nome": u.perfil.perfil if u.perfil else None,
                }
            )
        return Response(data)

    usuario = str(request.data.get("usuario", "")).strip()
    senha = str(request.data.get("senha", "")).strip()
    id_cliente = int(request.data.get("id_cliente") or 0)
    id_perfil = int(request.data.get("id_perfil") or 0)

    if not usuario or not senha:
        return Response({"error": "Usuário e senha são obrigatórios"}, status=400)
    if id_cliente <= 0 or id_perfil <= 0:
        return Response({"error": "Cliente e perfil são obrigatórios"}, status=400)

    created = Usuario.objects.create(
        usuario=usuario,
        senha=_hash_password(senha),
        id_cliente=id_cliente,
        id_perfil=id_perfil,
    )
    return Response(
        {
            "id_usuario": created.id_usuario,
            "id_cliente": created.cliente_id,
            "id_perfil": created.perfil_id,
            "usuario": created.usuario,
            "cliente_nome": created.cliente.nome if created.cliente else None,
            "perfil_nome": created.perfil.perfil if created.perfil else None,
        },
        status=201,
    )


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def usuarios_perfis(_request: Request) -> Response:
    return Response(list(Perfil.objects.order_by("id_perfil").values("id_perfil", "perfil")))


@api_view(["PUT", "DELETE"])
@permission_classes([IsAuthenticated])
def usuarios_detail(request: Request, usuario_id: int) -> Response:
    usuario = Usuario.objects.filter(id_usuario=usuario_id).first()
    if not usuario:
        return Response({"error": "Usuário não encontrado"}, status=404)

    if request.method == "PUT":
        if "usuario" in request.data:
            usuario.usuario = str(request.data.get("usuario", "")).strip()
        if "id_cliente" in request.data:
            usuario.cliente_id = int(request.data.get("id_cliente"))
        if "id_perfil" in request.data:
            usuario.perfil_id = int(request.data.get("id_perfil"))
        if request.data.get("senha"):
            usuario.senha = _hash_password(str(request.data.get("senha")))
        usuario.save()
        return Response(
            {
                "id_usuario": usuario.id_usuario,
                "id_cliente": usuario.cliente_id,
                "id_perfil": usuario.perfil_id,
                "usuario": usuario.usuario,
                "cliente_nome": usuario.cliente.nome if usuario.cliente else None,
                "perfil_nome": usuario.perfil.perfil if usuario.perfil else None,
            }
        )

    pedidos_count = Pedido.objects.filter(id_cliente=usuario.cliente_id).count()
    if pedidos_count > 0:
        return Response({"error": "Usuário possui pedidos e não pode ser excluído"}, status=400)
    usuario.delete()
    return Response({"message": "Usuário deletado com sucesso"})


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def usuarios_reset_senha(_request: Request, usuario_id: int) -> Response:
    usuario = Usuario.objects.filter(id_usuario=usuario_id).first()
    if not usuario:
        return Response({"error": "Usuário não encontrado"}, status=404)

    usuario.senha = _hash_password("123456")
    usuario.save(update_fields=["senha"])
    return Response(
        {
            "id_usuario": usuario.id_usuario,
            "id_cliente": usuario.cliente_id,
            "id_perfil": usuario.perfil_id,
            "usuario": usuario.usuario,
            "cliente_nome": usuario.cliente.nome if usuario.cliente else None,
            "perfil_nome": usuario.perfil.perfil if usuario.perfil else None,
        }
    )


@api_view(["GET", "POST"])
@permission_classes([IsAuthenticated])
def fornecedores_list_create(request: Request) -> Response:
    if request.method == "GET":
        return Response(list(Fornecedor.objects.order_by("-id_fornecedor").values()))

    razao = str(request.data.get("razao", "")).strip()
    cnpj = str(request.data.get("cnpj", "")).strip()
    if not razao or not cnpj:
        return Response({"error": "Razão social e CNPJ são obrigatórios"}, status=400)

    digits = re.sub(r"\D", "", cnpj)
    if len(digits) != 14:
        return Response({"error": "CNPJ deve conter 14 números"}, status=400)

    fornecedor = Fornecedor.objects.create(
        razao=razao,
        cnpj=cnpj,
        status=request.data.get("status") or "ATIVO",
        data=request.data.get("data") or _now(),
        id_usuario=request.data.get("id_usuario"),
    )
    return Response(
        {
            "id_fornecedor": fornecedor.id_fornecedor,
            "razao": fornecedor.razao,
            "cnpj": fornecedor.cnpj,
            "status": fornecedor.status,
            "data": fornecedor.data.isoformat() if fornecedor.data else None,
            "id_usuario": fornecedor.id_usuario,
        },
        status=201,
    )


@api_view(["GET", "PUT", "DELETE"])
@permission_classes([IsAuthenticated])
def fornecedores_detail(request: Request, fornecedor_id: int) -> Response:
    fornecedor = Fornecedor.objects.filter(id_fornecedor=fornecedor_id).first()
    if not fornecedor:
        return Response({"error": "Fornecedor não encontrado"}, status=404)

    if request.method == "GET":
        return Response(
            {
                "id_fornecedor": fornecedor.id_fornecedor,
                "razao": fornecedor.razao,
                "cnpj": fornecedor.cnpj,
                "status": fornecedor.status,
                "data": fornecedor.data.isoformat() if fornecedor.data else None,
                "id_usuario": fornecedor.id_usuario,
            }
        )

    if request.method == "PUT":
        for field in ["razao", "cnpj", "status", "id_usuario"]:
            if field in request.data:
                setattr(fornecedor, field, request.data.get(field))
        fornecedor.save()
        return Response(
            {
                "id_fornecedor": fornecedor.id_fornecedor,
                "razao": fornecedor.razao,
                "cnpj": fornecedor.cnpj,
                "status": fornecedor.status,
                "data": fornecedor.data.isoformat() if fornecedor.data else None,
                "id_usuario": fornecedor.id_usuario,
            }
        )

    try:
        fornecedor.delete()
    except IntegrityError:
        return Response({"error": "Não é possível excluir este fornecedor, pois ele está vinculado a lançamentos."}, status=400)

    return Response({"message": "Fornecedor deletado com sucesso"})


@api_view(["GET", "POST"])
@permission_classes([IsAuthenticated])
def lancamentos_list_create(request: Request) -> Response:
    if request.method == "GET":
        lancamentos = Lancamento.objects.select_related("fornecedor").order_by("-id_lancamento")
        data = []
        for l in lancamentos:
            data.append(
                {
                    "id_lancamento": l.id_lancamento,
                    "id_fornecedor": l.fornecedor_id,
                    "fornecedor_nome": l.fornecedor.razao if l.fornecedor else None,
                    "total": float(l.total),
                    "data": l.data.isoformat() if l.data else None,
                    "status": l.status,
                }
            )
        return Response(data)

    id_fornecedor = int(request.data.get("id_fornecedor") or 0)
    itens = request.data.get("itens") or []
    if id_fornecedor <= 0:
        return Response({"error": "Fornecedor é obrigatório"}, status=400)
    if not itens:
        return Response({"error": "Informe pelo menos um item"}, status=400)

    for item in itens:
        if int(item.get("id_produto") or 0) <= 0 or float(item.get("qtd") or 0) <= 0 or float(item.get("vlr_item") or 0) <= 0:
            return Response({"error": "Itens inválidos no lançamento"}, status=400)

    status = str(request.data.get("status") or "PENDENTE").upper()
    total = float(sum(float(i.get("vlr_total") or (float(i.get("qtd", 0)) * float(i.get("vlr_item", 0)))) for i in itens))

    with transaction.atomic():
        id_usuario = request.data.get("id_usuario")
        if not id_usuario:
            first_user = Usuario.objects.order_by("id_usuario").first()
            id_usuario = first_user.id_usuario if first_user else 1

        lancamento = Lancamento.objects.create(
            id_fornecedor=id_fornecedor,
            total=total,
            data=request.data.get("data") or _now(),
            status=status,
            documento=str(request.data.get("documento") or f"LAN-{int(datetime.now().timestamp())}")[:45],
            chave=request.data.get("chave"),
            id_usuario=id_usuario,
            data_lancamento=request.data.get("data") or _now(),
        )

        for item in itens:
            qtd = float(item.get("qtd"))
            vlr_item = float(item.get("vlr_item"))
            vlr_total = float(item.get("vlr_total") or (qtd * vlr_item))
            LancamentoItem.objects.create(
                id_lancamento=lancamento.id_lancamento,
                id_produto=int(item.get("id_produto")),
                qtd=qtd,
                vlr_item=vlr_item,
                vlr_total=vlr_total,
            )

        if status == "CONFIRMADO":
            _lancamento_apply_stock(lancamento.id_lancamento)

    itens_rows = LancamentoItem.objects.filter(id_lancamento=lancamento.id_lancamento).select_related("produto")
    return Response(
        {
            "id_lancamento": lancamento.id_lancamento,
            "id_fornecedor": lancamento.fornecedor_id,
            "fornecedor_nome": lancamento.fornecedor.razao if lancamento.fornecedor else None,
            "total": float(lancamento.total),
            "data": lancamento.data.isoformat() if lancamento.data else None,
            "status": lancamento.status,
            "itens": [
                {
                    "id_produto": i.produto_id,
                    "produto_nome": i.produto.nome if i.produto else None,
                    "qtd": float(i.qtd),
                    "vlr_item": float(i.vlr_item),
                    "vlr_total": float(i.vlr_total),
                }
                for i in itens_rows
            ],
        },
        status=201,
    )


def _lancamento_apply_stock(lancamento_id: int) -> None:
    itens = LancamentoItem.objects.filter(lancamento_id=lancamento_id).select_related("produto")
    for item in itens:
        produto = item.produto
        saldo_atual = float(produto.saldo)
        valor_atual = float(produto.valor)
        qtd = float(item.qtd)
        vlr_item = float(item.vlr_item)
        novo_saldo = saldo_atual + qtd
        novo_valor = (((saldo_atual * valor_atual) + (qtd * vlr_item)) / novo_saldo) if novo_saldo > 0 else vlr_item
        produto.oldvalor = valor_atual
        produto.valor = novo_valor
        produto.saldo = novo_saldo
        produto.save(update_fields=["oldvalor", "valor", "saldo"])


def _lancamento_revert_stock(lancamento_id: int) -> None:
    itens = LancamentoItem.objects.filter(lancamento_id=lancamento_id).select_related("produto")
    for item in itens:
        produto = item.produto
        produto.saldo = max(float(produto.saldo) - float(item.qtd), 0)
        if produto.oldvalor is not None:
            produto.valor = float(produto.oldvalor)
        produto.save(update_fields=["saldo", "valor"])


@api_view(["GET", "DELETE"])
@permission_classes([IsAuthenticated])
def lancamentos_detail(request: Request, lancamento_id: int) -> Response:
    lancamento = Lancamento.objects.filter(id_lancamento=lancamento_id).select_related("fornecedor").first()
    if not lancamento:
        return Response({"error": "Lançamento não encontrado"}, status=404)

    if request.method == "GET":
        itens = LancamentoItem.objects.filter(id_lancamento=lancamento_id).select_related("produto")
        return Response(
            {
                "id_lancamento": lancamento.id_lancamento,
                "id_fornecedor": lancamento.fornecedor_id,
                "fornecedor_nome": lancamento.fornecedor.razao if lancamento.fornecedor else None,
                "total": float(lancamento.total),
                "data": lancamento.data.isoformat() if lancamento.data else None,
                "status": lancamento.status,
                "itens": [
                    {
                        "id_produto": i.produto_id,
                        "produto_nome": i.produto.nome if i.produto else None,
                        "qtd": float(i.qtd),
                        "vlr_item": float(i.vlr_item),
                        "vlr_total": float(i.vlr_total),
                    }
                    for i in itens
                ],
            }
        )

    if (lancamento.status or "").upper() == "CONFIRMADO":
        _lancamento_revert_stock(lancamento.id_lancamento)
    LancamentoItem.objects.filter(id_lancamento=lancamento.id_lancamento).delete()
    lancamento.delete()
    return Response({"message": "Lançamento deletado com sucesso"})


@api_view(["PATCH"])
@permission_classes([IsAuthenticated])
def lancamentos_status(request: Request, lancamento_id: int) -> Response:
    lancamento = Lancamento.objects.filter(id_lancamento=lancamento_id).first()
    if not lancamento:
        return Response({"error": "Lançamento não encontrado"}, status=404)

    status = str(request.data.get("status", "")).upper().strip()
    if status not in ["PENDENTE", "CONFIRMADO", "CANCELADO"]:
        return Response({"error": "Status inválido"}, status=400)

    old_status = str(lancamento.status or "").upper()
    if old_status == status:
        return Response(lancamentos_detail(request, lancamento_id).data)

    if old_status == "CONFIRMADO" and status == "PENDENTE":
        return Response({"error": "Não é permitido voltar um lançamento confirmado para pendente. Cancele o lançamento para reverter o estoque."}, status=400)

    with transaction.atomic():
        if status == "CONFIRMADO" and old_status != "CONFIRMADO":
            _lancamento_apply_stock(lancamento_id)
        if status == "CANCELADO" and old_status == "CONFIRMADO":
            _lancamento_revert_stock(lancamento_id)

        lancamento.status = status
        lancamento.save(update_fields=["status"])

    return Response(lancamentos_detail(request, lancamento_id).data)


def _is_valid_cpf(cpf: str) -> bool:
    if not re.match(r"^\d{11}$", cpf) or re.match(r"^(\d)\1+$", cpf):
        return False
    s = sum(int(cpf[i]) * (10 - i) for i in range(9))
    d1 = (s * 10) % 11
    d1 = 0 if d1 == 10 else d1
    if d1 != int(cpf[9]):
        return False
    s = sum(int(cpf[i]) * (11 - i) for i in range(10))
    d2 = (s * 10) % 11
    d2 = 0 if d2 == 10 else d2
    return d2 == int(cpf[10])


def _is_valid_cnpj(cnpj: str) -> bool:
    if not re.match(r"^\d{14}$", cnpj) or re.match(r"^(\d)\1+$", cnpj):
        return False
    w1 = [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
    w2 = [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
    s = sum(int(cnpj[i]) * w1[i] for i in range(12))
    d1 = 0 if s % 11 < 2 else 11 - (s % 11)
    if d1 != int(cnpj[12]):
        return False
    s = sum(int(cnpj[i]) * w2[i] for i in range(13))
    d2 = 0 if s % 11 < 2 else 11 - (s % 11)
    return d2 == int(cnpj[13])


def _is_valid_pix_key(value: str) -> bool:
    key = (value or "").strip()
    if not key:
        return False
    digits = re.sub(r"\D", "", key)
    if re.match(r"^[^\s@]+@[^\s@]+\.[^\s@]+$", key):
        return True
    if re.match(r"^\+55\d{10,11}$", key):
        return True
    if _is_valid_cpf(digits) or _is_valid_cnpj(digits):
        return True
    if re.match(r"^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$", key, re.I):
        return True
    return False


@api_view(["GET", "PUT"])
@permission_classes([IsAuthenticated])
def config_pix_key(request: Request) -> Response:
    key = "pix_key"
    if request.method == "GET":
        row = AppConfigModel.objects.filter(config_key=key).first()
        return Response({"pixKey": row.config_value if row else ""})

    pix_key = str(request.data.get("pixKey", "")).strip()
    if not pix_key:
        return Response({"error": "Chave PIX é obrigatória"}, status=400)
    if not _is_valid_pix_key(pix_key):
        return Response({"error": "Formato de chave PIX inválido (telefone deve conter +55)"}, status=400)

    AppConfigModel.objects.update_or_create(config_key=key, defaults={"config_value": pix_key})
    return Response({"pixKey": pix_key})


@api_view(["GET", "PUT"])
@permission_classes([IsAuthenticated])
def config_pix_nome(request: Request) -> Response:
    key = "pix_nome"
    if request.method == "GET":
        row = AppConfigModel.objects.filter(config_key=key).first()
        return Response({"pixNome": row.config_value if row else ""})

    pix_nome = str(request.data.get("pixNome", "")).strip()
    if not pix_nome:
        return Response({"error": "Nome PIX é obrigatório"}, status=400)

    AppConfigModel.objects.update_or_create(config_key=key, defaults={"config_value": pix_nome})
    return Response({"pixNome": pix_nome})


def _calcular_totais(dados: list[dict[str, Any]], valor_key: str) -> dict[str, Any]:
    quantidade = len(dados)
    valor_total = float(sum(float(d.get(valor_key) or 0) for d in dados))
    valor_medio = (valor_total / quantidade) if quantidade else 0
    status_count: dict[str, int] = {}
    for d in dados:
        key = str(d.get("status") or "sem_status")
        status_count[key] = status_count.get(key, 0) + 1
    return {
        "quantidade": quantidade,
        "valorTotal": valor_total,
        "valorMedio": valor_medio,
        "statusCount": status_count,
    }


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def relatorio_pedidos(request: Request) -> Response:
    data_inicio = request.query_params.get("dataInicio")
    data_fim = request.query_params.get("dataFim")
    status = request.query_params.get("status")

    qs = Pedido.objects.select_related("cliente").all()
    if data_inicio:
        qs = qs.filter(data__gte=data_inicio)
    if data_fim:
        qs = qs.filter(data__lte=data_fim)
    if status:
        qs = qs.filter(status=status)

    dados = []
    for p in qs.order_by("-data"):
        dados.append(
            {
                "id_pedido": p.id_pedido,
                "id_cliente": p.cliente_id,
                "total": float(p.total),
                "data": p.data.isoformat() if p.data else None,
                "status": p.status,
                "cliente": {
                    "id_cliente": p.cliente.id_cliente,
                    "nome": p.cliente.nome,
                    "status": p.cliente.status,
                }
                if p.cliente
                else None,
                "pedido_item": list(PedidoItem.objects.filter(pedido_id=p.id_pedido).values()),
            }
        )

    return Response(
        {
            "tipo": "pedidos",
            "periodo": {"dataInicio": data_inicio or None, "dataFim": data_fim or None},
            "totais": _calcular_totais(dados, "total"),
            "dados": dados,
        }
    )


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def relatorio_pagamentos(request: Request) -> Response:
    data_inicio = request.query_params.get("dataInicio")
    data_fim = request.query_params.get("dataFim")
    status = request.query_params.get("status")

    qs = Pagamento.objects.select_related("cliente").all()
    if data_inicio:
        qs = qs.filter(data_criacao__gte=data_inicio)
    if data_fim:
        qs = qs.filter(data_criacao__lte=data_fim)
    if status:
        qs = qs.filter(status=status)

    dados = []
    for p in qs.order_by("-data_criacao"):
        dados.append(
            {
                "id_pagamento": p.id_pagamento,
                "valor": float(p.valor),
                "status": p.status,
                "data_criacao": p.data_criacao.isoformat() if p.data_criacao else None,
                "cliente": {
                    "id_cliente": p.cliente.id_cliente,
                    "nome": p.cliente.nome,
                    "status": p.cliente.status,
                }
                if p.cliente
                else None,
                "pagamentopedido": list(PagamentoPedido.objects.filter(id_pagamento=p.id_pagamento).values()),
            }
        )

    return Response(
        {
            "tipo": "pagamentos",
            "periodo": {"dataInicio": data_inicio or None, "dataFim": data_fim or None},
            "totais": _calcular_totais(dados, "valor"),
            "dados": dados,
        }
    )


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def relatorio_clientes(request: Request) -> Response:
    status = request.query_params.get("status")
    qs = Cliente.objects.all()
    if status:
        qs = qs.filter(status=status)

    dados = []
    for c in qs.order_by("-id_cliente"):
        payload = _cliente_payload(c)
        dados.append(payload)

    totais = {
        "quantidade": len(dados),
        "totalPedidos": sum(len(c.get("pedido") or []) for c in dados),
        "totalPagamentos": sum(len(c.get("pagamento") or []) for c in dados),
        "limiteCreditoTotal": float(sum(float(c.get("limite_credito") or 0) for c in dados)),
        "saldoRestanteTotal": float(sum(float(c.get("saldo_restante") or 0) for c in dados)),
        "creditoUtilizadoTotal": float(sum(float(c.get("credito_utilizado") or 0) for c in dados)),
    }

    return Response({"tipo": "clientes", "totais": totais, "dados": dados})


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def relatorio_vendas(request: Request) -> Response:
    data_inicio = request.query_params.get("dataInicio")
    data_fim = request.query_params.get("dataFim")

    qs = Pedido.objects.exclude(status="cancelado")
    if data_inicio:
        qs = qs.filter(data__gte=data_inicio)
    if data_fim:
        qs = qs.filter(data__lte=data_fim)

    pedidos = list(qs.order_by("-data").values())
    faturamento = float(sum(float(p.get("total") or 0) for p in pedidos))
    ticket_medio = (faturamento / len(pedidos)) if pedidos else 0

    return Response(
        {
            "tipo": "vendas",
            "periodo": {"dataInicio": data_inicio or None, "dataFim": data_fim or None},
            "totais": {
                "quantidadePedidos": len(pedidos),
                "faturamento": faturamento,
                "ticketMedio": ticket_medio,
            },
            "dados": pedidos,
        }
    )


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def relatorio_usuario(request: Request) -> Response:
    cliente_id = int(request.query_params.get("id_cliente") or 0)
    if cliente_id <= 0:
        return Response({"error": "id_cliente obrigatório"}, status=400)

    cliente = Cliente.objects.filter(id_cliente=cliente_id).first()
    pedidos = list(Pedido.objects.filter(id_cliente=cliente_id).order_by("-data").values())
    pagamentos = list(Pagamento.objects.filter(cliente_id=cliente_id).order_by("-data_criacao").values())

    financeiro = Financeiro.objects.filter(cliente_id=cliente_id).first()
    limite = float(financeiro.limite_credito) if financeiro else 0
    saldo_utilizado = float(financeiro.saldo_utilizado) if financeiro else 0
    saldo_restante = limite - saldo_utilizado

    status_pedidos: dict[str, int] = {}
    for p in pedidos:
        key = str(p.get("status") or "sem_status")
        status_pedidos[key] = status_pedidos.get(key, 0) + 1

    return Response(
        {
            "tipo": "usuario",
            "cliente": {
                "id_cliente": cliente.id_cliente,
                "nome": cliente.nome,
                "status": cliente.status,
                "limite_credito": limite,
                "saldo_restante": saldo_restante,
                "credito_utilizado": saldo_utilizado,
            }
            if cliente
            else None,
            "totais": {
                "totalPedidos": len(pedidos),
                "valorTotalPedidos": float(sum(float(p.get("total") or 0) for p in pedidos)),
                "totalPagamentos": len(pagamentos),
                "valorTotalPagamentos": float(sum(float(p.get("valor") or 0) for p in pagamentos)),
                "limiteCredito": limite,
                "saldoRestante": saldo_restante,
                "creditoUtilizado": saldo_utilizado,
                **status_pedidos,
            },
            "pedidos": pedidos,
            "pagamentos": pagamentos,
            "dados": pedidos,
        }
    )
