import hashlib
import json


class Conflict(Exception):
    """Reject a stale command and roll back the entire transaction."""


def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, allow_nan=False,
                                     separators=(",", ":")).encode()).hexdigest()
