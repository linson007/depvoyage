# Federated access to the local gateway

For remote clients see the [HTTP resource server](../GATEWAY.md#streamable-http). The optional gateway mode accepts a short-lived **JWT access token** from an organization's OAuth authorization server. An operator can use an OIDC provider that issues this token profile. The client obtains its token outside DepVoyage. Browser sign-in, token renewal, user provisioning and key distribution stay with the identity system.

```mermaid
sequenceDiagram
    participant I as Organization identity client
    participant R as Local relay
    participant G as Gateway
    participant D as Index
    I->>R: Maintain private access token file
    R->>G: Connect to protected Unix socket
    R->>R: Verify service account UID
    R->>G: Access token and MCP message
    G->>G: Resolve peer UID and local grants
    G->>G: Verify token and subject grants
    G->>D: Read from intersection of grants
    D-->>G: Scoped evidence
    G->>G: Record tool outcome
    G-->>R: Result
```

## What identity protects

The relay checks the caller's grants on each request, including requests for imported Graphify and Repowise evidence. A combined link needs access to both indexed files. An empty provider result can mean the caller lacks visibility. Check `provider_status` using the same identity before deciding what is missing.

The [operator import, live lookup and report commands](PROVIDERS.md#combine-both-providers) run independently of the relay. They do not forward this access token to either external provider. See [sharing imported evidence](../GATEWAY.md#sharing-imported-evidence) before distributing a report.

## Example policy

Suppose the Unix account can read orders and fulfilment. Its federated subject can read fulfilment and shipping. Only **fulfilment** is visible. Either administrator can revoke the overlap. With the issuer policy enabled, every request also needs a valid token, including initialization.

1. Configure the [Unix gateway](../GATEWAY.md) and its UID policy first. Install `requirements/identity.txt` in the service's Python environment.
2. Create a service-owned issuer policy outside the project, using your trusted issuer's exact identifier, the dedicated API audience, subject IDs and public signing keys. The values below are placeholders.

```json
{
  "issuer": "https://id.example",
  "audience": "depvoyage",
  "subjects": {"user-123": ["fulfilment", "shipping"]},
  "jwks": {
    "keys": [
      {"kid": "replace-with-key-id", "kty": "RSA", "use": "sig", "alg": "RS256", "e": "AQAB", "n": "replace-with-public-modulus"}
    ]
  }
}
```

3. Add `--issuer-policy /protected/issuer.json` to the gateway's `serve` command. Omitting this option selects the local UID-only mode. Protect server arguments and files from client writes.
4. Add `--token-file /private/access-token --service-uid 1002` to the relay command. Use the actual numeric gateway UID. Have the identity client atomically replace a user-owned 0600 regular file containing just the compact token. Never place tokens in tracked files, command arguments or MCP inputs. The relay checks the peer account before sending the credential.

## Token and key requirements

The supported profile follows [RFC 9068](https://www.rfc-editor.org/rfc/rfc9068.html) with a fixed RS256 algorithm. The [PyJWT verifier](https://pyjwt.readthedocs.io/en/stable/api.html) checks signature, issuer, audience and temporal claims. The gateway requires an access-token type, a unique trusted key ID, an integer issue and expiry time, a subject, client ID, token ID and a scope claim containing `depvoyage:read`. The claim can be a space-delimited string or a list of strings. Use this dedicated scope for all read tools. ID tokens and opaque access tokens are unsupported.

Only configured public keys are consulted. Obtain the JWKS through your trusted administrative process. Each call reloads the policy. There is no introspection or online revocation check. The default maximum lifetime is 3,600 seconds. Set `max_token_seconds` to a positive integer on the issuer policy to change it. Use `revoked_jti` with an array of token IDs for immediate offline denial. Remove expired IDs during regular policy maintenance. The verifier checks an optional integer `nbf` with no clock tolerance. Keep clocks synchronized. Subject grants accept the same [tool restrictions](../GATEWAY.md#limit-tools-and-check-service-health) as UID grants.

## Grant access by group

List folders for each group instead of each person. A caller receives the union of their groups. An entry under `subjects` replaces the group grants for that person, so an empty list blocks them.

```json
{
  "subjects": {"former-contractor": []},
  "groups": {
    "claim": "groups",
    "grants": {
      "commerce-orders": ["orders", "platform/services/orders"],
      "support": {"folders": ["orders"], "tools": ["index_status", "impact_summary"]}
    }
  }
}
```

A group with a tool list limits the caller to tools allowed by all of their groups. Tokens that replace a long group list with a link are refused. Configure the provider to send only the relevant groups.

Some providers use different claim names. Add a `token` object to accept them. For example, `{"typ":["JWT"],"scope_claim":"scp","client_claim":"azp","id_claim":"uti"}`. Accepting the plain `JWT` type makes the audience check more important, so use an audience reserved for this API.

## Signing key rotation

To follow your provider automatically, run `python3 -m depvoyage.jwks --policy /protected/issuer.json --url https://id.example/keys --interval 300`. It replaces only the key set and keeps the previous keys if the response is unusable. Add `--source` to copy grants from a mounted administrator file at the same time. To rotate by hand, follow these steps.

1. Assign the successor a distinct `kid`. Stage the complete policy in the same protected directory with both public RSA keys (at least 2048 bits each). Preserve ownership, permissions, issuer, audience and grants. If supplied, `key_ops` must be an array containing `"verify"`. Replace the policy by atomic rename.
2. While both keys are trusted, check a scoped read with each token through the relay. Confirm the same expected folders for the same subject and UID. Switch issuance to the successor once both checks pass.
3. For routine retirement, allow the last old tokens to expire. Remove the old key by another atomic replacement. Confirm a fresh token works. For a compromised key, remove it immediately and expect even unexpired tokens signed with it to fail.
4. If reads return `Access denied`, check policy availability, permissions, JSON and the token's matching key ID. Duplicate matches deny that token. A missing or unreadable policy denies all federated requests. Restore a complete policy with only still-trusted keys and retry. No restart is needed. Keep federation enabled throughout recovery.

Unix gateway audit records include the account and tool outcome. Federated records include a pseudonymous `caller_id` derived from the subject. HTTP records also identify the environment when an environment graph is selected. Audit records omit raw tokens, raw subjects, tool inputs and results. A local user who can read the token file can use the token. Keep separate OS accounts, protect the socket directory and avoid sharing token files.

## Validation boundary

[Integration tests](../tests/test_identity.py) generate temporary keys and exercise the socket relay, intersection of grants, key replacement, expired and malformed tokens, wrong audience and issuer, missing scopes and unknown subjects. Run `.venv/bin/python -m unittest -v tests.test_identity.Federation.test_issuer_rollover` for the offline rehearsal. The in-process simulated issuer signs tokens and supplies public keys through temporary policy files. The test calls gateway authorization directly and checks overlap, retirement of an unexpired token, failed updates, recovery and audit outcomes. It bypasses socket transport and does not exercise provider issuance or propagation delays. Validate against a staging tenant before rollout. Public Internet transport, provider discovery and hosted SSO are outside this local gateway mode.
