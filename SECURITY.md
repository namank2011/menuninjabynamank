# Security Policy

## Deployment & Hardening

- **Authentication:** Local single-user mode defaults to `ENABLE_AUTH=false`. For any shared, networked, or production deployment, set `ENABLE_AUTH=true`, a strong random `AUTH_SECRET_KEY`, and explicit `SUPER_ADMIN_EMAIL` / `SUPER_ADMIN_PASSWORD` values in `.env` (never commit `.env`).
- **CORS:** Configure `ALLOWED_ORIGINS` with the exact origins allowed to access the API.
- **POS API Keys & Webhooks:** Seeded POS partner keys are generated randomly per installation (or overridden via environment variables). Outbound webhook URLs must use `http`/`https` and are validated against loopback, link-local, and private IP ranges.
- **File Handling:** Uploaded files and generated exports are validated against directory traversal (`Path.name` + `is_relative_to`) and temporary extraction artifacts are cleaned up after processing.

## Reporting a Vulnerability

If you discover a security vulnerability in Menu Ninja:

1. **Do not** open a public GitHub issue with exploit details or sensitive credentials.
2. Contact the repository maintainer privately (via GitHub security advisories or direct maintainer contact) with a description of the issue, reproduction steps, and affected files/endpoints.
3. Allow reasonable time for triage and a fix before public disclosure.
