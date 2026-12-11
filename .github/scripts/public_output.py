"""Closed publication vocabulary for repository checks."""

import contextlib
import io
import os
import re
import sys
import unittest


# New paths require review before their spelling can enter public diagnostics.
PUBLIC_PATHS = frozenset("""
.gitattributes .gitignore .githooks/pre-commit .git/config
AGENTS.md GLOSSARY.md README.md azure.yaml probe.txt
.github/fixtures/checkers/README.md
.github/fixtures/checkers/exports.json
.github/fixtures/checkers/private-output-workflows.json
.github/fixtures/checkers/public-output-workflows.json
.github/fixtures/checkers/public-primary-exports.json
.github/fixtures/checkers/producer-inventory-workflows.json
.github/fixtures/checkers/deployment-quiet-workflows.json
.github/fixtures/checkers/quiet-execution-settings.json
.github/fixtures/checkers/quiet-key-allowlists.json
.github/fixtures/checkers/reusable-workflows.json
.github/fixtures/checkers/snapshot-quiet-workflows.json
.github/fixtures/checkers/workflows.json
.github/fixtures/checkers/zero-indent-exports.json
.github/workflow-registry.json
.github/fixtures/ci-diagnostic-addresses.json
.github/fixtures/release-acceptance/complete.json
.github/fixtures/release-acceptance/rejected.json
.github/fixtures/m365-package/README.md
.github/fixtures/m365-package/manifest.json
.github/fixtures/m365-package/native-manifest.json
.github/fixtures/m365-package/native-metadata.json
.github/scripts/check-checkers.py
.github/scripts/check-ci-azure-private-output.py
.github/scripts/check-ci-diagnostics.py
.github/scripts/check-ci-front-door-snapshot.py
.github/scripts/check-ci-front-door-deploy.py
.github/scripts/check-ci-m365-package.py
.github/scripts/check-ci-m365-package-mutations.py
.github/scripts/ci_test_io.py
.github/scripts/check-ci-private-output.py
.github/scripts/check-ci-public-output.py
.github/scripts/check-ci-unregistered.py
.github/scripts/check-front-door-unregistered.py
.github/scripts/check-ci-redaction.py
.github/scripts/check-ci-release-acceptance.py
.github/scripts/check-ci-reruns.py
.github/scripts/check-front-door-snapshot.py
.github/scripts/check-public-export.py
.github/scripts/check-repo.py
.github/scripts/public_output.py
.github/scripts/prepare-python.py
.github/scripts/check-public-command.py
.github/scripts/workflow_rules.py
.github/scripts/workflow_yaml.py
.github/workflows/azure-login.yml
.github/workflows/checks.yml
.github/workflows/alternate-checks.yml
.github/workflows/deploy-destroy.yml
.github/workflows/front-door-snapshot.yml
.github/workflows/front-door-deploy.yml
.github/workflows/power-platform-login.yml
.github/workflows/release-acceptance.yml
data/README.md data/catalog.md data/credit-policy.md data/houston-stock.md
docs/ci.md docs/coding-standards.md docs/foundry-agents.md docs/roadmap.md docs/publishing.md docs/publication.md
docs/adr/0001-one-integration-path-per-back-end.md
docs/adr/0002-entra-id-for-every-call.md
docs/adr/0003-public-demo-identity.md
docs/adr/0004-foundry-tools-fallback.md
docs/adr/0005-foundry-agent-service-connector.md
docs/adr/0006-mask-runtime-settings-before-runner-logs.md
docs/adr/0007-front-door-from-source.md
docs/diagrams/architecture.drawio docs/diagrams/architecture.png
infra/main.bicep infra/main.parameters.json infra/resources.bicep
infra/monitoring.bicep infra/monitoring-connection.json
scripts/ci-artifacts.py scripts/ci-capacity.py scripts/ci-cleanup.py
scripts/ci-diagnostic-read.py scripts/ci-diagnostic-schema.py
scripts/ci-diagnostics.py scripts/ci-front-door-snapshot.py
scripts/ci-private-command.py scripts/ci-redact.py scripts/ci-release-evidence.py
scripts/ci-snapshot-status.py scripts/constraints.txt scripts/deploy-failures.py
scripts/ci-deployment-status.py scripts/front-door-deploy.py scripts/m365-package.py
scripts/ci-front-door-release.py
scripts/front-door-snapshot.py scripts/postdeploy.py scripts/postdeploy.sh
scripts/requirements.txt
solutions/front-door/connector-icon.png solutions/front-door/manifest.json
solutions/front-door/source/Assets/botcomponent_connectionreferenceset.xml
solutions/front-door/source/Connectors/connector-logistics.xml
solutions/front-door/source/Connectors/connector-logistics_iconblob.Png
solutions/front-door/source/Connectors/connector-logistics_openapidefinition.json
solutions/front-door/source/Connectors/connector-logistics_policytemplateinstances.json
solutions/front-door/source/Connectors/connector-order-tools.xml
solutions/front-door/source/Connectors/connector-order-tools_iconblob.Png
solutions/front-door/source/Connectors/connector-order-tools_openapidefinition.json
solutions/front-door/source/Connectors/connector-order-tools_policytemplateinstances.json
solutions/front-door/source/Other/Customizations.xml
solutions/front-door/source/Other/Solution.xml
solutions/front-door/source/botcomponents/component-customer-care/botcomponent.xml
solutions/front-door/source/botcomponents/component-customer-care/data
solutions/front-door/source/botcomponents/component-logistics/botcomponent.xml
solutions/front-door/source/botcomponents/component-logistics/data
solutions/front-door/source/botcomponents/component-order-tools/botcomponent.xml
solutions/front-door/source/botcomponents/component-order-tools/data
solutions/front-door/source/botcomponents/component-supply-chain/botcomponent.xml
solutions/front-door/source/botcomponents/component-supply-chain/data
solutions/front-door/source/bots/bot/bot.xml
solutions/front-door/source/bots/bot/configuration.json
solutions/front-door/source/environmentvariabledefinitions/fd_FoundryProjectEndpoint/environmentvariabledefinition.xml
solutions/front-door/source/environmentvariabledefinitions/fd_LogisticsAgentCardUrl/environmentvariabledefinition.xml
solutions/front-door/source/environmentvariabledefinitions/fd_OrderToolsMcpUrl/environmentvariabledefinition.xml
src/a2a-agent/.dockerignore src/a2a-agent/Dockerfile src/a2a-agent/app.py
src/a2a-agent/constraints.txt src/a2a-agent/deliveries.json src/a2a-agent/requirements.txt
src/mcp-server/.dockerignore src/mcp-server/Dockerfile src/mcp-server/app.py
src/mcp-server/constraints.txt src/mcp-server/orders.json src/mcp-server/requirements.txt
""".split())
CATEGORIES = frozenset({
    "private GUID", "undashed private GUID", "account address",
    "tenant account domain", "Dataverse organization",
    "Power Platform environment identifier", "Azure subscription resource ID",
    "tenant or subscription label", "deployment hostname",
    "locally forbidden name", "digest-like material is forbidden", "possible credential or token",
    "private-source reference is forbidden", "private or generated artifact",
    "unreviewed repository reference",
    "text is not valid UTF-8", "text decoding did not converge",
    "internal operator material", "symlink requires review", "missing local link",
    "configuration", "repository", "unresolved merge conflict", "staged blob unavailable",
    "suite inventory", "unregistered suite", "missing registered suite", "invalid suite",
    "dependency pin", "dependency lock", "dependency install", "package index",
    "key-based authentication", "[dockerignore]", "[internal]",
    "[workflow-action]", "[workflow-cleanup]", "[workflow-output]",
    "[workflow-permissions]", "[workflow-secret]", "[workflow-shell]",
    "[workflow-structure]", "[workflow-deployment]",
})
CHECK_ENVIRONMENT = frozenset({
    "PATH", "HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME",
    "LANG", "LC_ALL", "SYSTEMROOT", "SSL_CERT_FILE", "SSL_CERT_DIR",
    "PIP_INDEX_URL", "PIP_EXTRA_INDEX_URL", "UV_DEFAULT_INDEX", "UV_INDEX_URL",
    "NPM_CONFIG_REGISTRY", "npm_config_registry", "NUGET_PACKAGES",
    "DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_CONFIG", "DOCKER_TLS_VERIFY", "DOCKER_CERT_PATH",
})


def check_environment():
    return {key: value for key, value in os.environ.items() if key in CHECK_ENVIRONMENT}


def safe_path(relative):
    return relative if type(relative) is str and relative in PUBLIC_PATHS else "<redacted path>"


def valid_category(category):
    return type(category) is str and (
        category in CATEGORIES or re.fullmatch(
            r"disallowed text character U\+(?:[0-9A-F]{4,5}|10[0-9A-F]{4}) \((?:raw|decoded)\)",
            category,
        ) is not None
    )


def finding(category, relative, line=1, source=""):
    category = category if valid_category(category) else "[internal]"
    line = line if type(line) is int and 0 < line <= 10_000_000 else 1
    prefix = "[index] " if source == "[index] " else ""
    print(f"{prefix}{category} at {safe_path(relative)}:{line}")


def guarded(main):
    try:
        return main()
    except SystemExit as error:
        return 0 if type(error.code) is int and error.code == 0 else 1
    except BaseException:
        finding("[internal]", "<check>")
        return 1


def suite(*, receipt=False):
    private = io.StringIO()
    failure_kind = "test-error"
    with contextlib.redirect_stdout(private), contextlib.redirect_stderr(private):
        try:
            result = unittest.TextTestRunner(stream=private).run(
                unittest.defaultTestLoader.loadTestsFromModule(sys.modules["__main__"]),
            )
            success = result.wasSuccessful()
            if result.failures:
                failure_kind = "assertion-failure"
        except BaseException:
            success = False
    print("checker suite: " + ("success" if success else "failure"))
    if receipt and not success:
        print("checker suite: " + failure_kind)
    sys.exit(0 if success else 1)


def quiet_check(main):
    private = io.StringIO()
    with contextlib.redirect_stdout(private), contextlib.redirect_stderr(private):
        try:
            main()
            success = True
        except BaseException:
            success = False
    print("checker suite: " + ("success" if success else "failure"))
    sys.exit(0 if success else 1)
