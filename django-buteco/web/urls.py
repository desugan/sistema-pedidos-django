from django.urls import path

from . import views

urlpatterns = [
    path("", views.home, name="home"),
    path("login", views.login_view, name="login"),
    path("logout", views.logout_view, name="logout"),
    path("pedidos", views.page_pedidos, name="pedidos"),
    path("pagamentos", views.page_pagamentos, name="pagamentos"),
    path("clientes", views.page_clientes, name="clientes"),
    path("produtos", views.page_produtos, name="produtos"),
    path("fornecedores", views.page_fornecedores, name="fornecedores"),
    path("usuarios", views.page_usuarios, name="usuarios"),
    path("lancamentos", views.page_lancamentos, name="lancamentos"),
    path("relatorios", views.page_relatorios, name="relatorios"),
    path("mudar-senha", views.page_mudar_senha, name="mudar_senha"),
]
