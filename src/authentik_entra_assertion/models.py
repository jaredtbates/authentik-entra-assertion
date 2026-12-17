"""Client assertion settings, stored beside the OAuth source they apply to"""

from django.db import models
from rest_framework.serializers import BaseSerializer

from authentik.lib.models import SerializerModel

DEFAULT_FEDERATED_AUDIENCE = "api://AzureADTokenExchange"


class ClientAssertionMode(models.TextChoices):
    """How the identity provider verifies the assertion"""

    # Entra ID holds the certificate; iss and sub are the client ID
    CERTIFICATE = "certificate"
    # Entra ID trusts authentik as an issuer (federated identity credential) and fetches
    # the public key from authentik's JWKS
    FEDERATED = "federated"


class ClientAssertion(SerializerModel):
    """Authenticate an OAuth source to its token endpoint with a signed JWT
    (RFC 7523 / OIDC private_key_jwt) instead of its client secret.

    A source uses assertions exactly when it has one of these."""

    source = models.OneToOneField(
        "authentik_sources_oauth.OAuthSource",
        on_delete=models.CASCADE,
        primary_key=True,
        related_name="client_assertion",
    )
    key = models.ForeignKey(
        "authentik_crypto.CertificateKeyPair",
        on_delete=models.SET_NULL,
        null=True,
        related_name="+",
        help_text="Keypair that signs the assertions. Use an RSA key for Entra ID.",
    )
    mode = models.TextField(
        choices=ClientAssertionMode.choices, default=ClientAssertionMode.CERTIFICATE
    )
    subject = models.TextField(
        blank=True,
        default="",
        help_text=(
            "Federated mode: subject of the federated credential. Defaults to the source slug."
        ),
    )
    audience = models.TextField(
        blank=True,
        default="",
        help_text=(
            "Federated mode: audience of the federated credential. "
            f"Defaults to {DEFAULT_FEDERATED_AUDIENCE}."
        ),
    )
    issuer_base_url = models.TextField(
        blank=True,
        default="",
        help_text=(
            "Federated mode: public base URL of authentik, such as https://auth.example.com. "
            "The identity provider must match the issuer exactly, so set this when authentik "
            "is reachable under more than one hostname. Defaults to the request's hostname."
        ),
    )

    class Meta:
        verbose_name = "Client assertion"
        verbose_name_plural = "Client assertions"

    def __str__(self) -> str:
        return f"Client assertion for {self.source_id} ({self.mode})"

    @property
    def serializer(self) -> type[BaseSerializer]:
        from authentik_entra_assertion.api import ClientAssertionSerializer

        return ClientAssertionSerializer

    @property
    def is_federated(self) -> bool:
        return self.mode == ClientAssertionMode.FEDERATED

    @property
    def federated_subject(self) -> str:
        return self.subject or self.source.slug

    @property
    def federated_audience(self) -> str:
        return self.audience or DEFAULT_FEDERATED_AUDIENCE
