"""Offline resource-server checks for access tokens from one trusted issuer."""

import hashlib
import json
import os
from urllib.parse import urlsplit

import jwt

SCOPE = "depvoyage:read"


def folders_for_token(policy, token, principal=None):
    """All trust material is operator-supplied. JWT headers never select a network location."""
    required = {"issuer", "audience", "subjects", "jwks"}
    if not isinstance(policy, dict) or not required <= set(policy) <= required | {
        "max_token_seconds",
        "revoked_jti",
    }:
        raise ValueError("Invalid issuer policy")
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
        or header.get("typ") not in ("at+jwt", "application/at+jwt")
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
        options={"require": ["iss", "sub", "aud", "iat", "exp", "scope", "client_id", "jti"]},
    )
    if not isinstance(claims["scope"], str) or SCOPE not in claims["scope"].split():
        raise PermissionError("Missing scope")
    if not all(isinstance(claims[k], str) and claims[k].strip() for k in ("sub", "client_id", "jti")):
        raise PermissionError("Missing identity")
    if not all(type(claims[k]) is int for k in ("iat", "exp")) or claims["exp"] <= claims["iat"]:
        raise PermissionError("Invalid lifetime")
    maximum = policy.get("max_token_seconds", 3600)
    revoked = policy.get("revoked_jti", [])
    if type(maximum) is not int or maximum <= 0 or claims["exp"] - claims["iat"] > maximum:
        raise PermissionError("Token lifetime exceeds policy")
    if "nbf" in claims and type(claims["nbf"]) is not int:
        raise PermissionError("Invalid token start time")
    if (
        not isinstance(revoked, list)
        or not all(isinstance(j, str) for j in revoked)
        or claims["jti"] in revoked
    ):
        raise PermissionError("Revoked token or invalid policy")
    if principal is not None:
        principal["caller_id"] = hashlib.sha256(json.dumps([issuer, claims["sub"]]).encode()).hexdigest()
    return policy["subjects"][claims["sub"]]


def verify(path, token, check_file, unique, *, resource=None, issuer=None, principal=None):
    try:
        with path.open() as handle:
            check_file(os.fstat(handle.fileno()))
            policy = json.load(handle, object_pairs_hook=unique)
        if resource is not None and (policy["audience"] != resource or policy["issuer"] != issuer):
            raise PermissionError("Unexpected resource policy")
        return folders_for_token(policy, token, principal)
    except (jwt.PyJWTError, ValueError, TypeError, AttributeError, KeyError, OverflowError) as exc:
        raise PermissionError("Invalid access grant") from exc
