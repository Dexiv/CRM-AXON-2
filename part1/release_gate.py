"""Pure local release-check helpers: no credential values or external operations."""
from pathlib import Path, PurePosixPath
import os
import re
import subprocess

SENSITIVE_PREFIXES = (
    "AXON_", "GEMINI_", "GOOGLE_", "OPENAI_", "OPENROUTER_", "TELEGRAM_",
    "DJANGO_", "PG", "LAB_",
)
SENSITIVE_NAMES = {
    "DATABASE_URL", "PART1_VERIFY_ONLY", "PYTHONPATH", "MODEL_TRACE",
    "TEAM_PASSWORD", "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE",
    "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES",
}
STATIC_ROOTS = {"axon", "architecture", "part1", "tools", "demo"}
SOURCE_SUFFIXES = {
    ".py", ".txt", ".json", ".yaml", ".yml", ".html", ".js", ".css",
    ".ts", ".tsx", ".svg", ".png", ".jpg", ".jpeg", ".webp", ".woff", ".woff2",
    ".cmd", ".sql", ".md",
}
EXCLUDED = {
    ".git", ".claude", ".codex", "node_modules", "__pycache__", "results",
    "outputs", "checks", "deploy", "research", "docs",
}


def synthetic_environment(environ):
    """Data-source/credential overrides cannot affect release-only commands."""
    clean = {k: v for k, v in environ.items()
             if not k.upper().startswith(SENSITIVE_PREFIXES)
             and k.upper() not in SENSITIVE_NAMES}
    return {**clean, "UV_OFFLINE": "1", "PYTHONUTF8": "1",
            "PYTHONDONTWRITEBYTECODE": "1"}


def _canonical_parts(name):
    path = PurePosixPath(name)
    parts = path.parts
    # Do not let pathlib normalize traversal, doubled separators, or Windows
    # separators before the allowlist sees them.
    if (not parts or path.is_absolute() or "/".join(parts) != name
            or chr(92) in name or any(part in ("", ".", "..") or ":" in part
                                     or part.casefold().startswith(".env")
                                     for part in parts)):
        return None
    return parts


def synthetic_path(name):
    """Allow only code/assets needed by the entry contract in the same-device copy.

    Names from Git are still untrusted: resolve and check containment before copying.
    Never copy .env, logs, session DBs, reports or local knowledge/tool directories.
    """
    parts = _canonical_parts(name)
    if not parts or any(part.casefold() in EXCLUDED for part in parts):
        return False
    if len(parts) == 1:
        return parts[0] in {"manage.py", "requirements.txt"}
    return parts[0] in STATIC_ROOTS and PurePosixPath(name).suffix.casefold() in SOURCE_SUFFIXES


def release_source_path(name):
    """Fingerprint tested code and selected immutable inputs, not generated results."""
    if name == "part1/deploy/.env.example":
        return True  # tracked template: no runtime .env and no credential values
    if synthetic_path(name):
        return not name.startswith("part1/dist/")
    parts = _canonical_parts(name)
    if not parts:
        return False
    if any(part.casefold() in EXCLUDED - {"deploy", "research"} for part in parts):
        return False
    path = PurePosixPath(name)
    if parts[0] == "tests":
        return path.suffix in {".py", ".json"}
    if parts[:2] == ("part1", "deploy"):
        return (path.suffix in {".py", ".sh", ".yml", ".yaml", ".template", ".dockerignore"}
                or path.name == "Dockerfile")
    if parts[:2] == ("part1", "research"):
        return path.suffix == ".py" or path.name in {
            "bindings.json", "cases.json", "language-probes.json", "corpus.json",
            "documents.json", "escalation-cases.json",
        }
    return False



def candidate_paths(repo, environ):
    """Tracked/visible source names or a restricted walk of a restored no-Git copy.

    The fallback never walks private directories, generated artifacts or symlinked
    directories, and callers apply their own exact allowlist before reading.
    """
    repo = Path(repo).resolve()
    try:
        def git(*args):
            return subprocess.check_output(["git", "-c", "core.quotepath=false", *args],
                                           cwd=repo, env=environ, stderr=subprocess.DEVNULL)
        top = Path(git("rev-parse", "--show-toplevel").decode("utf-8").strip()).resolve()
        if top != repo:
            raise ValueError("parent checkout, not requested project")
        head = git("rev-parse", "HEAD").decode("ascii").strip()
        names = set(git("ls-files", "-z", "--cached", "--others", "--exclude-standard")
                    .decode("utf-8").split(chr(0))) - {""}
        return head, sorted(names)
    except (OSError, ValueError, subprocess.SubprocessError):
        names = {"manage.py", "requirements.txt"}
        prune = EXCLUDED - {"deploy", "research"}
        for top in STATIC_ROOTS | {"tests"}:
            root = repo / top
            if not root.is_dir() or root.is_symlink() or not root.resolve().is_relative_to(repo):
                continue
            for current, dirs, files in os.walk(root, followlinks=False):
                folder = Path(current)
                dirs[:] = [name for name in dirs
                           if name.casefold() not in prune and not name.casefold().startswith(".env")
                           and not (folder / name).is_symlink()
                           and (folder / name).resolve().is_relative_to(repo)]
                names.update((folder / name).relative_to(repo).as_posix() for name in files)
        return None, sorted(names)



def test_counts(output):
    """Extract only bounded numeric summaries from known test-runner lines."""
    output = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", output)
    unittest = re.findall(r"(?m)^Ran ([0-9]{1,7}) tests? in [0-9.]+s\s*$", output)
    vitest = re.findall(r"(?m)^\s*Tests\s+([0-9]{1,7}) passed\s+\([0-9]{1,7}\)\s*$", output)
    result = {}
    if unittest:
        result["unittest_ran"] = int(unittest[-1])
    if vitest:
        result["vitest_passed"] = int(vitest[-1])
    return result
