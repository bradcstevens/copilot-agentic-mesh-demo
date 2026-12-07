"""Deterministic workflow checks without executing YAML, expressions or shell."""

import ast
import json
import posixpath
import re
import shlex

from workflow_yaml import scalar_value, workflow_fields


EXPRESSION_TOKEN = re.compile(
    r"'(?:[^']|'')*'|[A-Za-z_][A-Za-z0-9_-]*|&&|\|\||==|!=|[^\s]",
)
SHELL_TOKEN = re.compile(
    '(?P<space>[ \x5ct\x5cr]+)|(?P<comment>\\#[^\\n]*)'
    r"""|(?P<operator>&&|\|\||[<>]&|<>|&>|>\||<<-?|>>|[;\n&|()<>])""",
    re.S,
)
MASKED_RUNTIME_SETTINGS = frozenset({
    "POWER_PLATFORM_APP_ID",
    "POWER_PLATFORM_TENANT_ID",
    "POWER_PLATFORM_ENVIRONMENT_URL",
    "AZURE_CLIENT_ID", "AZURE_TENANT_ID", "AZURE_SUBSCRIPTION_ID",
    "POWER_PLATFORM_CONNECTION_BINDINGS",
    "POWER_PLATFORM_COMPONENT_IDENTITIES",
    "ORDER_TOOLS_MCP_URL",
    "LOGISTICS_AGENT_CARD_URL",
    "FOUNDRY_PROJECT_ENDPOINT",
})
QUIET_JOB_KEYS = frozenset({
    "name", "runs-on", "environment", "permissions", "timeout-minutes",
    "if", "needs", "concurrency", "steps", "env",
})
QUIET_STEP_KEYS = frozenset({
    "name", "id", "if", "timeout-minutes", "run", "uses", "with", "env",
})
QUIET_RUNNERS = frozenset({"ubuntu-latest"})
QUIET_ACTION_INPUTS = {}
QUIET_BOOTSTRAP = """python3 -I - 2>/dev/null <<'PY'
import base64, os, re, subprocess, sys
success = False
try:
    repository, sha = os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_SHA"]
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository) or not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ValueError()
    token = os.environ["GITHUB_TOKEN"]
    if not token:
        raise ValueError()
    header = "AUTHORIZATION: basic " + base64.b64encode(("x-access-token:" + token).encode()).decode()
    env = {key: value for key, value in os.environ.items() if key in {"PATH", "HOME", "XDG_CONFIG_HOME", "SSL_CERT_FILE", "SSL_CERT_DIR", "RUNNER_TOOL_CACHE"}}
    env.update({"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_TERMINAL_PROMPT": "0"})
    for args in (["init", "--quiet"], ["remote", "add", "origin", "https://github.com/" + repository], ["fetch", "--no-tags", "--depth=1", "origin", sha], ["checkout", "--detach", "--force", "FETCH_HEAD"]):
        result = subprocess.run(["git", "-c", "init.templateDir=", "-c", "core.hooksPath=" + os.devnull, "-c", "http.extraheader=" + header, *args], env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120)
        if result.returncode:
            raise ValueError()
    if subprocess.run([sys.executable, "-I", ".github/scripts/prepare-python.py"], env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60).returncode:
        print("bootstrap toolchain: failure")
        raise ValueError()
    success = True
except BaseException:
    pass
print("bootstrap: success" if success else "bootstrap: failure")
sys.exit(0 if success else 1)
PY"""
PRIVATE_COMMAND = re.compile(
    r"(?:python3(?:\.12 -E -s)?|\.ci-python/python -E -s) scripts/ci-private-command\.py "
    r"(?:check|install|authenticate|whoami|solutions|snapshot|deployment-check|deployment-pack|"
    r"deployment-deploy|deployment-publish|deployment-recover|clear)(?: 2>/dev/null)?",
)
PUBLIC_COMMAND = re.compile(
    r"(?:python3\.12|\.ci-python/python) -E -s \.github/scripts/check-public-command\.py "
    r"(?:repository|export|selftests|compile|docker-mcp|docker-a2a)(?: 2>/dev/null)?",
)
LIVE_DEPLOYMENT_COMMANDS = frozenset(
    interpreter + " scripts/ci-private-command.py deployment-" + operation + redirect
    for interpreter in ("python3", "python3.12 -E -s", ".ci-python/python -E -s")
    for operation in ("deploy", "publish", "recover")
    for redirect in ("", " 2>/dev/null")
)
AZURE_OPERATIONS = frozenset({
    "prepare", "install", "authenticate", "verify", "initialize", "context",
    "deploy", "fail", "provisioning", "diagnostics", "publish-smoke",
    "publish-cleanup", "destroy", "report", "clear",
})
AZURE_COMMAND = re.compile(
    r"python3 scripts/ci-azure-command\.py (?:" + "|".join(sorted(AZURE_OPERATIONS)) + r")",
)
AZURE_UPLOAD = "./.github/actions/quiet-azure-upload"
AZURE_ACTION_INPUTS = {
    "actions/checkout": {"persist-credentials": frozenset({"false"})},
    AZURE_UPLOAD: {"operation": frozenset({"upload-smoke", "upload-pre", "upload-failure"})},
}
AZURE_RESULT_ENV = {
    "CLEANUP_RESULT": "destroy", "PROVISIONING_RESULT": "provisioning_capture",
    "CAPTURE_RESULT": "pre_destroy", "CAPTURE_UPLOAD_RESULT": "pre_destroy_upload",
    "REDACTION_RESULT": "redact_cleanup",
}
NON_AZURE_ENVIRONMENTS = frozenset({"copilot-studio", "copilot-studio-test", "acceptance"})


def azure_path(key, value, scopes):
    if key == "environment" and execution_scope(scopes)[1] and value not in NON_AZURE_ENVIRONMENTS:
        return True
    if key == "uses":
        return value.split("@", 1)[0].lower() in {"azure/login", "azure/setup-azd", AZURE_UPLOAD}
    if key == "run":
        return bool(re.search(
            '\x5cbazd?\x5cb|scripts/(?:ci-(?:azure-command|cleanup|diagnostics|artifacts|capacity)|deploy-failures)\\.py',
            value,
        ))
    return key in {"AZURE_CLIENT_ID", "AZURE_TENANT_ID", "AZURE_SUBSCRIPTION_ID"}


WORKFLOW_REGISTRY = ".github/workflow-registry.json"
WORKFLOW_KINDS = frozenset({"quiet-check", "quiet-wrapper", "azure-exempt", "inert"})


def workflow_registry(texts):
    workflows = {
        path for path in texts
        if posixpath.dirname(path) == ".github/workflows"
        and posixpath.splitext(path)[1] in {".yml", ".yaml"}
    }

    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError()
            result[key] = value
        return result

    try:
        registry = json.loads(texts.get(WORKFLOW_REGISTRY, "{}"), object_pairs_hook=unique)
        if not isinstance(registry, dict) or any(
            not isinstance(jobs, dict)
            or any(not isinstance(kind, str) or kind not in WORKFLOW_KINDS
                   for kind in jobs.values())
            for jobs in registry.values()
        ):
            raise ValueError()
    except (TypeError, ValueError):
        return {}, [(WORKFLOW_REGISTRY, "[workflow-output] invalid workflow registry")]
    findings = [
        (path, "[workflow-output] workflow registry and discovered workflows must agree")
        for path in sorted(workflows ^ registry.keys())
    ]
    return registry, findings


def expressions(value: str):
    offset = 0
    while (start := value.find("${{", offset)) != -1:
        index, quoted = start + 3, False
        while index < len(value):
            if value[index] == "'":
                if quoted and value[index:index + 2] == "''":
                    index += 2
                    continue
                quoted = not quoted
            elif not quoted and value[index:index + 2] == "}}":
                yield value[start + 3:index]
                offset = index + 2
                break
            index += 1
        else:
            raise ValueError("unterminated GitHub expression")


def secret_references(value: str):
    for expression in expressions(value):
        tokens = EXPRESSION_TOKEN.findall(expression)
        for index, token in enumerate(tokens):
            if token.lower() != "secrets" or (index and tokens[index - 1] == "."):
                continue
            access = tokens[index + 1:]
            if (
                len(access) >= 2 and access[0] == "."
                and (len(access) == 2 or access[2] not in {".", "["})
            ):
                yield access[1].upper()
            else:
                yield None


def reads_secret(value: str) -> bool:
    return any(name not in MASKED_RUNTIME_SETTINGS | {"GITHUB_TOKEN"} for name in secret_references(value))


def execution_scope(scopes):
    root = len(scopes) == 1
    job = len(scopes) == 3 and scopes[1][1] == "jobs"
    step = (
        len(scopes) == 5 and scopes[1][1] == "jobs"
        and scopes[3][1] == "steps" and scopes[4][1] == "-"
    )
    return root, job, step


def quiet_execution_findings(key, value, scopes, azure=False):
    root, job, step = execution_scope(scopes)
    action_inputs = AZURE_ACTION_INPUTS if azure else QUIET_ACTION_INPUTS
    if job and key not in QUIET_JOB_KEYS:
        yield "quiet jobs permit only explicitly allowlisted job keys"
    if step and key not in QUIET_STEP_KEYS | ({"continue-on-error"} if azure else set()):
        yield "quiet steps permit only explicitly allowlisted step keys"
    if azure and step and key == "continue-on-error":
        operation = scopes[-1][2].get("run", "")
        upload = scopes[-1][2].get("uses") == AZURE_UPLOAD
        if value != "true" or (operation not in {
                "python3 scripts/ci-azure-command.py diagnostics",
                "python3 scripts/ci-azure-command.py publish-smoke",
                "python3 scripts/ci-azure-command.py publish-cleanup",
        } and not upload):
            yield "only diagnostic stages may defer failure to the final result"
    if azure and job and key == "environment" and value != "ci":
        yield "Azure quiet jobs require the ci environment"
    if azure and job and key == "steps" and scopes[-1][2].get("environment") != "ci":
        yield "Azure quiet jobs require the ci environment"
    if azure and (job or step) and key == "name" \
            and not re.fullmatch(r"[A-Za-z][A-Za-z ,'-]{0,100}", value):
        yield "Azure job and step labels must be bounded literal text"
    if job and key == "runs-on" and value not in QUIET_RUNNERS:
        yield "quiet jobs require an explicitly allowlisted literal runner"
    if key == "env" and (root or job or step) and value not in {"", "{}"}:
        yield "environment overrides must use explicit block mappings"
    if scopes[-1][1] == "env" and any(execution_scope(scopes[:-1])):
        snapshot_token = (
            key == "GITHUB_TOKEN" and execution_scope(scopes[:-1])[2]
            and scopes[-2][2].get("run", "").strip() in {
                "python3 scripts/ci-private-command.py snapshot",
                "python3.12 -E -s scripts/ci-private-command.py snapshot", QUIET_BOOTSTRAP,
                "python3.12 -E -s scripts/ci-private-command.py snapshot 2>/dev/null",
                ".ci-python/python -E -s scripts/ci-private-command.py snapshot 2>/dev/null",
            } | LIVE_DEPLOYMENT_COMMANDS
            and re.fullmatch(r"\$\{\{\s*secrets\.GITHUB_TOKEN\s*\}\}", value)
        )
        if snapshot_token:
            pass
        elif azure and key == "AZURE_LOCATION" and value == "${{ vars.AZURE_LOCATION }}":
            pass
        elif azure and execution_scope(scopes[:-1])[2] and key == "GH_TOKEN" and value == "${{ github.token }}" \
                and scopes[-2][2].get("run") == "python3 scripts/ci-azure-command.py diagnostics":
            pass
        elif azure and execution_scope(scopes[:-1])[2] and key in AZURE_RESULT_ENV \
                and value == "${{ steps." + AZURE_RESULT_ENV[key] + ".outcome }}" \
                and scopes[-2][2].get("run") == "python3 scripts/ci-azure-command.py report":
            pass
        elif key not in MASKED_RUNTIME_SETTINGS:
            yield "environment keys must be explicitly allowlisted runtime settings"
        elif not re.fullmatch(r"\$\{\{\s*secrets\." + re.escape(key) + r"\s*\}\}", value, re.I):
            yield "each runtime environment key must read its same-named environment secret"
    if key == "defaults" and root and value not in {"", "{}"}:
        yield "defaults must use explicit block mappings"
    defaults = (
        scopes[-1][1] == "defaults"
        and execution_scope(scopes[:-1])[0]
    )
    default_run = (
        scopes[-1][1] == "run" and len(scopes) >= 3
        and scopes[-2][1] == "defaults"
        and execution_scope(scopes[:-2])[0]
    )
    if defaults and (key != "run" or value not in {"", "{}"}):
        yield "defaults permits only an explicit run mapping"
    allowed_defaults = {"shell": {"bash"}, "working-directory": {".", "${{ github.workspace }}"}}
    if default_run and key not in allowed_defaults:
        yield "defaults.run permits only approved shell and working-directory fields"
    if default_run and key in allowed_defaults and value not in allowed_defaults[key]:
        yield "shell and working-directory must use explicitly approved literal values"
    if step and key == "with":
        action = scopes[-1][2].get("uses", "").split("@", 1)[0].lower()
        if action not in action_inputs:
            yield "action inputs require an explicitly approved step action"
        if value not in {"", "{}"}:
            yield "approved action inputs must use explicit block mappings"
    if scopes[-1][1] == "with" and execution_scope(scopes[:-1])[2]:
        action = scopes[-2][2].get("uses", "").split("@", 1)[0].lower()
        if value not in action_inputs.get(action, {}).get(key, frozenset()):
            yield "action inputs must match the explicit per-action allowlist"
        if azure and action == AZURE_UPLOAD and key == "operation" and value != "upload-pre" \
                and "continue-on-error" in scopes[-2][2]:
            yield "only the pre-destroy upload may defer failure to the final result"


def verified_azure_wrapper(texts):
    source = texts.get("scripts/ci-azure-command.py", "")
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return False
    expected = ast.dump(ast.parse(
        'run([python, script("ci-cleanup.py")], timeout=3605)',
    ).body[0].value)
    for node in ast.walk(tree):
        if not isinstance(node, ast.If):
            continue
        if ast.dump(node.test) != ast.dump(ast.parse('operation == "destroy"', mode="eval").body):
            continue
        if len(node.body) == 1 and isinstance(node.body[0], ast.Expr) \
                and ast.dump(node.body[0].value) == expected:
            return True
    return False


def always_guard(value: str) -> bool:
    return bool(re.fullmatch(r"always\(\)|\$\{\{\s*always\(\)\s*\}\}", value.strip()))


def verified_cleanup_script(texts: dict[str, str]) -> bool:
    try:
        tree = ast.parse(texts.get("scripts/ci-cleanup.py", ""))
    except (SyntaxError, ValueError):
        return False
    functions = {"run", "call", "check_call", "check_output", "Popen"}
    modules, direct = set(), set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.asname or alias.name for alias in node.names if alias.name == "subprocess")
        elif isinstance(node, ast.ImportFrom) and node.module == "subprocess":
            direct.update(alias.asname or alias.name for alias in node.names if alias.name in functions)
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        callee = node.func
        command = (
            isinstance(callee, ast.Attribute) and isinstance(callee.value, ast.Name)
            and callee.value.id in modules and callee.attr in functions
        ) or (isinstance(callee, ast.Name) and callee.id in direct)
        if not (
            command and node.args and isinstance(node.args[0], (ast.List, ast.Tuple))
        ):
            continue
        values = [item.value if isinstance(item, ast.Constant) else None for item in node.args[0].elts]
        if (
            values[:2] == ["azd", "down"] and "--force" in values and "--purge" in values
            and not any(
                isinstance(value, str) and value.startswith(("--force=", "--purge="))
                for value in values
            )
        ):
            return True
    return False


def command_index(words) -> int:
    index = 0
    while index < len(words):
        word, quoted = words[index]
        if quoted is None:
            index += 2
        elif re.match(r"[A-Za-z_][A-Za-z0-9_]*=", word):
            index += 1
        elif not quoted and word in {"if", "elif", "then", "else", "while", "until", "do", "!", "time", "{"}:
            index += 1
        elif word in {"command", "exec", "env", "sudo"}:
            index += 1
            while index < len(words) and words[index][0].startswith("-"):
                option = words[index][0]
                index += 1
                if word == "env" and option in {"-S", "--split-string"}:
                    if index >= len(words):
                        raise ValueError("missing env split string")
                    words[index:index + 1] = [
                        (value, False) for value in shlex.split(words[index][0])
                    ]
                    break
                if word == "env" and option.startswith("--split-string="):
                    words[index:index] = [
                        (value, False) for value in shlex.split(option.split("=", 1)[1])
                    ]
                    break
                if option in {"-u", "-g", "-C", "--chdir", "--unset", "-a"}:
                    index += 1
        else:
            break
    return index


def stdin_shell(words) -> bool:
    words = words.copy()
    index = command_index(words)
    if index >= len(words) or posixpath.basename(words[index][0]) not in {"sh", "bash", "dash", "zsh", "ksh"}:
        return False
    arguments = []
    index += 1
    while index < len(words):
        word, quoted = words[index]
        if quoted is None:
            index += 2
        else:
            arguments.append(word)
            index += 1
    if any(re.fullmatch(r"-[a-z]*c[a-z]*", argument) for argument in arguments):
        return False
    index = 0
    while index < len(arguments):
        argument = arguments[index]
        if not argument.startswith("-"):
            return False
        if re.fullmatch(r"-[a-z]*s[a-z]*", argument):
            return True
        index += 1
        if argument in {"-o", "-O", "--rcfile", "--init-file"}:
            index += 1
    return True


def substitution_end(text: str, start: int, depth=0) -> int:
    if depth > 32:
        raise ValueError("command substitution nesting is unsupported")
    backtick = text[start] == "`"
    index, nesting, quote = start + (1 if backtick else 2), 1, ""
    while index < len(text):
        character = text[index]
        if character == "\\":
            index += 2
            continue
        if backtick and character == "`":
            return index
        if quote != "'" and (text[index:index + 2] == "$(" or character == "`"):
            index = substitution_end(text, index, depth + 1) + 1
            continue
        if character in "'\"":
            if not quote:
                quote = character
            elif quote == character:
                quote = ""
        elif not quote and not backtick:
            if character == "(":
                nesting += 1
            elif character == ")":
                nesting -= 1
                if not nesting:
                    return index
        index += 1
    raise ValueError("unterminated command substitution")


def shell_word_end(text: str, start: int) -> int:
    index, quote = start, ""
    while index < len(text):
        character = text[index]
        if character == "\\":
            index += 2
            continue
        if quote != "'" and (text[index:index + 2] == "$(" or character == "`"):
            index = substitution_end(text, index) + 1
            continue
        if character in "'\"":
            if not quote:
                quote = character
            elif quote == character:
                quote = ""
        elif not quote and (character.isspace() or character in ";&|()<>"):
            break
        index += 1
    if quote:
        raise ValueError("unterminated shell quote")
    return index


def shell_substitutions(text: str, respect_quotes=True):
    result, commands = "", []
    index, quote = 0, ""
    while index < len(text):
        character = text[index]
        if character == "\\":
            result += text[index:index + 2]
            index += 2
            continue
        if respect_quotes and character == "'" and quote != '"':
            quote = "" if quote else "'"
        elif respect_quotes and character == '"' and quote != "'":
            quote = "" if quote else '"'
        if quote != "'" and (text[index:index + 2] == "$(" or character == "`"):
            backtick = character == "`"
            start = index + (1 if backtick else 2)
            end = substitution_end(text, index)
            commands.append(text[start:end])
            result += "substitution"
            index = end + 1
            continue
        result += character
        index += 1
    return result, commands


def azd_commands(script: str, depth=0) -> set[str]:
    if depth > 8:
        raise ValueError("shell wrapper nesting is unsupported")
    script = re.sub(r"\\\n", "", script)
    segments, segment = [], []
    offset = 0
    nested, heredocs = [], []
    delimiter_mode = None
    while offset < len(script):
        token = SHELL_TOKEN.match(script, offset)
        if token:
            kind, raw = token.lastgroup, token[0]
            offset = token.end()
        else:
            end = shell_word_end(script, offset)
            kind, raw = "word", script[offset:end]
            offset = end
        if kind == "operator":
            if (
                raw[0] in "<>" and segment and segment[-1][0].isdigit()
                and segment[-1][1] is False and token.start() > 0
                and script[token.start() - 1].isdigit()
            ):
                segment.pop()
            if raw in {"<<", "<<-"}:
                delimiter_mode = raw
            if raw == "\n" and heredocs:
                for delimiter, strip_tabs, expand, owner in heredocs:
                    body = []
                    while offset < len(script):
                        end = script.find("\n", offset)
                        end = len(script) if end == -1 else end + 1
                        line = script[offset:end]
                        offset = end
                        if (line.lstrip('\x09') if strip_tabs else line).rstrip("\n") == delimiter:
                            break
                        body.append(line)
                    else:
                        raise ValueError("unterminated shell here-document")
                    if stdin_shell(owner):
                        nested.append("".join(body))
                    elif expand:
                        _, substitutions = shell_substitutions("".join(body), respect_quotes=False)
                        nested.extend(substitutions)
                heredocs = []
            if raw in {";", "&&", "||", "&", "|", "(", ")", "\n"}:
                segments.append(segment)
                segment = []
            else:
                segment.append((raw, None))
        elif kind == "word":
            masked, substitutions = shell_substitutions(raw)
            word = shlex.split(masked)
            if len(word) != 1:
                raise ValueError("unsupported shell word")
            if delimiter_mode:
                heredocs.append((word[0], delimiter_mode == "<<-", raw == word[0], segment))
                delimiter_mode = None
            else:
                nested.extend(substitutions)
            segment.append((word[0], raw != word[0]))
    segments.append(segment)
    commands = set()
    for substitution in nested:
        commands |= azd_commands(substitution, depth + 1)
    for words in segments:
        index = command_index(words)
        if index >= len(words):
            continue
        executable = posixpath.basename(words[index][0])
        arguments = [word for word, _ in words[index + 1:]]
        if "$" in executable or executable == "substitution":
            commands.add("deploy")
        elif executable in {"sh", "bash", "dash", "zsh", "ksh"}:
            for position, argument in enumerate(arguments[:-1]):
                if re.fullmatch(r"-[a-z]*c[a-z]*", argument):
                    commands |= azd_commands(arguments[position + 1], depth + 1)
                    break
        elif executable == "eval":
            commands |= azd_commands(" ".join(arguments), depth + 1)
        elif posixpath.normpath(words[index][0]) == "scripts/ci-cleanup.py":
            commands.add("cleanup-script")
        elif re.fullmatch(r"python(?:[0-9]+(?:\.[0-9]+)*)?", executable):
            while arguments and arguments[0].startswith("-"):
                option = arguments.pop(0)
                if option in {"-c", "-m"}:
                    arguments = []
                    break
                if option in {"-X", "-W"} and arguments:
                    arguments.pop(0)
            if arguments and posixpath.normpath(arguments[0]) == "scripts/ci-cleanup.py":
                commands.add("cleanup-script")
        elif executable == "azd":
            while arguments and arguments[0].startswith("-"):
                option = arguments.pop(0)
                if option in {"-e", "--environment", "-C", "--cwd"} and arguments:
                    arguments.pop(0)
            if arguments and "$" in arguments[0]:
                commands.add("deploy")
            elif arguments and arguments[0] == "down":
                if "--force" in arguments and "--purge" in arguments and not any(
                    argument.startswith(("--force=", "--purge=")) for argument in arguments
                ):
                    commands.add("down")
            elif arguments and arguments[0] in {"up", "provision", "deploy"}:
                commands.add(arguments[0])
    return commands


def job_ancestors(fields) -> dict[str, set[str]]:
    dependencies = {
        key: set() for _, key, _, scopes in fields
        if len(scopes) == 2 and scopes[1][1] == "jobs"
    }
    for _, key, value, scopes in fields:
        job = len(scopes) == 3 and scopes[1][1] == "jobs"
        item = (
            len(scopes) == 4 and scopes[1][1] == "jobs"
            and scopes[3][1] == "needs" and key == "-"
        )
        if not ((job and key == "needs" and value) or item):
            continue
        if not item and value.startswith("[") and value.endswith("]"):
            contents = value[1:-1].strip()
            values = contents.split(",") if contents else []
            if values and not values[-1].strip():
                values.pop()
        else:
            values = [value]
        for entry in values:
            dependency = scalar_value(entry)
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]*", dependency):
                raise ValueError("needs must contain literal job identifiers")
            dependencies[scopes[2][1]].add(dependency)
    if any(dependency not in dependencies for needs in dependencies.values() for dependency in needs):
        raise ValueError("needs must reference declared jobs")
    ancestors = {}
    pending = set(dependencies)
    while pending:
        ready = sorted(name for name in pending if dependencies[name] <= ancestors.keys())
        if not ready:
            raise ValueError("cyclic job dependencies are unsupported")
        for name in ready:
            ancestors[name] = set(dependencies[name])
            for dependency in dependencies[name]:
                ancestors[name].update(ancestors[dependency])
            pending.remove(name)
    return ancestors


def workflow_findings(text: str, texts=None, *, job_kinds=None):
    try:
        fields = workflow_fields(text)
        ancestors = job_ancestors(fields)
    except ValueError as error:
        yield 1, f"[workflow-structure] {error}"
        return
    yield from deployment_workflow_findings(fields)
    job_kinds = {} if job_kinds is None else job_kinds
    if ancestors.keys() != job_kinds.keys() or any(
        kind not in WORKFLOW_KINDS for kind in job_kinds.values()
    ):
        yield 1, "[workflow-output] workflow registry and discovered jobs must agree"
    jobs = {
        scopes[2][1]: scopes[2][2] for _, _, _, scopes in fields
        if len(scopes) >= 3 and scopes[1][1] == "jobs"
    }
    calls = {
        name for name, kind in job_kinds.items()
        if kind == "quiet-check" and "uses" in jobs.get(name, {})
    }
    for name in calls:
        job = jobs[name]
        if job.get("uses") != "./.github/workflows/checks.yml" or (
            job.keys() - {"name", "uses", "needs", "if", "permissions"}
        ):
            yield 1, "[workflow-output] check calls require the reviewed local reusable workflow"
    for name, kind in job_kinds.items():
        if kind == "inert" and jobs.get(name, {}).get("if") not in {"false", "${{ false }}"}:
            yield 1, "[workflow-output] inert jobs must retain their literal false condition"
    permissions = False
    deployment_lines, deployment_jobs, cleanup_jobs = {}, {}, []
    job_steps = {}
    azure_jobs = set()
    quiet_jobs = {
        name for name in ancestors
        if job_kinds.get(name) != "azure-exempt" and name not in calls
    }
    check_jobs = {
        name for name in ancestors if job_kinds.get(name) in {"quiet-check", "inert"}
    }
    for _, key, value, scopes in fields:
        if azure_path(key, value, scopes):
            if len(scopes) >= 3 and scopes[1][1] == "jobs":
                azure_jobs.add(scopes[2][1])
            else:
                azure_jobs.update(ancestors)
        if key == "run" and value.strip() in LIVE_DEPLOYMENT_COMMANDS and len(scopes) == 5:
            quiet_jobs.add(scopes[2][1])
        try:
            if (
                any(name in MASKED_RUNTIME_SETTINGS for name in secret_references(key + " " + value))
                or (key == "run" and (PRIVATE_COMMAND.fullmatch(value) or PUBLIC_COMMAND.fullmatch(value)))
            ):
                if len(scopes) >= 3 and scopes[1][1] == "jobs":
                    quiet_jobs.add(scopes[2][1])
                else:
                    quiet_jobs.update(ancestors)
        except ValueError:
            pass
    quiet_jobs.update(azure_jobs)
    for number, key, value, scopes in fields:
        try:
            if reads_secret(key) or reads_secret(value):
                yield number, "[workflow-secret] only GITHUB_TOKEN and allowlisted non-credential runtime settings permit dot access; use OpenID Connect"
        except ValueError:
            yield number, "[workflow-structure] unterminated GitHub expression"
        job = len(scopes) == 3 and scopes[1][1] == "jobs"
        step = (
            len(scopes) == 5 and scopes[1][1] == "jobs"
            and scopes[3][1] == "steps" and scopes[4][1] == "-"
        )
        scoped_job = scopes[2][1] if len(scopes) >= 3 and scopes[1][1] == "jobs" else None
        public_checks = (
            scoped_job in check_jobs if scoped_job is not None
            else bool(check_jobs - calls)
        )
        protected = (
            scopes[2][1] in quiet_jobs
            if len(scopes) >= 3 and scopes[1][1] == "jobs"
            else bool(quiet_jobs)
        )
        if protected:
            azure = scopes[2][1] in azure_jobs if len(scopes) >= 3 and scopes[1][1] == "jobs" else bool(azure_jobs)
            for message in quiet_execution_findings(key, value, scopes, azure):
                yield number, f"[workflow-output] {message}"
            actions = AZURE_ACTION_INPUTS if azure else QUIET_ACTION_INPUTS
            if key == "uses" and step and value.split("@", 1)[0].lower() not in actions:
                yield number, "[workflow-output] runtime-setting jobs permit only explicitly approved actions"
            if key == "run" and step and not (
                AZURE_COMMAND.fullmatch(value.strip()) if azure else (
                    PRIVATE_COMMAND.fullmatch(value.strip()) or PUBLIC_COMMAND.fullmatch(value.strip())
                    or value.strip() == QUIET_BOOTSTRAP
                    or (job_kinds.get(scoped_job) == "inert" and value.strip() == "exit 1")
                )
            ):
                yield number, "[workflow-output] run steps must be one literal private-command wrapper invocation"
        if public_checks and key == "environment" and job:
            yield number, "[workflow-output] repository checks permit no Microsoft environment"
        if public_checks and key == "permissions" and value not in {"", "{}"}:
            yield number, "[workflow-output] repository permissions require explicit block mappings"
        if public_checks and scopes[-1][1] == "permissions" and (
            key != "contents" or value not in {"read", "none"}
        ):
            yield number, "[workflow-output] repository permissions permit only read-only contents"
        if public_checks:
            try:
                if key == "secrets" or (
                    key != "GITHUB_TOKEN" and any(secret_references(key + " " + value))
                ):
                    yield number, "[workflow-output] repository checks permit no runtime secrets"
            except ValueError:
                yield number, "[workflow-output] invalid repository secret expression"
        if public_checks and key == "id-token":
            yield number, "[workflow-output] repository checks permit no identity token"
        if public_checks and key in {"contents", "actions", "pull-requests"} and value not in {"read", "none"}:
            yield number, "[workflow-output] repository checks permit read-only access"
        if key == "pull_request_target":
            yield number, "[workflow-output] privileged pull request execution is forbidden"
        if key == "permissions" and (len(scopes) == 1 or job):
            permissions = True
        if key == "secrets" and job and value.lower() == "inherit":
            yield number, "[workflow-secret] secrets inheritance is forbidden; pass only explicitly allowed names"
        if key == "uses" and (job or step):
            reference = value.strip()
            if reference != AZURE_UPLOAD and not reference.startswith("./") and not re.fullmatch(
                r"[^@\s]+@[0-9a-fA-F]{40}", reference,
            ):
                yield number, "[workflow-action] remote actions must use a full 40-character commit SHA"
        if step:
            job_name = scopes[2][1]
            steps = job_steps.setdefault(job_name, [])
            if not any(scope is scopes[4][2] for scope in steps):
                steps.append(scopes[4][2])
        if key != "run" or not step:
            continue
        try:
            commands = azd_commands(value)
        except ValueError:
            yield number, "[workflow-shell] unsupported shell syntax; use explicit shell commands"
            continue
        if value.strip() == "python3 scripts/ci-azure-command.py deploy":
            commands.add("up")
        if value.strip() == "python3 scripts/ci-azure-command.py destroy" and verified_azure_wrapper(texts or {}):
            commands.add("cleanup-script")
        if commands & {"up", "provision", "deploy"}:
            deployment_lines.setdefault(job_name, number)
            deployment_jobs[job_name] = len(steps) - 1
        if "down" in commands or (
            "cleanup-script" in commands and verified_cleanup_script(texts or {})
        ):
            cleanup_jobs.append((job_name, scopes[2][2], scopes[4][2], len(steps) - 1))
    covered = set()
    for name, job_values, step_values, step_index in cleanup_jobs:
        if any(
            not re.fullmatch(
                r"false|\$\{\{\s*false\s*\}\}", scope.get("continue-on-error", "false").strip(),
                re.I,
            )
            for scope in (job_values, step_values)
        ):
            continue
        if any("if" in scope and not always_guard(scope["if"]) for scope in (job_values, step_values)):
            continue
        step_always = always_guard(step_values.get("if", ""))
        job_always = always_guard(job_values.get("if", ""))
        if name in deployment_jobs and step_always and step_index > deployment_jobs[name]:
            covered.add(name)
        if job_always and (step_always or step_index == 0):
            covered.update(deployment for deployment in deployment_jobs if deployment in ancestors[name])
    if not permissions:
        yield 1, "[workflow-permissions] workflow must declare permissions explicitly"
    for name in sorted(deployment_jobs.keys() - covered):
        yield deployment_lines[name], (
            "[workflow-cleanup] each deploying job requires exact always() cleanup after its last "
            "deploy step or in a job that needs it: azd down --force --purge or verified scripts/ci-cleanup.py"
        )


def deployment_workflow_findings(fields):
    mutations = [
        (number, scopes) for number, key, value, scopes in fields
        if key == "run" and value.strip() in LIVE_DEPLOYMENT_COMMANDS
    ]
    if not mutations:
        return
    root = fields[0][3][0][2]
    triggers = [(key, value) for _, key, value, scopes in fields
                if len(scopes) == 2 and scopes[-1][1] == "on"]
    if root.get("on") != "" or triggers != [("workflow_dispatch", "")]:
        yield 1, "[workflow-deployment] deployment permits only explicit workflow_dispatch"
    concurrency = {key: value for _, key, value, scopes in fields
                   if len(scopes) == 2 and scopes[-1][1] == "concurrency"}
    if root.get("concurrency") != "" or concurrency != {
            "group": "front-door-deploy-test", "cancel-in-progress": "false"}:
        yield 1, "[workflow-deployment] sandbox mutations require one non-cancelling target lock"
    for number, scopes in mutations:
        job = scopes[2][2]
        command = scopes[-1][2]["run"].strip().split(
            " scripts/ci-private-command.py deployment-", 1,
        )[1].removesuffix(" 2>/dev/null")
        if len(mutations) > 1 and scopes[-1][2].get("if") != "${{ inputs.operation == '" + command + "' }}":
            yield number, "[workflow-deployment] mutation choices must be mutually exclusive manual operations"
        if job.get("environment") != "copilot-studio-test" or "concurrency" in job:
            yield number, "[workflow-deployment] mutations permit only the literal sandbox environment"
        permissions = {key: value for _, key, value, scope in fields
                       if len(scope) == 4 and scope[2][2] is job
                       and scope[-1][1] == "permissions"}
        if permissions != {"contents": "read", "id-token": "write"}:
            yield number, "[workflow-deployment] mutations require only read contents and OIDC permissions"
        cleanup = any(
            offset > number and key == "run" and value in {
                interpreter + " scripts/ci-private-command.py clear" + redirect
                for interpreter in ("python3", "python3.12 -E -s", ".ci-python/python -E -s")
                for redirect in ("", " 2>/dev/null")
            }
            and len(scope) == 5 and scope[2][2] is job
            and always_guard(scope[-1][2].get("if", ""))
            for offset, key, value, scope in fields
        )
        if not cleanup:
            yield number, "[workflow-deployment] every mutation requires later unconditional private cleanup"
