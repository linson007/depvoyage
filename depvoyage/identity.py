"""Offline resource-server checks for access tokens from one trusted issuer."""

import hashlib
import json
import os
from urllib.parse import urlsplit

import jwt

SCOPE = "depvoyage:read"


def token_shape(settings):
    """Map an explicitly reviewed provider profile onto the default RFC 9068 claims."""
    names = {"scope": "scope", "client": "client_id", "id": "jti"}
    if not isinstance(settings, dict) or set(settings) - {"typ", "scope_claim", "client_claim", "id_claim"}:
        raise ValueError("Invalid token settings")
    shape = {key: settings.get(key + "_claim", default) for key, default in names.items()}
    shape["typ"] = settings.get("typ", ["at+jwt", "application/at+jwt"])
    if (
        not isinstance(shape["typ"], list)
        or not shape["typ"]
        or not all(value is None or isinstance(value, str) for value in shape["typ"])
        or not all(isinstance(shape[key], str) and shape[key] for key in names)
    ):
        raise ValueError("Invalid token settings")
    return shape


def subject_grant(policy, claims):
    """A named subject overrides groups, so an empty list always revokes access."""
    subjects = policy.get("subjects", {})
    if claims["sub"] in subjects:
        return subjects[claims["sub"]]
    groups = policy["groups"]
    if not isinstance(groups, dict) or set(groups) != {"claim", "grants"}:
        raise ValueError("Expected group claim and grants")
    held = claims.get(groups["claim"])
    if not isinstance(held, list) or not all(isinstance(name, str) for name in held):
        raise PermissionError("Missing group claim")
    folders = set()
    tools = None
    for name in held:
        grant = groups["grants"].get(name)
        if grant is None:
            continue
        if isinstance(grant, dict):
            if set(grant) != {"folders", "tools"}:
                raise ValueError("Invalid group grant")
            # A folder grant from one group must not widen the tools of another.
            tools = set(grant["tools"]) if tools is None else tools & set(grant["tools"])
            grant = grant["folders"]
        folders.update(grant)
    if not folders:
        raise PermissionError("No group grant")
    return {"folders": sorted(folders), "tools": sorted(tools)} if tools is not None else sorted(folders)


def folders_for_token(policy, token, principal=None, *, scopes_out=None):
    """All trust material is operator-supplied. JWT headers never select a network location."""
    required = {"issuer", "audience", "jwks"}
    if (
        not isinstance(policy, dict)
        or not required
        <= set(policy)
        <= required | {"subjects", "groups", "token", "max_token_seconds", "revoked_jti"}
        or not {"subjects", "groups"} & set(policy)
    ):
        raise ValueError("Invalid issuer policy")
    shape = token_shape(policy.get("token", {}))
    issuer, audience = policy["issuer"], policy["audience"]
    if not isinstance(issuer, str) or not isinstance(audience, str) or not audience.strip():
        raise ValueError("Invalid issuer or audience")
    url = urlsplit(issuer)
    if url.scheme != "https" or not url.hostname or url.username is not None or url.query or url.fragment:
        raise ValueError("Expected an HTTPS issuer")
    if not token or not isinstance(token, str) or len(token) > 16384:
        raise PermissionError("Missing access token")
    header = jwt.get_unverified_header(token)
    kid = header.get("kid")
    if (
        header.get("alg") != "RS256"
        or header.get("typ") not in shape["typ"]
        or not isinstance(kid, str)
        or not kid
        or "crit" in header
    ):
        raise PermissionError("Unexpected access token profile")
    candidates = [jwk for jwk in policy["jwks"]["keys"] if jwk.get("kid") == kid]
    if len(candidates) != 1:
        raise PermissionError("Unknown signing key")
    jwk = candidates[0]
    operations = jwk.get("key_ops", ["verify"])
    if (
        jwk.get("kty") != "RSA"
        or jwk.get("use", "sig") != "sig"
        or jwk.get("alg", "RS256") != "RS256"
        or "d" in jwk
        or not isinstance(operations, list)
        or "verify" not in operations
    ):
        raise PermissionError("Unexpected signing key")
    key = jwt.PyJWK.from_dict(jwk, algorithm="RS256").key
    if key.key_size < 2048:
        raise PermissionError("Signing key below minimum size")
    claims = jwt.decode(
        token,
        key,
        algorithms=["RS256"],
        issuer=issuer,
        audience=audience,
        options={
            "require": ["iss", "sub", "aud", "iat", "exp", shape["scope"], shape["client"], shape["id"]]
        },
    )
    scopes = claims[shape["scope"]]
    if not isinstance(scopes, (str, list)) or SCOPE not in (
        scopes.split() if isinstance(scopes, str) else scopes
    ):
        raise PermissionError("Missing scope")
    identifier = claims[shape["id"]]
    if not all(
        isinstance(value, str) and value.strip()
        for value in (claims["sub"], claims[shape["client"]], identifier)
    ):
        raise PermissionError("Missing identity")
    if not all(type(claims[k]) is int for k in ("iat", "exp")) or claims["exp"] <= claims["iat"]:
        raise PermissionError("Invalid lifetime")
    maximum = policy.get("max_token_seconds", 3600)
    revoked = policy.get("revoked_jti", [])
    if type(maximum) is not int or maximum <= 0 or claims["exp"] - claims["iat"] > maximum:
        raise PermissionError("Token lifetime exceeds policy")
    if "nbf" in claims and type(claims["nbf"]) is not int:
        raise PermissionError("Invalid token start time")
    if not isinstance(revoked, list) or not all(isinstance(j, str) for j in revoked) or identifier in revoked:
        raise PermissionError("Revoked token or invalid policy")
    if principal is not None:
        principal["caller_id"] = hashlib.sha256(json.dumps([issuer, claims["sub"]]).encode()).hexdigest()
    grant = subject_grant(policy, claims)
    if scopes_out is not None:
        scopes_out.update(scopes.split() if isinstance(scopes, str) else scopes)
    return grant


def verify(path, token, check_file, unique, *, resource=None, issuer=None, principal=None, scopes_out=None):
    try:
        with path.open() as handle:
            check_file(os.fstat(handle.fileno()))
            policy = json.load(handle, object_pairs_hook=unique)
        if resource is not None and (policy["audience"] != resource or policy["issuer"] != issuer):
            raise PermissionError("Unexpected resource policy")
        return folders_for_token(policy, token, principal, scopes_out=scopes_out)
    except (jwt.PyJWTError, ValueError, TypeError, AttributeError, KeyError, OverflowError) as exc:
        raise PermissionError("Invalid access grant") from exc
