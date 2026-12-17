"""Send a client assertion instead of the secret when the source has one configured.

This is the only part that reaches into authentik's internals: it relies on
OAuth2Client.get_access_token_args / get_access_token_auth and on the Entra ID callback
view's client_class. The tests run against each authentik release to catch changes."""

from typing import Any

from requests.auth import AuthBase
from structlog.stdlib import get_logger

from authentik.common.oauth.constants import (
    CLIENT_ASSERTION,
    CLIENT_ASSERTION_TYPE,
    CLIENT_ASSERTION_TYPE_JWT,
)
from authentik_entra_assertion.assertion import build_client_assertion
from authentik_entra_assertion.models import ClientAssertion

LOGGER = get_logger()
_UNSET = object()


class ClientAssertionMixin:
    """Mix into an OAuth2Client subclass, before it in the bases"""

    _client_assertion: Any = _UNSET

    def get_client_assertion_config(self) -> ClientAssertion | None:
        if self._client_assertion is _UNSET:
            self._client_assertion = (
                ClientAssertion.objects.select_related("key", "source")
                .filter(source=self.source)
                .first()
            )
        return self._client_assertion

    def get_access_token_url(self) -> str:
        # Same resolution as OAuth2Client.get_access_token
        url = self.source.source_type.access_token_url or ""
        if self.source.source_type.urls_customizable and self.source.access_token_url:
            url = self.source.access_token_url
        return url

    def get_access_token_args(self, callback: str | None, code: str | None) -> dict[str, Any]:
        args = super().get_access_token_args(callback, code)
        config = self.get_client_assertion_config()
        if not config:
            return args
        # The assertion replaces the secret; never send both
        args.pop("client_secret", None)
        client_id = self.get_client_id()
        args["client_id"] = client_id
        args[CLIENT_ASSERTION_TYPE] = CLIENT_ASSERTION_TYPE_JWT
        args[CLIENT_ASSERTION] = build_client_assertion(
            config, self.request, client_id, self.get_access_token_url()
        )
        return args

    def get_access_token_auth(self) -> AuthBase | None:
        if self.get_client_assertion_config():
            return None
        return super().get_access_token_auth()


def install() -> None:
    """Swap the Entra ID callback's client for one that sends assertions"""
    from authentik.sources.oauth.types.entra_id import EntraIDClient, EntraIDOAuthCallback

    if issubclass(EntraIDOAuthCallback.client_class, ClientAssertionMixin):
        return

    class EntraIDAssertionClient(ClientAssertionMixin, EntraIDClient):
        """Entra ID client with client assertion support"""

    EntraIDOAuthCallback.client_class = EntraIDAssertionClient
    LOGGER.info("Installed client assertion support for Entra ID sources")
