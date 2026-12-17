"""Build client assertions and the federation URLs they name"""

from base64 import urlsafe_b64encode
from datetime import timedelta

from cryptography.hazmat.primitives.hashes import SHA1, SHA256
from django.http import HttpRequest
from django.urls import reverse
from django.utils.timezone import now
from jwt import encode

from authentik.lib.generators import generate_id
from authentik.providers.oauth2.models import JWTAlgorithms
from authentik_entra_assertion.models import ClientAssertion

# Entra ID rejects assertions valid for longer than 10 minutes; stay well below that
CLIENT_ASSERTION_LIFETIME = timedelta(minutes=5)
WELL_KNOWN_SUFFIX = "/.well-known/openid-configuration"


def _b64_thumbprint(data: bytes) -> str:
    return urlsafe_b64encode(data).decode().rstrip("=")


def federation_url(request: HttpRequest, config: ClientAssertion, name: str) -> str:
    """Absolute URL of a federation endpoint, on the pinned base URL if there is one"""
    path = reverse(f"authentik_entra_assertion:{name}", kwargs={"source_slug": config.source.slug})
    if config.issuer_base_url:
        # reverse() already includes authentik's web.path prefix
        return config.issuer_base_url.rstrip("/") + path
    return request.build_absolute_uri(path)


def federation_issuer(request: HttpRequest, config: ClientAssertion) -> str:
    """Issuer of the source's federated assertions.

    No trailing slash, since relying parties append the well-known path to it."""
    return federation_url(request, config, "federation-configuration").removesuffix(
        WELL_KNOWN_SUFFIX
    )


def build_client_assertion(
    config: ClientAssertion, request: HttpRequest, client_id: str, token_url: str
) -> str:
    """Sign a client assertion JWT (RFC 7523 section 3).

    Certificate mode uses the shape Entra ID expects for certificate credentials: iss and
    sub are the client ID, aud is the token endpoint, and the header names the certificate
    thumbprint. In federated mode authentik is the issuer, and iss, sub and aud must match
    the federated credential; Entra ID verifies the signature with authentik's JWKS."""
    keypair = config.key
    if not keypair or not keypair.private_key:
        raise ValueError("Client assertions need a keypair with a private key")
    private_key = keypair.private_key
    headers = {"typ": "JWT"}
    if keypair.kid:
        headers["kid"] = keypair.kid
    if config.is_federated:
        claims = {
            "iss": federation_issuer(request, config),
            "sub": config.federated_subject,
            "aud": config.federated_audience,
        }
    else:
        claims = {"iss": client_id, "sub": client_id, "aud": token_url}
        headers["x5t"] = _b64_thumbprint(keypair.certificate.fingerprint(SHA1()))  # nosec
        headers["x5t#S256"] = _b64_thumbprint(keypair.certificate.fingerprint(SHA256()))
    issued_at = now()
    payload = {
        **claims,
        "jti": generate_id(),
        "iat": int(issued_at.timestamp()),
        "nbf": int(issued_at.timestamp()),
        "exp": int((issued_at + CLIENT_ASSERTION_LIFETIME).timestamp()),
    }
    return encode(
        payload,
        private_key,
        algorithm=JWTAlgorithms.from_private_key(private_key),
        headers=headers,
    )
