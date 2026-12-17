"""Client assertions for Entra ID sources, run inside a stock authentik"""

from base64 import urlsafe_b64encode

from cryptography.hazmat.primitives.hashes import SHA256
from django.test import RequestFactory, TestCase
from django.urls import reverse
from guardian.shortcuts import get_anonymous_user
from jwt import PyJWKSet, decode, get_unverified_header
from rest_framework.test import APITestCase

from authentik.blueprints.v1.importer import Importer
from authentik.common.oauth.constants import (
    CLIENT_ASSERTION,
    CLIENT_ASSERTION_TYPE,
    CLIENT_ASSERTION_TYPE_JWT,
)
from authentik.core.tests.utils import create_test_admin_user, create_test_cert
from authentik.crypto.models import CertificateKeyPair
from authentik.lib.generators import generate_id
from authentik.sources.oauth.models import OAuthSource
from authentik.sources.oauth.types.registry import registry
from authentik_entra_assertion.client import ClientAssertionMixin
from authentik_entra_assertion.models import (
    DEFAULT_FEDERATED_AUDIENCE,
    ClientAssertion,
    ClientAssertionMode,
)

TOKEN_URL = "https://login.microsoftonline.com/tenant-id/oauth2/v2.0/token"


def create_source(**kwargs) -> OAuthSource:
    data = {
        "name": generate_id(),
        "slug": generate_id(),
        "provider_type": "entraid",
        "access_token_url": TOKEN_URL,
        "consumer_key": generate_id(),
        # Entra ID sources require a secret in authentik; the plugin never sends it
        "consumer_secret": generate_id(),
    }
    data.update(kwargs)
    return OAuthSource.objects.create(**data)


def entra_client(source: OAuthSource):
    """The client authentik's Entra ID callback view really uses"""
    request = RequestFactory().get("/")
    request.session = {}
    request.user = get_anonymous_user()
    callback_view = registry.find_type("entraid").callback_view
    return callback_view.client_class(source, request)


class TestInstall(TestCase):
    def test_patched(self):
        """The plugin is loaded and has replaced the Entra ID client"""
        self.assertTrue(
            issubclass(
                registry.find_type("entraid").callback_view.client_class, ClientAssertionMixin
            )
        )

    def test_untouched_without_config(self):
        """Sources without client assertion settings keep sending their secret"""
        source = create_source()
        args = entra_client(source).get_access_token_args("", "code")
        self.assertEqual(args["client_secret"], source.consumer_secret)
        self.assertNotIn(CLIENT_ASSERTION, args)


class TestCertificateMode(TestCase):
    def setUp(self):
        self.keypair = create_test_cert()
        self.source = create_source()
        ClientAssertion.objects.create(source=self.source, key=self.keypair)

    def _decode(self, assertion: str) -> dict:
        return decode(
            assertion,
            self.keypair.certificate.public_key(),
            algorithms=["RS256"],
            audience=TOKEN_URL,
        )

    def test_token_args(self):
        """The assertion replaces the secret, in the body and not as basic auth"""
        client = entra_client(self.source)
        self.assertIsNone(client.get_access_token_auth())
        args = client.get_access_token_args("https://ak.example/callback", "code")
        self.assertEqual(args["client_id"], self.source.consumer_key)
        self.assertEqual(args[CLIENT_ASSERTION_TYPE], CLIENT_ASSERTION_TYPE_JWT)
        self.assertNotIn("client_secret", args)
        self.assertEqual(args["code"], "code")
        claims = self._decode(args[CLIENT_ASSERTION])
        self.assertEqual(claims["iss"], self.source.consumer_key)
        self.assertEqual(claims["sub"], self.source.consumer_key)
        self.assertEqual(claims["aud"], TOKEN_URL)
        self.assertLessEqual(claims["exp"] - claims["iat"], 600)
        self.assertTrue(claims["jti"])

    def test_headers(self):
        """The header carries the certificate thumbprints Entra ID matches"""
        args = entra_client(self.source).get_access_token_args("", "code")
        header = get_unverified_header(args[CLIENT_ASSERTION])
        self.assertEqual(header["alg"], "RS256")
        self.assertEqual(header["typ"], "JWT")
        expected = (
            urlsafe_b64encode(self.keypair.certificate.fingerprint(SHA256())).decode().rstrip("=")
        )
        self.assertEqual(header["x5t#S256"], expected)
        self.assertIn("x5t", header)

    def test_unique_jti(self):
        client = entra_client(self.source)
        first = self._decode(client.get_access_token_args("", "code")[CLIENT_ASSERTION])
        second = self._decode(client.get_access_token_args("", "code")[CLIENT_ASSERTION])
        self.assertNotEqual(first["jti"], second["jti"])

    def test_missing_key(self):
        """Without a key the login fails loudly instead of sending nothing"""
        ClientAssertion.objects.filter(source=self.source).update(key=None)
        with self.assertRaises(ValueError):
            entra_client(self.source).get_access_token_args("", "code")


class TestFederatedMode(TestCase):
    def setUp(self):
        self.keypair = create_test_cert()
        self.source = create_source()
        self.config = ClientAssertion.objects.create(
            source=self.source, key=self.keypair, mode=ClientAssertionMode.FEDERATED
        )
        self.issuer = f"http://testserver/source/oauth/federation/{self.source.slug}"
        self.well_known = (
            f"/source/oauth/federation/{self.source.slug}/.well-known/openid-configuration"
        )

    def _assertion(self) -> str:
        return entra_client(self.source).get_access_token_args("", "code")[CLIENT_ASSERTION]

    def test_claims(self):
        """iss is authentik; sub and aud default to the slug and Entra's exchange audience"""
        assertion = self._assertion()
        header = get_unverified_header(assertion)
        self.assertEqual(header["kid"], self.keypair.kid)
        self.assertNotIn("x5t#S256", header)
        claims = decode(
            assertion,
            self.keypair.certificate.public_key(),
            algorithms=["RS256"],
            audience=DEFAULT_FEDERATED_AUDIENCE,
            issuer=self.issuer,
        )
        self.assertEqual(claims["sub"], self.source.slug)

    def test_custom_subject_audience(self):
        self.config.subject = "authentik-prod"
        self.config.audience = "api://custom"
        self.config.save()
        claims = decode(
            self._assertion(),
            self.keypair.certificate.public_key(),
            algorithms=["RS256"],
            audience="api://custom",
        )
        self.assertEqual(claims["sub"], "authentik-prod")

    def test_discovery_verifies_assertion(self):
        """Follow Entra's path: discovery, JWKS, then verify the signature"""
        config = self.client.get(self.well_known)
        self.assertEqual(config.status_code, 200)
        self.assertEqual(config["Access-Control-Allow-Origin"], "*")
        self.assertEqual(config.json()["issuer"], self.issuer)
        jwks = self.client.get(config.json()["jwks_uri"])
        self.assertEqual(jwks.status_code, 200)
        keys = jwks.json()["keys"]
        self.assertEqual(len(keys), 1)
        self.assertNotIn("d", keys[0])  # never the private key

        assertion = self._assertion()
        jwk = PyJWKSet.from_dict(jwks.json())[get_unverified_header(assertion)["kid"]]
        claims = decode(
            assertion, jwk.key, algorithms=["RS256"], audience=DEFAULT_FEDERATED_AUDIENCE
        )
        self.assertEqual(claims["iss"], config.json()["issuer"])

    def test_endpoints_hidden(self):
        """Certificate mode, disabled sources and unknown slugs publish nothing"""
        jwks = f"/source/oauth/federation/{self.source.slug}/jwks/"
        self.config.mode = ClientAssertionMode.CERTIFICATE
        self.config.save()
        self.assertEqual(self.client.get(self.well_known).status_code, 404)
        self.assertEqual(self.client.get(jwks).status_code, 404)
        self.config.mode = ClientAssertionMode.FEDERATED
        self.config.save()
        self.source.enabled = False
        self.source.save()
        self.assertEqual(self.client.get(self.well_known).status_code, 404)
        self.assertEqual(self.client.get("/source/oauth/federation/nope/jwks/").status_code, 404)

    def test_pinned_issuer(self):
        """A pinned base URL wins over the request's hostname everywhere"""
        self.config.issuer_base_url = "https://auth.example.com"
        self.config.save()
        pinned = f"https://auth.example.com/source/oauth/federation/{self.source.slug}"
        config = self.client.get(self.well_known, HTTP_HOST="other.example.net").json()
        self.assertEqual(config["issuer"], pinned)
        self.assertEqual(config["jwks_uri"], f"{pinned}/jwks/")
        claims = decode(
            self._assertion(),
            self.keypair.certificate.public_key(),
            algorithms=["RS256"],
            audience=DEFAULT_FEDERATED_AUDIENCE,
        )
        self.assertEqual(claims["iss"], pinned)

    def test_source_routes_intact(self):
        """Mounting under source/oauth/ leaves authentik's own OAuth routes working"""
        url = reverse(
            "authentik_sources_oauth:oauth-client-login", kwargs={"source_slug": self.source.slug}
        )
        self.assertNotEqual(self.client.get(url).status_code, 404)


class TestAPI(APITestCase):
    def setUp(self):
        self.client.force_login(create_test_admin_user())
        self.keypair = create_test_cert()
        self.source = create_source(enabled=False)
        self.list_url = reverse("authentik_api:clientassertion-list")

    def _create(self, **kwargs):
        data = {"source": str(self.source.pk), "key": str(self.keypair.pk)}
        data.update(kwargs)
        return self.client.post(self.list_url, data, content_type="application/json")

    def test_create_and_issuer(self):
        res = self._create(mode="federated", issuer_base_url="https://auth.example.com/")
        self.assertEqual(res.status_code, 201, res.content)
        body = res.json()
        self.assertEqual(body["issuer_base_url"], "https://auth.example.com")
        self.assertEqual(
            body["federation_issuer"],
            f"https://auth.example.com/source/oauth/federation/{self.source.slug}",
        )
        detail = self.client.get(
            reverse("authentik_api:clientassertion-detail", kwargs={"slug": self.source.slug})
        )
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.json()["mode"], "federated")

    def test_requires_key(self):
        res = self._create(key=None)
        self.assertEqual(res.status_code, 400)
        self.assertIn("key", res.json())

    def test_requires_private_key(self):
        public_only = CertificateKeyPair.objects.create(
            name=generate_id(), certificate_data=self.keypair.certificate_data
        )
        res = self._create(key=str(public_only.pk))
        self.assertEqual(res.status_code, 400)
        self.assertIn("key", res.json())

    def test_entra_only(self):
        github = create_source(provider_type="github")
        res = self._create(source=str(github.pk))
        self.assertEqual(res.status_code, 400)
        self.assertIn("source", res.json())

    def test_issuer_base_url_validation(self):
        for bad in ["auth.example.com", "ftp://auth.example.com", "https://a.example/path"]:
            res = self._create(issuer_base_url=bad)
            self.assertEqual(res.status_code, 400, bad)
            self.assertIn("issuer_base_url", res.json())

    def test_source_api_unaffected(self):
        """The plugin's API prefix doesn't shadow OAuth source detail routes"""
        res = self.client.get(
            reverse("authentik_api:oauthsource-detail", kwargs={"slug": self.source.slug})
        )
        self.assertEqual(res.status_code, 200)


class TestBlueprint(TestCase):
    def test_blueprint(self):
        """Settings can be managed with a blueprint, referencing source and key by name"""
        keypair = create_test_cert()
        source = create_source()
        importer = Importer.from_string(f"""
version: 1
entries:
  - model: authentik_entra_assertion.clientassertion
    identifiers:
      source: !Find [authentik_sources_oauth.oauthsource, [slug, {source.slug}]]
    attrs:
      key: !Find [authentik_crypto.certificatekeypair, [name, {keypair.name}]]
      mode: federated
      issuer_base_url: https://auth.example.com
""")
        valid, logs = importer.validate()
        self.assertTrue(valid, logs)
        self.assertTrue(importer.apply())
        config = ClientAssertion.objects.get(source=source)
        self.assertEqual(config.key, keypair)
        self.assertEqual(config.mode, ClientAssertionMode.FEDERATED)
