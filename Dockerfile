# check=skip=InvalidDefaultArgInFrom
# The official authentik image plus this plugin. Nothing in authentik itself is changed:
# the plugin is copied into the image's Python environment, and authentik loads it through
# data.user_settings at startup.
# No default: the version comes from the AUTHENTIK_VERSION file, via --build-arg
ARG AUTHENTIK_VERSION

FROM ghcr.io/goauthentik/server:${AUTHENTIK_VERSION} AS plugin

USER root
COPY src/ /tmp/plugin/
# site-packages/data/ joins /data as one namespace package, so a volume mounted at /data
# doesn't hide user_settings.py.
RUN set -eu; \
    site="$(python -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')"; \
    cp -r /tmp/plugin/authentik_entra_assertion "$site/"; \
    mkdir -p "$site/data"; \
    cp /tmp/plugin/data/user_settings.py "$site/data/"; \
    test ! -e /data/__init__.py; \
    rm -rf /tmp/plugin
USER 1000

# Test kit: authentik's own test runner and the pinned test libraries it imports
# (selenium only because its pytest plugin imports it)
FROM plugin AS test
USER root
COPY --from=ghcr.io/astral-sh/uv:0.13.9 /uv /bin/uv
RUN set -eu; \
    pins="$(python -c 'import tomllib; \
dev = tomllib.load(open("/pyproject.toml", "rb"))["dependency-groups"]["dev"]; \
print(" ".join(d for d in dev if d.split("==")[0] in ("pytest", "pytest-django", "freezegun", "selenium")))')"; \
    echo "Installing $pins"; \
    uv pip install --python /ak-root/.venv/bin/python --no-cache $pins
USER 1000
# The runner writes unittest.xml to the working directory
WORKDIR /tmp
ENTRYPOINT ["python", "/manage.py", "test"]
CMD ["authentik_entra_assertion"]

FROM plugin AS final
