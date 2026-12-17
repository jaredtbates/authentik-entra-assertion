# authentik-entra-assertion

A plugin for [authentik](https://goauthentik.io) that lets an **Entra ID** OAuth source
authenticate to Microsoft's token endpoint with a signed JWT (OAuth `private_key_jwt`,
RFC 7523) instead of a client secret. It supports two modes:

- **Certificate**: you upload a certificate to the Entra app registration, and authentik
  signs with its private key.
- **Federated** (workload identity federation): Entra trusts authentik as an OIDC issuer
  through a federated identity credential. authentik publishes the discovery document and
  JWKS that Entra uses to verify each assertion. No secret or certificate is stored in Entra.

authentik itself is not modified. The plugin runs on the official image and loads through
authentik's `data.user_settings` hook. Its settings live in a separate table, so its
migrations never conflict with authentik's.

## Image

CI publishes the official authentik image with the plugin added, for each authentik
version:

```
ghcr.io/jaredtbates/authentik-entra-assertion:2026.11.0              # moves with new plugin builds
ghcr.io/jaredtbates/authentik-entra-assertion:2026.11.0-<commit>     # pinned
```

Use it for **both** the server and worker services. Nothing else in your compose file
changes.

The repository is private, so the image is too. Either add a GitHub token with
`read:packages` as a registry credential where you deploy, or make the package public
(GitHub > Packages > authentik-entra-assertion > Package settings).

### Upgrading authentik

A daily CI run checks for a new authentik release, runs the plugin's tests inside it, and
publishes `:<new version>` if they pass. If they fail, nothing is published, and GitHub
emails you about the failed run. To upgrade, change the tag in your deployment, just as
you would with the official image. Update `AUTHENTIK_VERSION` in this repository to
the version you run.

To build a specific version by hand, run the `ci` workflow from the Actions tab with that
version.

## Setup

1. **Keypair.** In authentik, go to System > Certificates and create or import an **RSA**
   keypair (for example `entra-id-assertion`).
2. **Entra ID source.** Create or edit the Entra ID OAuth source as usual. authentik's form
   still requires a client secret for Entra ID. Enter any placeholder: once the plugin is
   configured for the source, the secret is never sent.
3. **Turn on assertions for the source.** Edit
   [`blueprints/entra-client-assertion.yaml`](blueprints/entra-client-assertion.yaml)
   (source slug, keypair name, mode, base URL), then add it under Customization >
   Blueprints or put it in your blueprints folder. Or call the API:

   ```
   POST /api/v3/sources/client_assertions/
   {"source": "<source pk>", "key": "<keypair pk>", "mode": "federated",
    "issuer_base_url": "https://auth.example.com"}
   ```

   `GET /api/v3/sources/client_assertions/<source slug>/` returns `federation_issuer`,
   the exact issuer to enter in Entra.
4. **Entra app registration** > Certificates & secrets:
   - Certificate mode: upload the keypair's certificate (download it from System >
     Certificates).
   - Federated mode: Federated credentials > Add credential > *Other issuer*:
     - Issuer: `https://auth.example.com/source/oauth/federation/<source slug>`
     - Subject identifier: the source slug, unless you set `subject`
     - Audience: `api://AzureADTokenExchange`, unless you set `audience`

   Entra fetches `<issuer>/.well-known/openid-configuration` and its `jwks_uri`, so both
   must be reachable from the internet.
5. Delete the old client secret from the app registration once logins work.

Removing a source's client assertion settings (API `DELETE`, or a blueprint entry with
`state: absent`) returns it to sending its client secret.

## Moving from the patched fork image

The fork (`ghcr.io/jaredtbates/authentik-server:*-entra*`) stored these settings as columns
on authentik's own OAuth source table. If you deployed it, revert those columns while still
running the fork image, then switch images:

```
ak migrate authentik_sources_oauth 0016
```

Then set up the source again as above. The federation URLs are unchanged, so an existing
Entra federated credential keeps working.

## Uninstalling

Drop the plugin's table while the plugin image is still running, then switch back to the
official image:

```
ak migrate authentik_entra_assertion zero
```

## How it works

| File | Role |
| --- | --- |
| `src/data/user_settings.py` | authentik imports this at startup and adds the app to `INSTALLED_APPS` |
| `apps.py` | Mounts the federation endpoints under `/source/oauth/federation/` and installs the client patch |
| `models.py` | `ClientAssertion`: one row per source (key, mode, subject, audience, issuer base URL) |
| `client.py` | Subclasses authentik's Entra ID client to send the assertion instead of the secret. The only code that relies on authentik internals. |
| `assertion.py` | Builds and signs the JWT |
| `views.py` | Discovery document and JWKS for federated mode |
| `api.py` | REST API and blueprint serializer |

Its migration depends on `__first__` of authentik's apps, not on a numbered migration, so
it applies to any authentik version.

## Development

```
scripts/test.sh [authentik version]    # tests, inside the official image
scripts/smoke.sh                       # boots the built image with Postgres, checks the plugin loaded
```

Both need only Docker.
