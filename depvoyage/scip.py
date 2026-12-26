"""Read the SCIP protobuf fields needed for file-bound symbol navigation."""

import json
from functools import lru_cache
from depvoyage.json_util import read_artifact, unique


@lru_cache(maxsize=1)
def index_type():
    # Wire subset of https://github.com/scip-code/scip/blob/main/scip.proto.
    # Use the protobuf runtime to skip unknown fields and decode packed ranges.
    from google.protobuf import descriptor_pb2, descriptor_pool, message_factory

    schema = descriptor_pb2.FileDescriptorProto(name="depvoyage_scip.proto", syntax="proto3")
    fields = descriptor_pb2.FieldDescriptorProto

    def message(name, *specs):
        msg = schema.message_type.add(name=name)
        for number, key, kind in specs:
            repeated = key.endswith("*")
            field = msg.field.add(
                name=key.rstrip("*"),
                number=number,
                label=fields.LABEL_REPEATED if repeated else fields.LABEL_OPTIONAL,
            )
            if isinstance(kind, str):
                field.type = fields.TYPE_MESSAGE
                field.type_name = "." + kind
            else:
                field.type = kind

    integer = fields.TYPE_INT32
    text = fields.TYPE_STRING
    message(
        "SingleLineRange",
        (1, "line", integer),
        (2, "start_character", integer),
        (3, "end_character", integer),
    )
    message(
        "MultiLineRange",
        (1, "start_line", integer),
        (2, "start_character", integer),
        (3, "end_line", integer),
        (4, "end_character", integer),
    )
    message(
        "Occurrence",
        (1, "range*", integer),
        (2, "symbol", text),
        (3, "symbol_roles", integer),
        (8, "single_line_range", "SingleLineRange"),
        (9, "multi_line_range", "MultiLineRange"),
    )
    message("Relationship", (1, "symbol", text), (3, "is_implementation", fields.TYPE_BOOL))
    message("SymbolInformation", (1, "symbol", text), (4, "relationships*", "Relationship"))
    message(
        "Document",
        (1, "relative_path", text),
        (2, "occurrences*", "Occurrence"),
        (3, "symbols*", "SymbolInformation"),
    )
    message("Index", (2, "documents*", "Document"))
    descriptor = descriptor_pool.DescriptorPool().Add(schema)
    return message_factory.GetMessageClass(descriptor.message_types_by_name["Index"])


def read(path):
    return decode(path, read_artifact(path))


def decode(path, data):
    """Decode the bytes already checked against a CI manifest."""
    if path.suffix != ".scip":
        return json.loads(data, object_pairs_hook=unique)
    try:
        from google.protobuf.json_format import MessageToDict
    except ImportError as exc:
        raise ValueError("Install requirements/scip.txt for binary SCIP") from exc
    from google.protobuf.message import DecodeError

    try:
        index = index_type().FromString(data)
    except DecodeError as exc:
        raise ValueError("Invalid SCIP protobuf") from exc
    if not index.documents:
        raise ValueError("No SCIP documents")
    return {"documents": (MessageToDict(d) for d in index.documents)}


def location(item):
    if not isinstance(item, dict):
        raise ValueError("Expected a SCIP occurrence")
    single = item.get("singleLineRange")
    multi = item.get("multiLineRange")
    if any(
        k in item and (not isinstance(item[k], dict) or not item[k])
        for k in ("singleLineRange", "multiLineRange")
    ):
        raise ValueError("Invalid SCIP range")
    if single is not None:
        loc = [single.get(k, 0) for k in ("line", "startCharacter", "endCharacter")]
    elif multi is not None:
        loc = [multi.get(k, 0) for k in ("startLine", "startCharacter", "endLine", "endCharacter")]
    else:
        loc = item.get("range", [])
    if (
        not isinstance(loc, list)
        or len(loc) not in (3, 4)
        or any(type(v) is not int or not 0 <= v < 10**9 for v in loc)
    ):
        raise ValueError("Invalid SCIP range")
    return loc[0] + 1, loc[1]


def occurrences(doc):
    parents = {}
    for symbol in doc.get("symbols", []):
        for relation in symbol.get("relationships", []):
            if relation.get("isImplementation") is True:
                parents.setdefault(symbol["symbol"], set()).add(relation["symbol"])
    for item in doc.get("occurrences", []):
        name = item.get("symbol", "")
        if not name or name.startswith("local ") or len(name) > 512:
            continue
        line, column = location(item)
        defined = item.get("symbolRoles", 0) & 1
        yield line, column, name, "definition" if defined else "reference"
        if defined:
            for parent in sorted(parents.get(name, ())):
                if parent and not parent.startswith("local ") and len(parent) <= 512 and parent != name:
                    yield line, column, parent, "implementation"
