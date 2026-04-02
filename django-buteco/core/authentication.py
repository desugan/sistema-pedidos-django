import jwt
from django.conf import settings
from rest_framework import authentication, exceptions


class ApiTokenUser:
    def __init__(self, payload: dict):
        self.payload = payload
        self.id_usuario = payload.get("id_usuario")
        self.usuario = payload.get("usuario")
        self.id_perfil = payload.get("id_perfil")
        self.id_cliente = payload.get("id_cliente")
        self.is_authenticated = True


class LegacyJWTAuthentication(authentication.BaseAuthentication):
    keyword = "Bearer"

    def authenticate(self, request):
        auth = authentication.get_authorization_header(request).split()
        if not auth:
            return None

        if auth[0].decode("utf-8") != self.keyword:
            raise exceptions.AuthenticationFailed("Token inválido ou expirado")

        if len(auth) != 2:
            raise exceptions.AuthenticationFailed("Token inválido ou expirado")

        token = auth[1].decode("utf-8")

        try:
            payload = jwt.decode(token, settings.JWT_SECRET, algorithms=["HS256"])
        except jwt.PyJWTError as exc:
            raise exceptions.AuthenticationFailed("Token inválido ou expirado") from exc

        return (ApiTokenUser(payload), token)
