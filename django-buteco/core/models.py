from django.db import models


class AppConfig(models.Model):
	id_config = models.AutoField(primary_key=True)
	config_key = models.CharField(max_length=80, unique=True)
	config_value = models.TextField(null=True, blank=True)
	updated_at = models.DateTimeField(auto_now=True)

	class Meta:
		managed = False
		db_table = "app_config"


class Cliente(models.Model):
	id_cliente = models.AutoField(primary_key=True)
	nome = models.CharField(max_length=150)
	status = models.CharField(max_length=50)
	contato = models.CharField(max_length=45, null=True, blank=True)

	class Meta:
		managed = False
		db_table = "cliente"


class Financeiro(models.Model):
	id_financeiro = models.AutoField(primary_key=True)
	limite_credito = models.FloatField(default=0)
	saldo_utilizado = models.FloatField(default=0)
	ultimo_limite = models.FloatField(default=0)
	data_criacao = models.DateTimeField()
	usuario_alteracao = models.CharField(max_length=255)
	cliente = models.OneToOneField(Cliente, models.DO_NOTHING, db_column="id_cliente", related_name="financeiro")

	class Meta:
		managed = False
		db_table = "financeiro"


class Perfil(models.Model):
	id_perfil = models.AutoField(primary_key=True)
	perfil = models.CharField(max_length=50)

	class Meta:
		managed = False
		db_table = "perfil"


class Usuario(models.Model):
	id_usuario = models.AutoField(primary_key=True)
	cliente = models.ForeignKey(Cliente, models.DO_NOTHING, db_column="id_cliente")
	perfil = models.ForeignKey(Perfil, models.DO_NOTHING, db_column="id_perfil")
	usuario = models.CharField(max_length=255)
	senha = models.CharField(max_length=255)

	class Meta:
		managed = False
		db_table = "usuario"


class Produto(models.Model):
	id_produto = models.AutoField(primary_key=True)
	nome = models.CharField(max_length=255)
	valor = models.FloatField()
	oldvalor = models.FloatField(null=True, blank=True)
	marca = models.CharField(max_length=255)
	saldo = models.FloatField()

	class Meta:
		managed = False
		db_table = "produto"


class Pedido(models.Model):
	id_pedido = models.AutoField(primary_key=True)
	cliente = models.ForeignKey(Cliente, models.DO_NOTHING, db_column="id_cliente")
	total = models.FloatField(default=0)
	data = models.DateTimeField()
	status = models.CharField(max_length=50)
	autorizado = models.CharField(max_length=45, null=True, blank=True)
	data_autorizado = models.DateTimeField(null=True, blank=True)

	class Meta:
		managed = False
		db_table = "pedido"


class PedidoItem(models.Model):
	id_item_pedido = models.AutoField(primary_key=True)
	pedido = models.ForeignKey(Pedido, models.DO_NOTHING, db_column="id_pedido", related_name="itens")
	produto = models.ForeignKey(Produto, models.DO_NOTHING, db_column="id_produto")
	qtd = models.FloatField()
	vlr_item = models.FloatField()
	vlr_total = models.FloatField()
	vlr_custo = models.FloatField(default=0)
	saldo_item = models.FloatField(null=True, blank=True)

	class Meta:
		managed = False
		db_table = "pedido_item"


class Fornecedor(models.Model):
	id_fornecedor = models.AutoField(primary_key=True)
	razao = models.CharField(max_length=255)
	cnpj = models.CharField(max_length=45, null=True, blank=True)
	status = models.CharField(max_length=50, default="ATIVO")
	data = models.DateTimeField(null=True, blank=True)
	id_usuario = models.IntegerField(null=True, blank=True)

	class Meta:
		managed = False
		db_table = "fornecedor"


class Lancamento(models.Model):
	id_lancamento = models.AutoField(primary_key=True)
	fornecedor = models.ForeignKey(Fornecedor, models.DO_NOTHING, db_column="id_fornecedor")
	data = models.DateTimeField()
	total = models.FloatField(default=0)
	documento = models.CharField(max_length=45)
	chave = models.CharField(max_length=45, null=True, blank=True)
	id_usuario = models.IntegerField()
	data_lancamento = models.DateTimeField()
	status = models.CharField(max_length=50, default="PENDENTE")

	class Meta:
		managed = False
		db_table = "lancamento"


class LancamentoItem(models.Model):
	id_item_lancamento = models.AutoField(primary_key=True)
	lancamento = models.ForeignKey(Lancamento, models.DO_NOTHING, db_column="id_lancamento", related_name="itens")
	produto = models.ForeignKey(Produto, models.DO_NOTHING, db_column="id_produto")
	qtd = models.FloatField()
	vlr_item = models.FloatField()
	vlr_total = models.FloatField()

	class Meta:
		managed = False
		db_table = "lancamento_item"


class Pagamento(models.Model):
	id_pagamento = models.AutoField(primary_key=True)
	valor = models.FloatField()
	qrcode = models.TextField()
	chavepix = models.CharField(max_length=255)
	status = models.CharField(max_length=50)
	data_criacao = models.DateTimeField()
	cliente = models.ForeignKey(Cliente, models.DO_NOTHING, db_column="id_cliente")
	data_pagamento = models.DateTimeField(null=True, blank=True)

	class Meta:
		managed = False
		db_table = "pagamento"


class PagamentoPedido(models.Model):
	id_pagamento_pedido = models.AutoField(primary_key=True)
	pedido = models.ForeignKey(Pedido, models.DO_NOTHING, db_column="id_pedido")
	pagamento = models.ForeignKey(Pagamento, models.DO_NOTHING, db_column="id_pagamento", related_name="pagamentopedido")

	class Meta:
		managed = False
		db_table = "pagamentopedido"
