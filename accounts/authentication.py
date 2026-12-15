from rest_framework.authentication import BaseAuthentication, get_authorization_header
from rest_framework.exceptions import AuthenticationFailed

from accounts.models import AuthToken, hash_token


class BearerTokenAuthentication(BaseAuthentication):
    keyword = "bearer"

    def authenticate(self, request):
        header = get_authorization_header(request).split()
        if not header:
            return None
        if len(header) != 2 or header[0].lower() != self.keyword.encode():
            raise AuthenticationFailed()
        try:
            raw = header[1].decode()
        except UnicodeError as exc:
            raise AuthenticationFailed() from exc
        token = AuthToken.objects.select_related("user").filter(key_hash=hash_token(raw)).first()
        if token is None or not token.user.is_active:
            raise AuthenticationFailed()
        return token.user, token

    def authenticate_header(self, request):
        return "Bearer"
