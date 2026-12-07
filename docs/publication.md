# Public contribution and publication

The canonical project is
[Agentic Mesh](https://github.com/bradcstevens/copilot-agentic-mesh-demo).
Treat source, commits, issues, pull requests, workflow headers, logs, summaries
and artifacts as public. Use synthetic data, role labels and explicit
placeholders instead of captured runtime values. Deployment-bound Microsoft 365
packages stay in approved private custody; public CI publishes stage results,
not ZIP files.

Read [coding standards](../CODING_STANDARDS.md), the
[domain glossary](../GLOSSARY.md), relevant [ADRs](adr/) and the
[CI contracts](ci.md#data-and-lifecycle-contracts) before changing these boundaries.
Authentication uses Entra ID; CI uses OIDC without client secrets. Resource
creation needs authorization and always-run cleanup. A passing source check
does not prove a deployment is ready.

## Public archive checks

From a clean committed public-primary checkout, choose a nonexistent local
directory, then run:

```sh
mkdir public-export
git archive HEAD | tar -xf - -C public-export
python3.12 .github/scripts/check-public-export.py \
  --profile public-primary --allow-missing-name-config public-export
```

The missing-configuration flag is only for public checks. Its notice means the
private naming rule was skipped, not passed. The public-primary profile permits
this project's issue references and an exact list of reviewed URL strings;
repository pages and upstream source citations have no prefix or wildcard
exception, including their query strings and anchors. New citations require a
reviewed allowlist entry. The existing Azure tooling also permits exactly its
pinned upload-artifact JavaScript URL and azd 1.33.0 Linux release-asset URL,
not other commits, versions, queries or fragments. The uploader URL's digest
exception is limited to its exact helper assignment and the scanner's reviewed
literal; it is not a general URL or digest exception.
JSON escapes, percent encoding and HTML entities must
reach a fixed point within four decoding rounds; unsettled input fails closed.
Backslashes and escaped slashes normalize to `/`, repeated separators collapse,
and only hostname case is folded. Every GitHub host token is checked, including
API, raw-content, Pages and gist hosts embedded in other text. Its whole reference
span must equal a normalized allowlist entry. Decoded whitespace or punctuation
cannot turn an unknown reference into an approved prefix. Ordinary balanced
Markdown framing remains outside the reference.
It rejects
unknown repository references, internal operating files, private identifiers,
credentials, digest-like material, symlinks and missing local Markdown links.
Review binaries separately; scanners do not establish publication clearance.
Repository-check CI uses the quiet command wrapper, whose export operation
selects this same public-primary profile. Suite, corpus and workflow inventories
must agree exactly with their reviewed registries; new members require registration.

### Text and reference boundary contract

The threat model is accidental references, plus invisible-character hygiene for
a public repository that accepts outside pull requests. This is not a claim
that a pattern scanner can establish the absence of all private information.

Both archive profiles apply the same character and reference functions to
exported relative paths and file contents. Both require valid UTF-8 text.
Raw text and its fixed-point
decoded form admit only printable ASCII, LF, CR immediately followed by LF,
and the following closed list derived from the reviewed 129-file snapshot.
That snapshot has no TAB characters in text, so TAB is not admitted.

| Code point | Unicode name |
| --- | --- |
| U+00B7 | MIDDLE DOT |
| U+00D7 | MULTIPLICATION SIGN |
| U+00EF | LATIN SMALL LETTER I WITH DIAERESIS |
| U+2013 | EN DASH |
| U+2014 | EM DASH |
| U+201C | LEFT DOUBLE QUOTATION MARK |
| U+201D | RIGHT DOUBLE QUOTATION MARK |
| U+2026 | HORIZONTAL ELLIPSIS |
| U+2192 | RIGHTWARDS ARROW |
| U+2236 | RATIO |

Every other character fails, including C0/C1 controls, Unicode format and bidi
controls, zero-width characters, soft hyphens, non-ASCII spaces, line/paragraph
separators, private-use and unassigned characters, and unlisted fullwidth or
lookalike forms. Findings identify the source file, its original physical line,
the code point and the raw/decoded view. Only reviewed paths appear verbatim;
unknown paths become `<redacted path>`. Diagnostic categories and the code-point
record grammar are closed; rejected values never appear in a finding.
Decoding must still converge within
four rounds. New characters need an explicit reviewed entry, not a Unicode
category exemption.

Host detection also examines raw and decoded views with TAB, LF and CR removed.
Every resulting host-token match must have occupied contiguous positions in its
original view. A token reconstructed across removed characters fails, even when
another host was already contiguous or the completed URL would be approved.

Only the four explicitly listed, signature-checked PNG paths are binary inputs;
adding a NUL to a text file does not exempt it. Other scan rules still apply to
these images, and their visual review remains mandatory. New binary paths need
explicit review. Negative fixtures construct forbidden payloads at runtime.
Python regex and fixture literals use equivalent hex/long-Unicode escapes where
JSON-style decoding would otherwise introduce a forbidden character.

## Maintainer publication gate

Before privately sourced imports or release publication, an authorized
maintainer must scan the exact proposed archive with the locally configured
naming rule and without `--allow-missing-name-config`. If configuration is
absent, the strict scan fails. Keep the configuration and verification evidence
private; never transfer them into source, CI settings or artifacts.

For CI changes, verify both success and failure output through the exact
reviewed wrappers. Public evidence consists of fixed stage labels and results,
not captured command output. Stop publication on any unknown input or failed
gate. Record the blocker, its evidence and the action that resumes work.
