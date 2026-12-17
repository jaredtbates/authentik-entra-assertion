"""URLs: federation endpoints under /source/oauth/federation/, API under
/api/v3/sources/client_assertions/"""

from django.urls import path

from authentik_entra_assertion.api import ClientAssertionViewSet
from authentik_entra_assertion.views import FederationConfigurationView, FederationJWKSView

urlpatterns = [
    path(
        "<slug:source_slug>/.well-known/openid-configuration",
        FederationConfigurationView.as_view(),
        name="federation-configuration",
    ),
    path("<slug:source_slug>/jwks/", FederationJWKSView.as_view(), name="federation-jwks"),
]

# Not under sources/oauth/, where the OAuth source routes would read it as a source slug
api_urlpatterns = [
    ("sources/client_assertions", ClientAssertionViewSet),
]
