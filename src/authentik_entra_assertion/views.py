"""OIDC issuer metadata for federated client assertions.

Entra ID fetches ``{issuer}/.well-known/openid-configuration``, then the ``jwks_uri`` it
names, to verify the assertions authentik signs for a source."""

from django.http import Http404, HttpRequest, HttpResponse, JsonResponse
from django.views import View

from authentik.providers.oauth2.models import JWTAlgorithms
from authentik.providers.oauth2.views.jwks import JWKSView
from authentik_entra_assertion.assertion import federation_issuer, federation_url
from authentik_entra_assertion.models import ClientAssertion, ClientAssertionMode


class FederationView(View):
    """Only exists for enabled sources in federated mode with a key"""

    config: ClientAssertion

    def dispatch(self, request: HttpRequest, source_slug: str) -> HttpResponse:
        config = (
            ClientAssertion.objects.select_related("source", "key")
            .filter(
                source__slug=source_slug,
                source__enabled=True,
                mode=ClientAssertionMode.FEDERATED,
                key__isnull=False,
            )
            .first()
        )
        if not config:
            raise Http404
        self.config = config
        response = super().dispatch(request)
        response["Access-Control-Allow-Origin"] = "*"
        return response


class FederationConfigurationView(FederationView):
    """Minimal OpenID Provider metadata: just enough to locate the signing key"""

    def get(self, request: HttpRequest) -> HttpResponse:
        return JsonResponse(
            {
                "issuer": federation_issuer(request, self.config),
                "jwks_uri": federation_url(request, self.config, "federation-jwks"),
                # Required by OpenID Connect Discovery; no ID tokens are issued here
                "response_types_supported": ["id_token"],
                "subject_types_supported": ["public"],
                "id_token_signing_alg_values_supported": [
                    JWTAlgorithms.from_public_key(self.config.key.public_key)
                ],
            }
        )


class FederationJWKSView(FederationView):
    """Public key that verifies this source's assertions"""

    def get(self, request: HttpRequest) -> HttpResponse:
        jwk = JWKSView.get_jwk_for_key(self.config.key, "sig")
        return JsonResponse({"keys": [jwk] if jwk else []})
