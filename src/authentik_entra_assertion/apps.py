"""App config"""

from authentik.blueprints.apps import ManagedAppConfig


class AuthentikEntraAssertionConfig(ManagedAppConfig):
    """Client assertions for Entra ID sources"""

    # authentik only mounts URLs and API routes for apps whose name starts with "authentik"
    name = "authentik_entra_assertion"
    label = "authentik_entra_assertion"
    verbose_name = "authentik Entra ID client assertions"
    # Federated issuers are https://<host>/source/oauth/federation/<source slug>
    mountpoint = "source/oauth/federation/"
    default = True

    def ready(self) -> None:
        from authentik_entra_assertion.client import install

        install()
        super().ready()
