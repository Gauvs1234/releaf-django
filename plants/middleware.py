from channels.db import database_sync_to_async
from channels.security.websocket import AllowedHostsOriginValidator
from django.contrib.auth.models import AnonymousUser
from rest_framework.exceptions import AuthenticationFailed
from rest_framework_simplejwt.authentication import JWTAuthentication


@database_sync_to_async
def _get_user_for_token(raw_token):
    authentication = JWTAuthentication()
    try:
        token = authentication.get_validated_token(raw_token)
        return authentication.get_user(token)
    except AuthenticationFailed:
        return AnonymousUser()


class JWTAuthMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        headers = dict(scope.get("headers", []))
        authorization = headers.get(b"authorization", b"").decode("latin1")
        scheme, separator, raw_token = authorization.partition(" ")

        user = AnonymousUser()
        if separator and scheme.lower() == "bearer" and raw_token.strip():
            user = await _get_user_for_token(raw_token.strip())

        scope = {**scope, "user": user}
        await self.app(scope, receive, send)


class OptionalOriginValidator:
    def __init__(self, app):
        self.app = app
        self.origin_validator = AllowedHostsOriginValidator(app)

    async def __call__(self, scope, receive, send):
        has_origin = any(
            name == b"origin" for name, _ in scope.get("headers", [])
        )
        if has_origin:
            await self.origin_validator(scope, receive, send)
            return
        await self.app(scope, receive, send)
