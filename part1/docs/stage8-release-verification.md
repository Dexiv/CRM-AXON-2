# Этап 8 · проверка локального релиз-кандидата AXON-2

**Режим:** исключительно локальный стенд с синтетическими данными. Не промышленное развертывание. Номерной фонд и workflow-семантика этапа 7 не расширяются. Базовая ветка aito, HEAD af3304333b2edb295eb3b2569293529473c3ab78. До начала проверена контрольная точка этапа 7: 326/326 путей совпали; новых пользовательских изменений не было.

## Что проверяем и почему

| Риск | Требуемый результат |
|---|---|
| Потерянные настройки/приветствие канала | Два администратора с одной версией: строго один mutation, другой 409, черновик не исчезает, повторное сохранение только после явного решения. Другой tenant/role/revision не подходит. Старый клиент без версии явно не обладает CAS гарантией. |
| Авторизация и приватность | Смешанный staff/guest principal отвергается; CSRF, роли, tenant scope, browser binding production-only, local compatibility, host/proxy/cookie flags, ограниченная частота записи, безопасные ошибки/логи. |
| Готовность и восстановление | Readiness не выдаёт owner/BYPASSRLS, неполные миграции или небезопасную политику за ready. Ошибка БД скрывает внутренности. Админ видит только ограниченные безопасные агрегаты; unknown worker и configured provider не означают delivery. Проверка restore под restricted runtime. |
| Ingress/deploy | Compose config, реальный nginx syntax/TLS/headers и rate limit, безопасный loopback-only smoke, если доступно. Не делать реальный deploy и не загружать весь стек автоматически. |
| Сохранение предыдущих этапов | Все 9 staff routes, RU/KY/EN, workflow разных профилей, 29.12.2026–02.01.2027 Double 4 и календарь, quote/consent/handoff/aftercare; оба actual entry scripts. |

## Единый безопасный gate

В папке part1, после обычной сборки и наличия локальных uv/Python/Playwright/Node dependencies:

    uv run --offline --no-project --python 3.12 --with-requirements ../requirements.txt --with playwright python -B check_all.py --list
    uv run --offline --no-project --python 3.12 --with-requirements ../requirements.txt --with playwright python -B check_all.py

--only N ... запускает выбранные шаги и всегда помечает отчёт как partial, а не PASS всего релиза. Скрипт удаляет sensitive env overrides из дочерних процессов, set UV_OFFLINE, снимает fingerprint code/input (без .env, generated artifacts, секретов). results/release-gate-*.json содержит только фиксированные имена проверок, exit code, время, source identity, полный/частичный статус; не сохраняет исходный вывод/токены/сообщения. release_gate_pass возможен только после всех шагов без ошибок и неизменного fingerprint. Исходный полный check_all регенерирует стандартные тестовые артефакты в checks/results/research; используйте отдельную копию, если хотите сохранить прежние результаты побайтно. Контрольные точки отделены от repo.

Фактический запуск штатных Windows команд без реального ключа и внешней модели:

    uv run --offline --no-project --python 3.12 --with-requirements ../requirements.txt --with playwright python -B verify_manual_start.py --synthetic

Скрипт делает временную same-device copy только необходимых исходников/готовых assets (без .env, .claude, private results и Git history), задаёт синтетический provider key в копии, блокирует внешний transport и Telegram, запускает настоящий Start-Demo.cmd и Start.cmd, Chromium проходит вход и «Диалоги» → «Открыть веб-чат сайта». Demo показывает справочник, ordinary показывает configured Gemini и поле сообщения; ни одно сообщение не отправляется. Для отдельной подтверждённой проверки существующей конфигурации есть старый флаг --confirm-existing-key; он не используется в автоматическом gate. Gate не вызывает живой Gemini.

## Приёмка пользователем

1. Остановить прежний локальный процесс Ctrl+C, запустить Start.cmd для обычного веб-чата или Start-Demo.cmd для автономного отчётливого учебного режима. Войти demo с временным паролем из консоли; на обычном сайте можно проверить synthetic вопрос вручную по собственному решению (этот отчёт не содержит нового live model turn).
2. «Каналы»: тестировать только синтетическую конфигурацию локального стенда, не включать реальные каналы. На двух вкладках одна правка сохранится, вторая даст stale конфликт; её draft остаётся. Выбрать актуальные значения или оставить свой черновик и только явно повторить сохранение. Несогласованность конфигурации и реальная доставка не равнозначны.
3. «Рабочий центр» → «Диалоги»/«Заявки»/«Клиенты»/«Сводка» и «Бизнес-процесс»: предыдущие exact переходы по профилю и версии сохраняются. Переключить sport, роль employee, язык и проверить отсутствие действий, для которых недостаточно полномочий.
4. Создание/изменение/удаление настоящих данных, живой PMS, реальные сообщения и запуск внешней инфраструктуры не входят в локальную приёмку.

## Фактические результаты

**62/62 проверочных шага PASS** (пять изолированных копий, синтетические данные). Подробный [машиночитаемый агрегат](stage8-release-gate.json): содержит только фиксированные названия, статусы, длительности, SHA256, числовые итоги; не содержит ответов реальной модели, токенов, телеметрии пользователя или сырых stdout/stderr. SHA256 отчёта: e235b5203e49cea54761f8ad1bebaef00a8fb5e67d591f3d9de0522209dae581. Отдельные частичные отчёты не выданы за один последовательный полный прогон. Объединение подтверждает все 62/62 пункта без пропусков или дублирования.

| Проверка | Фактический результат |
|---|---|
| Миграции, Django, PostgreSQL | 1966/1966, exit 0, полный core test, временный PostgreSQL 18.7; makemigrations --check/check/RLS. |
| Unit Python / TS | 330/330 локальных Python, 295/295 Vitest (34 files), TypeScript, обычный Vite и отдельный VITE_PRODUCTION=1 build — PASS. Восемь файлов ordinary dist идентичны побайтно при повторной сборке. Нефатальное предупреждение shared chunk 506.14 kB. |
| Полный исторический Chromium | Exit 0, 366.688 с: старые C01/С02/C03, D06, E01/E03–E06, publication/rollback, tenant+role, pinned versions, 155+ cursor, передачи, Telegram и guest mock, aftercare. |
| Стандартный вход и режимы | Реальные Windows Start.cmd и Start-Demo.cmd через synthetic secret-free execution и Chromium, без model transport; locale 9 страниц и гостевой чат 3 языка, 320/390/768; роль/профиль/рабочий центр, редактор процесса, клиенты, Сводка, оператор, experiment mode — PASS. |
| Сохранение предыдущих этапов | 29.12–02.01, Double, 4 взрослых, no-package normal/offline; календарь, атомарная замена/TTL/конфликты, номероночи, handoff и ограничения ролей, offline FAQ, consent и aftercare — PASS. |
| Настройки и расширенная миграция | Две одновременные записи config и greeting на реальной PG: ровно 200 + 409 и один Audit, no-op/ABA/role/tenant/profile/rollback, 0024→0025→0024→0025 на заполненной базе с history и RLS, проверка restored trigger; реальный Chromium сохраняет draft и требует explicit keep/load. [Отчёт CAS](channel-config-cas.md), [скриншот](../checks/stage8-channel-config-conflict.png). |
| HTTP security | Воспроизведённые RED→GREEN mixed-principal, copied keyed token, quota и CSRF: production runtime, TLS cookie HttpOnly/Secure/Lax 12h, host/Origin/cross-tenant/employee/guest denial, browser strict quote/accept/cancel, reload, RU/KY/EN, generic 429/503 и categorical access/security logs. Старая local bearer-семантика сохранена, production требует browser keyed opening. |
| Operational readiness | Реальная PG: 40 миграций; missing nonleaf, SELECT revoke, RLS disabled, BYPASSRLS, assumable role, lock → 503; при lock (~0.813 с) liveness остаётся. Admin snapshot ~15 ms; bounded diagnostics (500 queue, 100 channels, 200 audit rows, ограниченный SQL budget), no writes; employee/guest/foreign scope denied; normal/offline Summary и точный duplicate после synthetic 429 не вызвали вторую отправку. [Runbook](operations-runbook.md). |
| Restore | Восстановлены 35 таблиц app/auth/Django; реальный dump 252445 bytes, 0.25 с dump и 3.50 с restore в disposable PG, полное совпадение содержимого, версий, политик и trigger-семантики; восстановленный runtime не может открыть terminal sent/cancelled. |
| Ingress | Docker daemon запущен штатно; только официальный nginx:1.28-alpine pinned digest, 25.95 MB compressed, Compose base/overlay config, nginx -t, реальный локальный TLS→production Django→restricted PostgreSQL, HS/Host/SNI/CSRF/secure cookies, static/headers, health, rate limit 429, oversized 413, no raw query в обычном access/rate-limit log. Тестовые контейнеры удалены, public TLS и полный image build не выполнялись. [Подробности deployment](../deploy/stage8-deployment-verification.md). |
| Bounded local load | 48/48 HTTP 200, 0 unexpected errors, 4 конкурентных клиента, 12 synthetic case seeds, median 299.77 ms / p95 472.19 ms / max 536.21 ms / wall 3.957s, 3 отдельные ожидаемые role/tenant refusals, никаких read-side case/hold/submission writes. Это отдельный локальный WSGI loopback sample, не throughput/SLA реального production. В финальном gate #62 также PASS. |

### Проверка тестового ограничения без ослабления продукта

На первом полном browser #06 старый тест попытался создать 150+5 synthetic openings за минуту с одного IP; новый защищённый budget 120/60 сработал HTTP 429, прежняя setup-функция получила KeyError case_id. Это не ошибка обычного сценария. Исправлена только тестовая подготовка в part1/verify.py: лишь при LOCAL+FIXTURES на loopback узко повышается guest_open fixture bucket, все 155 POST проверяют HTTP200, guard остаётся включён, затем восстанавливается policy и очищается только временный fixture key. Dedicated 429 tests отдельно PASS. Повтор #06 прошёл на SHA256 19ad05a51fc0f3c2fc9a346777586baf99a400770110f8b6b3bada5ed98a456e; остальные 61 шаг на frozen source 9b9ea80a88a9edfad29bb8b49a4b63ba6b41dd72cd441173326b79cb247842b0. Сравнение source paths установило ровно одну разницу — этот test verifier; runtime/product, dist, все другие selectors и план 58b9f2ef296c7173a922ab9d88c3fadba048414e6a7995e9606369a4b35ba002 неизменны. Никакого ослабления production limit или переходов заявок.

### Граница публикации кода

Публикуются только принятые source/test/docs, готовая сборка и проверенные синтетические исследования/скриншоты; прежние два подробных live Gemini probe JSON, ключи, .env, local runtime/backup/trace и .claude остаются локальными. У шаблона deploy/.env.example все credential values пустые. Независимый audit text source/research/dist и PNG metadata/visual не нашёл реальных ключей, private PII или raw telemetry; обнаружены только преднамеренные synthetic fixture strings и публичные контакты отеля. Нет повторных живых запросов к модели. Существующие косметические blank EOF/Markdown hard-break от прошлых стадий не переписывают проверенные байты ради форматирования; функциональные проверки и контроль версий выполняются независимо. Контрольная точка перед публикацией восстанавливается в отдельную новую папку, исходный checkout не сбрасывается.

## Реальные prerequisites до production

- P0: согласованные реальные PMS/каталог/политики источника, права и настоящий production identity/provisioning, общие контракты с напарником, полный Compose app/db/worker image build и контейнерный smoke, валидный сертификат реального домена, изолированная инфраструктура.
- P1: реальная нагрузка, распределённый rate limit/provider budget и доверенные proxy; severe nginx error log может содержать request line, нужен защищённый/редактируемый log collector, внешние workers/мониторинг и SLA, обслуживаемые backup encryption/off-site restore, training операторов, concurrency beyond single-process simulation.
- P2: независимая полевая оценка и genuine model benchmarks с прозрачной выборкой, а не синтетические обещания.

[ADR-0005](../../docs/adr/0005-local-release-boundaries.md) · [Проверка этапа 7](stage7-crm-verification.md).
