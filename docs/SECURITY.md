# Security Policy

## Supported versions

Only the latest commit of the `main` branch of [Ris8TR/alexandria-audiobook](https://github.com/Ris8TR/alexandria-audiobook) receives security fixes. There are no maintained release branches: update to the latest `main` before reporting.

Issues that also affect the original project should be reported to [Finrandojin/alexandria-audiobook](https://github.com/Finrandojin/alexandria-audiobook) as well.

## Reporting a vulnerability

Please **do not open a public issue** for security problems.

Report them privately through GitHub: **Security → Report a vulnerability** on this repository ([private advisory form](https://github.com/Ris8TR/alexandria-audiobook/security/advisories/new)). Include:

- what an attacker can do and under which conditions (local only, LAN, exposed server…);
- the steps or a minimal file/request that reproduces it;
- the commit you tested.

You should get a first answer within a week. Once a fix is ready the advisory is published, with credit unless you prefer otherwise.

## Security model

Scriptorium is a **local-first, single-user** application. It trusts whoever can reach its web server, and it is built on that assumption:

- **No authentication.** Every endpoint can be called by anyone who reaches the port. The server listens on `127.0.0.1:4200` by default (`ALEXANDRIA_HOST`, `ALEXANDRIA_PORT`); the Docker image listens on `0.0.0.0` inside the container, so the published port decides who can reach it. Exposing the server to untrusted networks without your own authenticated proxy is outside the supported model.
- **Requests from other web sites are refused** (`app/request_origin.py`, covered by `app/tests/test_request_origin.py`). The `Host` must be an IP address, `localhost`, a name without dots or one listed in `ALEXANDRIA_ALLOWED_HOSTS`, which stops DNS rebinding; commands (POST, DELETE…) with a cross-site `Origin` or `Referer` are refused unless the origin is local or listed in `ALEXANDRIA_ALLOWED_ORIGINS` / `CORS_ORIGINS`. Only `CORS_ORIGINS` (localhost by default) may read the answers from another page. Other apps served from this computer or the private network are trusted, and clients that are not browsers are not checked: this does not replace authentication.
- **Secrets in plain text.** LLM and Anthropic API keys entered in Setup are stored unencrypted in `data/config.json` and returned to the web UI. Protect that file and the server like the keys themselves.
- **Uploaded files are parsed locally**: books (`.txt`, `.md`, `.epub`), reference audio, LoRA dataset ZIPs and cover images. Parsers must never write outside their target folders: ZIP extraction rejects absolute paths and `..` entries (`safe_extract_zip` in `app/utils.py`, covered by `app/tests/test_safe_extract.py`). Path traversal, archive bombs or code execution through an uploaded file are in scope.
- **GPU and CPU consumers.** Script generation, TTS rendering, LoRA training and dataset building start long-running jobs and subprocesses on request. Anyone who can reach the server can keep the GPU busy; this is expected locally and one more reason not to expose it.
- **Pinned libraries.** `qwen-tts` requires exactly `transformers==4.57.3`, which has published advisories about loading untrusted models. Scriptorium loads only the official Qwen models; import LoRA adapters only from people you trust.
- **Outbound connections** go only to the endpoints you configure (your LLM server, the Anthropic API if selected, Hugging Face for model downloads). Scriptorium runs no plugin or MCP server and accepts no remote code.
- **Voice data.** Reference recordings and trained adapters are personal data of the people whose voices they contain. They stay on your machine; the whole `data/` folder is excluded from git.

In scope: anything that breaks these boundaries — writing or reading files outside the project folders, running code through crafted input, leaking keys or files to a third party, or reaching the server from another machine when it is configured to listen only locally.

Out of scope: actions by someone who already has access to the web UI as intended (it has no users or roles), denial of service on an exposed server, and vulnerabilities in third-party models or LLM servers.
