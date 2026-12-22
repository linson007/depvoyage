# Federated access to the local gateway

The optional gateway mode accepts a short-lived **JWT access token** from an organization's OAuth authorization server. An operator can use an OIDC provider that issues this token profile. The client obtains its token outside DepVoyage. Browser sign-in, token renewal, user provisioning and key distribution stay with the identity system.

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

## Example policy

Suppose the Unix account can read orders and fulfilment. Its federated subject can read fulfilment and shipping. Only **fulfilment** is visible. Either administrator can revoke the overlap. With the issuer policy enabled, every request also needs a valid token, including initialization.

1. Configure the [Unix gateway](../GATEWAY.md) and its UID policy first. Install `requirements-identity.txt` in the service's Python environment.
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

The supported profile follows [RFC 9068](https://www.rfc-editor.org/rfc/rfc9068.html) with a fixed RS256 algorithm. The [PyJWT verifier](https://pyjwt.readthedocs.io/en/stable/api.html) checks signature, issuer, audience and temporal claims. The gateway requires an access-token type, a unique trusted key ID, an integer issue and expiry time, a subject, client ID, token ID and the space-delimited scope `depvoyage:read`. Use this dedicated scope for all read tools. ID tokens and opaque access tokens are unsupported.

Only configured public keys are consulted. Obtain the JWKS through your trusted administrative process. Publish both current and next public keys before rotation, and remove retired keys when appropriate. Replace the whole policy atomically. Each call reloads it. Removing a subject or key denies subsequent calls. There is no introspection or online revocation check. Keep access tokens short-lived.

Audit records identify the Unix account and tool outcome. They omit tokens, subjects, inputs and results. A local user who can read the token file can use the token. Keep separate OS accounts, protect the socket directory and avoid sharing token files.

## Validation boundary

[Integration tests](../test_identity.py) generate temporary keys and exercise the socket relay, intersection of grants, key replacement, expired and malformed tokens, wrong audience and issuer, missing scopes and unknown subjects. Validate against a staging tenant before rollout. Public Internet transport, provider discovery, automatic JWKS refresh and hosted SSO are outside this local gateway mode.
