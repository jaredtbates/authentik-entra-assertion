"""API and blueprint serializer"""

from urllib.parse import urlsplit

from rest_framework.exceptions import ValidationError
from rest_framework.fields import SerializerMethodField
from rest_framework.viewsets import ModelViewSet

from authentik.core.api.utils import ModelSerializer
from authentik.crypto.models import CertificateKeyPair
from authentik.sources.oauth.models import OAuthSource
from authentik_entra_assertion.assertion import federation_issuer
from authentik_entra_assertion.models import ClientAssertion

SUPPORTED_PROVIDER_TYPES = ("entraid",)


class ClientAssertionSerializer(ModelSerializer):
    """Client assertion settings for one OAuth source"""

    federation_issuer = SerializerMethodField()

    def get_federation_issuer(self, instance: ClientAssertion) -> str | None:
        """Issuer to enter in Entra ID's federated credential"""
        if "request" not in self.context or not instance.is_federated:
            return None
        return federation_issuer(self.context["request"], instance)

    def validate_source(self, source: OAuthSource) -> OAuthSource:
        if source.provider_type not in SUPPORTED_PROVIDER_TYPES:
            raise ValidationError(
                f"Only Entra ID sources are supported, not {source.provider_type}."
            )
        return source

    def validate_key(self, key: CertificateKeyPair | None) -> CertificateKeyPair:
        if not key:
            raise ValidationError("A keypair is required.")
        if not key.private_key:
            raise ValidationError("The selected keypair has no usable private key.")
        return key

    def validate_issuer_base_url(self, value: str) -> str:
        """Only an origin: the path comes from the plugin's routes, so the issuer always
        resolves to the discovery endpoint"""
        if not value:
            return value
        url = urlsplit(value)
        if url.scheme not in ("http", "https") or not url.netloc:
            raise ValidationError("Enter an absolute URL, such as https://auth.example.com.")
        if url.path.strip("/") or url.query or url.fragment:
            raise ValidationError(
                "Enter only the scheme and hostname, such as https://auth.example.com."
            )
        return f"{url.scheme}://{url.netloc}"

    class Meta:
        model = ClientAssertion
        fields = [
            "source",
            "key",
            "mode",
            "subject",
            "audience",
            "issuer_base_url",
            "federation_issuer",
        ]
        extra_kwargs = {"key": {"required": True, "allow_null": False}}


class ClientAssertionViewSet(ModelViewSet):
    """Client assertion settings, one per OAuth source, looked up by source slug"""

    queryset = ClientAssertion.objects.select_related("source", "key")
    serializer_class = ClientAssertionSerializer
    lookup_field = "source__slug"
    lookup_url_kwarg = "slug"
    ordering = ["source__slug"]
    search_fields = ["source__slug", "source__name"]
    filterset_fields = ["mode"]
