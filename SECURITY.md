# Security policy

Use [GitHub private vulnerability reporting](https://github.com/linson007/depvoyage/security/advisories/new) for suspected vulnerabilities, including unauthorized evidence disclosure, scope bypass or unexpected code execution. Avoid public issues and pull requests for sensitive reports.

Include the commit or version, platform, affected entry point, expected access boundary and a minimal synthetic reproduction. Remove tokens, private URLs, repository names, source excerpts and personal data. Keep production snapshots, traces and logs private.

The project is in developer preview. Security fixes target the main branch. There is currently no maintained backport series or guaranteed response time.

## Operating boundaries

- Treat the SQLite index, replicas, backups, reports and MCP output as sensitive as the source they contain. Restrict file access and define retention before indexing.
- Local CLI access assumes a trusted operator. A reader who can open the database directly can bypass gateway restrictions. Use the [gateway](GATEWAY.md) and [identity guide](architecture/IDENTITY.md) for shared access.
- Isolate indexing from serving. Run optional tools with limited privileges and only use trusted helper binaries, models and configurations.
- Treat indexed documents and code as untrusted input to agents. Review citations before acting on recommendations. Keep write credentials away from read-only query processes.
