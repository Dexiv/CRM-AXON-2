"""Every check of the build in one run: the local stand-in for CI until the work moves to the repository.

    uv run --no-project --python 3.12 --with-requirements ../requirements.txt --with playwright python -B check_all.py
"""
import os
import subprocess
import sys
import time

PY = [sys.executable, "-B"]
STEPS = [
    ("Модульные тесты сервера", PY + ["-m", "unittest", "test_funnel", "test_comparison", "test_scenarios", "test_experiment", "test_queue", "test_exchange", "test_general", "test_case_form", "test_service", "test_transfer", "test_report", "test_staff_intake", "test_directory", "test_team_admin", "test_ops", "test_booking", "test_telegram_poll", "test_stand_channels", "test_channel_greeting", "test_inbox", "test_dialogue_request", "test_web_chat"]),
    ("Модульные тесты интерфейса", ["npx.cmd" if os.name == "nt" else "npx", "vitest", "run"]),
    ("Типы и сборка интерфейса", ["npm.cmd" if os.name == "nt" else "npm", "run", "build"]),
    ("Сквозной сценарий в браузере", PY + ["stand.py", "--verify"]),
    ("Режим эксперимента", PY + ["stand.py", "--verify-experiment"]),
    ("Роль, RLS и восстановление копии", PY + ["stand.py", "--ops-check"]),
]


def main():
    os.environ["PYTHONUTF8"] = "1"
    results = []
    for name, command in STEPS:
        started = time.monotonic()
        done = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace")
        seconds = time.monotonic() - started
        ok = done.returncode == 0
        results.append((name, ok, seconds))
        print(("PASS" if ok else "FAIL") + f"  {name}  ({seconds:.0f} с)", flush=True)
        if not ok:
            print((done.stdout + done.stderr)[-3000:], flush=True)
    failed = [r for r in results if not r[1]]
    print(f"\nИтого: {len(results) - len(failed)} из {len(results)} проверок пройдено", flush=True)
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
