"""Indentation and scalar boundaries for the supported workflow YAML subset."""

import json
import re
import textwrap


def continued_scalar(text: str, quote=None, flow_depth=0):
    index = 0
    while index < len(text):
        if quote == '"' and text[index] == "\\":
            index += 2
        elif quote and text[index] == quote:
            if quote == "'" and text[index:index + 2] == "''":
                index += 2
            else:
                quote = None
                index += 1
        elif quote:
            index += 1
        else:
            character = text[index]
            if character == "#" and (index == 0 or text[index - 1].isspace()):
                break
            if character in "'\"" and (
                index == 0 or text[index - 1].isspace() or text[index - 1] in "[{:,-"
            ):
                quote = character
            elif character in "[{":
                flow_depth += 1
            elif character in "]}":
                flow_depth = max(0, flow_depth - 1)
            index += 1
    return quote, flow_depth


def without_comment(text: str) -> str:
    for index, character in enumerate(text):
        if character == "#" and (index == 0 or text[index - 1].isspace()):
            quote, _ = continued_scalar(text[:index])
            if not quote:
                return text[:index].rstrip()
    return text.rstrip()


def scalar_value(value: str) -> str:
    value = without_comment(value).strip()
    if value.startswith("'"):
        if not re.fullmatch(r"'(?:[^']|'')*'", value, re.S):
            raise ValueError("unsupported single-quoted scalar")
        return value[1:-1].replace("''", "'")
    if value.startswith('"'):
        try:
            return json.loads(value)
        except ValueError:
            raise ValueError("unsupported double-quoted scalar") from None
    return value


def workflow_fields(text: str):
    """Read block mappings; fail closed on structural flows, aliases and tags."""
    lines = text.removeprefix('\U0000feff').splitlines()
    scopes = [(-1, "", {})]
    fields = []
    index = 0
    while index < len(lines):
        number = index + 1
        line = without_comment(lines[index])
        index += 1
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip(" "))
        content = line[indent:]
        if content == "---" and not fields:
            continue
        item = re.match(r"-(?: +|$)", content)
        while scopes[-1][0] > indent or (
            scopes[-1][0] == indent
            and not (item and scopes[-1][1] not in {"-", ""})
        ):
            scopes.pop()
        if (
            item and len(scopes) == 4 and scopes[1][1] == "jobs"
            and scopes[3][1] == "needs"
        ):
            value = scalar_value(content[item.end():])
            fields.append((number, "-", value, scopes.copy()))
            continue
        if item:
            scopes.append((indent, "-", {}))
            content = content[item.end():]
            indent += item.end()
            if not content:
                continue
            if content.startswith(("{", "[", "&", "*", "!")):
                raise ValueError(f"line {number}: use block-style steps without aliases or tags")
        mapping = re.fullmatch(
            r"""(?P<key>[\w.-]+|<<|'(?:[^']|'')*'|"(?:[^"\\]|\\.)*")"""
            ':(?:[ \x5ct]+(?P<value>.*))?', content,
        )
        if not mapping:
            raise ValueError(f"line {number}: unsupported workflow structure; use block mappings")
        key = scalar_value(mapping["key"])
        value = mapping["value"] or ""
        if key == "<<" or value.startswith(("&", "*", "!")):
            raise ValueError(f"line {number}: workflow aliases, anchors and tags are unsupported")
        root = len(scopes) == 1
        job = len(scopes) == 3 and scopes[1][1] == "jobs"
        structural = (
            (root and key == "jobs") or (job and key == "steps")
            or (len(scopes) == 2 and scopes[1][1] == "jobs")
        )
        if structural and value:
            raise ValueError(f"line {number}: jobs and steps must use block-style collections")
        if key in scopes[-1][2]:
            raise ValueError(f"line {number}: duplicate workflow mapping key")
        if not value:
            scopes[-1][2][key] = ""
            fields.append((number, key, "", scopes.copy()))
            scopes.append((indent, key, {}))
            continue
        block = re.fullmatch(r"([|>])(?:[1-9][+-]?|[+-][1-9]?)?", value)
        body = []
        if block:
            while index < len(lines):
                continuation = lines[index]
                if continuation.strip() and len(continuation) - len(continuation.lstrip(" ")) <= indent:
                    break
                body.append(continuation)
                index += 1
            value = textwrap.dedent("\n".join(body))
            if block[1] == ">":
                value = re.sub(r"(?<=\S)\n(?=\S)", " ", value)
        else:
            quote, flow = continued_scalar(value)
            while index < len(lines):
                continuation = lines[index]
                continuation_indent = len(continuation) - len(continuation.lstrip(" "))
                if not quote and not flow and continuation.strip() and continuation_indent <= indent:
                    break
                if not continuation.strip() and not quote and not flow:
                    index += 1
                    continue
                body.append(continuation.strip())
                quote, flow = continued_scalar(continuation, quote, flow)
                index += 1
            if quote or flow:
                raise ValueError(f"line {number}: unterminated workflow scalar")
            value = " ".join([value, *body]) if body else value
            value = scalar_value(value)
        scopes[-1][2][key] = value
        fields.append((number, key, value, scopes.copy()))
    return fields
