import hashlib
import re
from datetime import datetime, timedelta

import bcrypt
import jwt
from django.conf import settings
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render

from core.models import Usuario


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


def _session_user(request: HttpRequest):
	return request.session.get("buteco_user")


def _ensure_session_token(request: HttpRequest) -> str:
	token = request.session.get("buteco_token")
	if token:
		return token

	user = _session_user(request)
	if not user:
		return ""

	token_payload = {
		"id_usuario": user.get("id_usuario"),
		"usuario": user.get("usuario"),
		"id_perfil": user.get("id_perfil"),
		"id_cliente": user.get("id_cliente"),
		"exp": datetime.utcnow() + timedelta(hours=12),
	}
	token = jwt.encode(token_payload, settings.JWT_SECRET, algorithm="HS256")
	request.session["buteco_token"] = token
	return token


def _require_login(request: HttpRequest):
	if not _session_user(request):
		return redirect("/login")
	return None


def _render_list(request: HttpRequest, title: str, subtitle: str, headers: list[str], rows: list[list[str]]) -> HttpResponse:
	return render(
		request,
		"web/list_page.html",
		{
			"user": _session_user(request),
			"title": title,
			"subtitle": subtitle,
			"headers": headers,
			"rows": rows,
		},
	)


def _render_api_page(request: HttpRequest, title: str, subtitle: str, config: dict) -> HttpResponse:
	user = _session_user(request)
	payload = {
		**config,
		"token": _ensure_session_token(request),
	}
	return render(
		request,
		"web/api_crud.html",
		{
			"user": user,
			"title": title,
			"subtitle": subtitle,
			"page_config": payload,
		},
	)


def _render_token_page(request: HttpRequest, template_name: str, extra_context: dict | None = None) -> HttpResponse:
	context = {
		"user": _session_user(request),
		"token": _ensure_session_token(request),
	}
	if extra_context:
		context.update(extra_context)
	return render(request, template_name, context)


def login_view(request: HttpRequest) -> HttpResponse:
	if request.method == "GET":
		if _session_user(request):
			return redirect("/pedidos")
		return render(request, "web/login.html")

	usuario_raw = str(request.POST.get("usuario", "")).strip()
	senha_raw = str(request.POST.get("senha", "")).strip()

	if not usuario_raw or not senha_raw:
		return render(request, "web/login.html", {"error": "Usuário e senha são obrigatórios"})

	user = Usuario.objects.select_related("perfil", "cliente").filter(usuario__iexact=usuario_raw).first()
	if not user or not _is_valid_password(user.senha, senha_raw):
		return render(request, "web/login.html", {"error": "Usuário ou senha inválidos"})

	request.session["buteco_user"] = {
		"id_usuario": user.id_usuario,
		"usuario": user.usuario,
		"id_perfil": user.perfil_id,
		"perfil": user.perfil.perfil if user.perfil else None,
		"id_cliente": user.cliente_id,
		"cliente_nome": user.cliente.nome if user.cliente else None,
	}
	token_payload = {
		"id_usuario": user.id_usuario,
		"usuario": user.usuario,
		"id_perfil": user.perfil_id,
		"id_cliente": user.cliente_id,
		"exp": datetime.utcnow() + timedelta(hours=12),
	}
	request.session["buteco_token"] = jwt.encode(token_payload, settings.JWT_SECRET, algorithm="HS256")
	return redirect("/pedidos")


def logout_view(request: HttpRequest) -> HttpResponse:
	request.session.flush()
	return redirect("/login")


def home(_request: HttpRequest) -> HttpResponse:
	return redirect("/pedidos")


def page_pedidos(request: HttpRequest) -> HttpResponse:
	gate = _require_login(request)
	if gate:
		return gate
	return _render_token_page(request, "web/pedidos.html", {"is_admin": _session_user(request).get("id_perfil") == 1})


def page_pagamentos(request: HttpRequest) -> HttpResponse:
	gate = _require_login(request)
	if gate:
		return gate
	return _render_token_page(request, "web/pagamentos.html", {"is_admin": _session_user(request).get("id_perfil") == 1})


def page_clientes(request: HttpRequest) -> HttpResponse:
	gate = _require_login(request)
	if gate:
		return gate
	user = _session_user(request)
	if user.get("id_perfil") != 1:
		return redirect("/pedidos")
	return _render_token_page(request, "web/clientes.html")


def page_produtos(request: HttpRequest) -> HttpResponse:
	gate = _require_login(request)
	if gate:
		return gate
	user = _session_user(request)
	if user.get("id_perfil") != 1:
		return redirect("/pedidos")
	return _render_token_page(request, "web/produtos.html")


def page_fornecedores(request: HttpRequest) -> HttpResponse:
	gate = _require_login(request)
	if gate:
		return gate
	user = _session_user(request)
	if user.get("id_perfil") != 1:
		return redirect("/pedidos")
	return _render_token_page(request, "web/fornecedores.html")


def page_usuarios(request: HttpRequest) -> HttpResponse:
	gate = _require_login(request)
	if gate:
		return gate
	user = _session_user(request)
	if user.get("id_perfil") != 1:
		return redirect("/pedidos")
	return _render_token_page(request, "web/usuarios.html")


def page_lancamentos(request: HttpRequest) -> HttpResponse:
	gate = _require_login(request)
	if gate:
		return gate
	user = _session_user(request)
	if user.get("id_perfil") != 1:
		return redirect("/pedidos")
	return _render_token_page(request, "web/lancamentos.html")


def page_relatorios(request: HttpRequest) -> HttpResponse:
	gate = _require_login(request)
	if gate:
		return gate
	return render(request, "web/relatorios.html", {"user": _session_user(request), "token": _ensure_session_token(request)})


def page_mudar_senha(request: HttpRequest) -> HttpResponse:
	gate = _require_login(request)
	if gate:
		return gate

	user_data = _session_user(request)
	user = Usuario.objects.filter(id_usuario=user_data.get("id_usuario")).first()
	if not user:
		request.session.flush()
		return redirect("/login")

	if request.method == "GET":
		return render(request, "web/mudar_senha.html", {"user": user_data})

	senha_atual = str(request.POST.get("senhaAtual", "")).strip()
	nova_senha = str(request.POST.get("novaSenha", "")).strip()
	confirmar_senha = str(request.POST.get("confirmarSenha", "")).strip()

	if not senha_atual or not nova_senha or not confirmar_senha:
		return render(request, "web/mudar_senha.html", {"user": user_data, "error": "Todos os campos são obrigatórios"})
	if nova_senha != confirmar_senha:
		return render(request, "web/mudar_senha.html", {"user": user_data, "error": "A confirmação da senha não confere"})
	if len(nova_senha) < 4:
		return render(request, "web/mudar_senha.html", {"user": user_data, "error": "A nova senha deve ter ao menos 4 caracteres"})
	if not _is_valid_password(user.senha, senha_atual):
		return render(request, "web/mudar_senha.html", {"user": user_data, "error": "Senha atual inválida"})

	user.senha = _hash_password(nova_senha)
	user.save(update_fields=["senha"])
	return render(request, "web/mudar_senha.html", {"user": user_data, "message": "Senha alterada com sucesso"})
