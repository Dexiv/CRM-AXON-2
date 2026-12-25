"""Export unit ordinal correspondences from Windows ICU for offline citation checks."""
import ctypes as c
from hashlib import sha256
import json
from pathlib import Path


def build():
    lib = c.WinDLL("icu.dll", winmode=0x800)  # System32 only
    lib.unum_open.restype = c.c_void_p
    version = (c.c_uint8 * 4)()
    lib.u_getVersion(version)
    positions = {}
    for locale in (b"ru", b"ky", b"en"):
        err = c.c_int32()
        handle = c.c_void_p(lib.unum_open(5, None, 0, locale, None, c.byref(err)))  # UNUM_SPELLOUT
        if not handle or err.value > 0:
            raise ValueError("ICU spellout unavailable")
        try:
            buf = c.create_unicode_buffer(8192)
            lib.unum_getTextAttribute(handle, 7, buf, len(buf), c.byref(err))  # PUBLIC_RULESETS
            rules = [r for r in buf.value.split(";") if r.startswith("%spellout-ordinal")]
            if not rules or err.value > 0:
                raise ValueError("missing ordinal data")
            for rule in rules:
                lib.unum_setTextAttribute(handle, 6, rule, len(rule), c.byref(err))  # DEFAULT_RULESET
                for rank in range(1, 10):
                    lib.unum_format(handle, rank, buf, len(buf), None, c.byref(err))
                    word = buf.value.casefold()
                    if (err.value > 0 or not word.isalpha()
                            or positions.setdefault(word, rank) != rank):
                        raise ValueError("ambiguous position")
        finally:
            lib.unum_close(handle)
    data = dict(icu=list(version), positions=positions)
    raw = (json.dumps(data, sort_keys=True, ensure_ascii=False, indent=2) + "\n").encode()
    dest = Path(__file__).resolve().parents[1] / "axon/language/positions.json"
    dest.write_bytes(raw)
    print(len(positions), sha256(raw).hexdigest())


if __name__ == "__main__":
    build()
