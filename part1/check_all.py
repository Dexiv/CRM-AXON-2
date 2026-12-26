"""Every check of the build in one run: the local stand-in for CI until the work moves to the repository.

    uv run --no-project --python 3.12 --with-requirements ../requirements.txt --with playwright python -B check_all.py
"""
import argparse
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
import subprocess
import sys
import time
from uuid import uuid4

from release_gate import synthetic_environment, release_source_path, candidate_paths, test_counts

PY = [sys.executable, "-B"]
STEPS = [
    ("Все локальные модульные тесты Python", PY + ["-m", "unittest", "discover", "-s", ".", "-p", "test_*.py"]),
    ("Модульные тесты справочника", PY + ["-m", "unittest", "test_nomad_guide"]),
    ("Модульные тесты интерфейса", ["npm.cmd" if os.name == "nt" else "npm", "run", "test"]),
    ("Типы и сборка интерфейса", ["npm.cmd" if os.name == "nt" else "npm", "run", "build"]),
    ("Сквозной сценарий в браузере", PY + ["stand.py", "--verify"]),
    ("Справочник и FAQ на временной базе", PY + ["verify_nomad.py"]),
    ("Новая оболочка, очередь и гостевой интерфейс", PY + ["stand.py", "--verify-workspace"]),
    ("Автономный справочник без ИИ", PY + ["stand.py", "--verify-workspace", "--no-integrations"]),
    ("Гостевой обработчик, снимок PMS и готовность API", PY + ["-m", "unittest", "test_guest_availability", "test_pms_snapshot", "test_runtime_health"]),
    ("Миграции и тесты ядра на временной PostgreSQL", PY + ["../tools/local.py", "test"]),
    ("Протокол измерения и разметка", PY + ["-m", "unittest", "discover", "-s", "research/availability", "-p", "test_protocol.py"]),
    ("Фиксированный опыт доступности", PY + ["research/availability/benchmark.py", "--repeats", "1", "--strict"]),
    ("Учёт номерного фонда: PostgreSQL и роли", PY + ["verify_inventory.py"]),
    ("Гостевой ассистент: заявки о наличии без внешней модели", PY + ["verify_guest_availability.py"]),
    ("Номерной фонд в Chromium", PY + ["stand.py", "--verify-availability", "--no-integrations"]),
    ("Production-конфигурация: синтетический источник", PY + ["verify_snapshot_deployment.py"]),
    ("Администратор RU/KY/EN: запросы, альтернативы, точный FAQ", PY + ["verify_concierge.py"]),
    ("Безопасный локальный порт, многоязычная маршрутизация", PY + ["-m", "unittest", "test_browser_server", "test_concierge"]),
    ("Тестовый канал: отказ от отправки устаревшей цены", PY + ["verify_concierge_channels.py"]),
    ("Администратор RU/KY/EN в Chromium", PY + ["stand.py", "--verify-concierge", "--no-integrations"]),
    ("Сравнение источников: тесты протокола", PY + ["-m", "unittest", "discover", "-s", "research/concierge", "-p", "test_study.py"]),
    ("Сравнение источников: воспроизводимый опыт без LLM", PY + ["research/concierge/study.py", "--strict"]),
    ("Решения об эскалации в сложных формулировках", PY + ["research/concierge/escalation.py"]),
    ("Глобальная локализация в браузере", PY + ["stand.py", "--verify-locale"]),
    ("Web-only режим, три языка и отказ провайдера", PY + ["verify_web_only.py"]),
    ("Отказы провайдера, изоляция и защита от подмены", PY + ["verify_provider_resilience.py"]),
    ("Границы тестовых вызовов модели", PY + ["-m", "unittest", "test_live_webchat_guard"]),
    ("Диалог с подставной моделью в веб-чате", PY + ["verify_live_webchat.py"]),
    ("Пакетный тариф, намерение без пакета и границы ingress", PY + ["-m", "unittest", "test_package_dialogue", "test_ingress_policy"]),
    ("29.12–02.01: фиксированная матрица политики и вместимости", PY + ["verify_holiday_policy.py"]),
    ("Сохранение дат и состава в обычном чате, без модели", PY + ["verify_package_dialogue.py"]),
    ("Форма расчёта и обычный гостевой чат (подставная модель)", PY + ["stand.py", "--verify-quote"]),
    ("Форма расчёта и локальный помощник без модели", PY + ["stand.py", "--verify-quote", "--no-integrations"]),
    ("Ограниченная локальная нагрузка и конкурентность", PY + ["verify_local_load.py"]),
    ("Плановые номероночи: формулы и неполный источник", PY + ["-m", "unittest", "test_room_night_metrics"]),
    ("Номероночи: локальный снимок и конкурирующие переносы", PY + ["verify_room_nights.py"]),
    ("Миграция 0023→0024 с заполненным фондом и восстановление", PY + ["verify_inventory_migration.py"]),
    ("Календарь номерного фонда и изменение резерва в Chromium", PY + ["stand.py", "--verify-calendar", "--no-integrations"]),
    ("Номероночи в сводке: действующие планы, перенос и роли", PY + ["stand.py", "--verify-room-nights", "--no-integrations"]),
    ("Очистка и изоляция контекста передачи", PY + ["-m", "unittest", "test_handoff_context"]),
    ("Контекст передачи сотруднику и права доступа", PY + ["verify_handoff_context.py"]),
    ("Контекст и локальное оформление из гостевого веб-чата", PY + ["stand.py", "--verify-handoff"]),
    ("Редактор процесса: пробный переход, версия проверки и гонка сценариев", PY + ["verify_process_editor.py"]),
    ("Редактор процесса в Chromium: проверка до публикации", PY + ["stand.py", "--verify-process"]),
    ("История клиента, профиль заявки и конфликт редактирования", PY + ["stand.py", "--verify-customers"]),
    ("Сводка и действия: область доступа, pinned stages и переход к очереди", PY + ["stand.py", "--verify-summary"]),
    ("Рабочее место оператора: правила следующего действия", PY + ["-m", "unittest", "test_workbench"]),
    ("Рабочее место оператора: role/tenant и серверные решения", PY + ["verify_operator.py"]),
    ("Оператор в Chromium: точные переходы диалог/заявка", PY + ["stand.py", "--verify-operator"]),
    ("Рабочее пространство: вход, профиль, каналы, роли и отзыв доступа", PY + ["stand.py", "--verify-workspace-journey"]),
    ("Атомарная конфигурация канала и приветствия: concurrent PostgreSQL", PY + ["verify_channel_config.py"]),
    ("Миграция config revision и восстановление", PY + ["verify_channel_config_migration.py"]),
    ("Конфликты конфигурации и приветствия в Chromium", PY + ["stand.py", "--verify-channel-config", "--no-integrations"]),
    ("HTTP auth, CSRF, proxy and guest boundary", PY + ["verify_http_security.py"]),
    ("Безопасный guest route в Chromium", PY + ["stand.py", "--verify-security"]),
    ("Готовность, bounded operations, diagnostics, восстановление PostgreSQL", PY + ["verify_operations.py"]),
    ("Операционная диагностика в Сводке", PY + ["stand.py", "--verify-operations", "--no-integrations"]),
    ("Режим эксперимента", PY + ["stand.py", "--verify-experiment"]),
    ("Роль, RLS и восстановление копии", PY + ["stand.py", "--ops-check"]),
    ("Compose base/overlay, синтетические настройки без контейнеров", PY + ["deploy/verify_compose_config.py"]),
    ("Реальный локальный HTTP: bounded sample, права и отсутствие побочных записей", PY + ["verify_stage8_http_load.py"]),
]


HERE = Path(__file__).resolve().parent
if os.name == "nt":
    STEPS.insert(4, ("Штатные Start-Demo.cmd и Start.cmd: synthetic, без внешних запросов",
                     PY + ["verify_manual_start.py", "--synthetic"]))


def now():
    return datetime.now(timezone.utc).isoformat()


def plan_identity():
    # Normalise only the executable path; command labels and all static arguments
    # remain part of the plan. Partial runs can be compared without a path leak.
    plan = [(name, [Path(command[0]).name, *command[1:]]) for name, command in STEPS]
    encoded = json.dumps(plan, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def source_identity(env):
    """Fingerprint source and tests, not runtime data, secrets, or generated dist.

    The release checkpoint separately covers all intended changed-source and built
    files. This is identification, not a cryptographic signature of authorship.
    """
    repo = HERE.parent.resolve()
    try:
        head, names = candidate_paths(repo, env)
        digest = hashlib.sha256()
        for name in sorted(names):
            if not release_source_path(name):
                continue
            file = repo / name
            if file.is_symlink() or not file.resolve().is_relative_to(repo):
                raise RuntimeError("unexpected source link")
            contents = hashlib.sha256(file.read_bytes()).hexdigest() if file.is_file() else "deleted"
            digest.update((name + "\x00" + contents + "\n").encode("utf-8"))
        return {"head": head, "source_sha256": digest.hexdigest()}
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        return {"head": None, "source_sha256": None}


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--list", action="store_true", help="List the local checks; do not execute")
    parser.add_argument("--only", type=int, nargs="+", metavar="N",
                        help="Run selected 1-based checks; report is explicitly partial")
    args = parser.parse_args(argv)
    listed = list(enumerate(STEPS, 1))
    if args.list:
        for number, (name, _) in listed:
            print(f"{number:02d}  {name}")
        return 0
    if args.only and (len(set(args.only)) != len(args.only) or
                      not set(args.only) <= set(range(1, len(STEPS) + 1))):
        parser.error("--only needs distinct listed numbers")
    chosen = [(number, name, command) for number, (name, command) in listed
              if not args.only or number in args.only]
    environment = synthetic_environment(os.environ)
    # Reports contain only fixed labels, exit codes, duration and source identity;
    # no subprocess text, request body, provider metadata or key.
    folder = HERE / "results"
    folder.mkdir(exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = folder / ("release-gate-" + stamp + "-" + uuid4().hex[:8] + ".json")
    tmp = path.with_suffix(".json.tmp")
    report = {"schema": 1, "scope": "partial" if args.only else "full",
              "synthetic_only": True, "started_at_utc": now(), "complete": False,
              "source": source_identity(environment), "plan_sha256": plan_identity(),
              "total_plan_steps": len(STEPS), "steps": []}
    def save():
        tmp.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(path)
    save()
    for number, name, command in chosen:
        started = time.monotonic()
        try:
            done = subprocess.run(command, cwd=HERE, env=environment, capture_output=True,
                                  text=True, encoding="utf-8", errors="replace")
            code, error = done.returncode, None
            counts = test_counts(done.stdout + "\n" + done.stderr)
        except OSError as exc:
            code, error, counts = None, type(exc).__name__, {}
        seconds = time.monotonic() - started
        ok = code == 0
        report["steps"].append({"number": number, "name": name, "ok": ok,
                                "exit_code": code, "error_type": error,
                                "seconds": round(seconds, 3), "test_counts": counts})
        save()
        print(("PASS" if ok else "FAIL") + f"  {number:02d}  {name}  ({seconds:.0f} с)", flush=True)
        if not ok:
            print("  Повторить из part1: " + subprocess.list2cmdline(command) +
                  " (только синтетические данные; вывод не записан в отчёт).", flush=True)
    failed = [r for r in report["steps"] if not r["ok"]]
    report["complete"], report["finished_at_utc"] = True, now()
    # A moving working tree cannot establish one verified source identity.
    report["after_source"] = source_identity(environment)
    report["source_unchanged"] = (report["source"]["source_sha256"] is not None
                                  and report["source"] == report["after_source"])
    report["release_gate_pass"] = (not args.only and not failed and report["source_unchanged"])
    save()
    print(f"\nИтого: {len(chosen) - len(failed)} из {len(chosen)} проверок пройдено; "
          f"область: {report['scope']}. Отчёт: {path.name}", flush=True)
    if not report["source_unchanged"]:
        print("Источник изменился в ходе проверки или его fingerprint недоступен; не считать отчёт единым релизом.", flush=True)
    return 1 if failed or (not args.only and not report["source_unchanged"]) else 0


if __name__ == "__main__":
    raise SystemExit(main())
