"""Reject ambiguous objects in operator policies and imported JSON."""


def unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate JSON key")
    return obj


MAX_ARTIFACT = 128 * 1024 * 1024


def read_artifact(path):
    """Reject oversized exports even if the file grows after stat."""
    if path.stat().st_size > MAX_ARTIFACT:
        raise ValueError("Artifact exceeds 128 MiB")
    with path.open("rb") as stream:
        data = stream.read(MAX_ARTIFACT + 1)
    if len(data) > MAX_ARTIFACT:
        raise ValueError("Artifact exceeds 128 MiB")
    return data
