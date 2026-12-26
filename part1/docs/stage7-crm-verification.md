# Этап 7 · единая CRM

[Полная продуктовая ревизия девяти разделов](stage7-product-review.md) · [ADR-0004](../../docs/adr/0004-crm-coherent-workflow.md).

## Как проверить владельцу

1. Остановить старый временный стенд (Ctrl+C). Запустить **part1/Start.cmd** для обычного веб-чата или **Start-Demo.cmd** для автономного FAQ/локального помощника. Войти demo с временным паролем текущего запуска. Админ по-прежнему начинает с редактора и может открыть рабочее пространство; сотрудник начинает с рабочих заявок.
2. «Бизнес-процесс»: открыть прямой редактор → «Проверка одного перехода», выбрать «В работе» и роль employee/admin. Убрать условное подтверждение: завершение не разрешено; включить только в *учебной* проверке, увидеть другой результат. Попробовать loss/reason/reopen. Результат не является командой действующей заявке. Изменить название этапа/черновик, сравнить сценарии и выпустить только после актуальной проверки; в другом окне изменение набора сценариев приводит к 409, черновик сохраняется, требуется явное обновление и повтор.
3. «Диалоги» → дождаться передачи разговора, взять сотрудником, открыть **точную** заявку и увидеть следующее решение, а не бессмысленный общий статус. Важны отдельные факты: подача гостем, ответственный, ожидающий переход, фактическая операция/решение, закрытие разговора. Рабочие действия отказ/закрытие/восстановление предъявляются только в подходящем состоянии и разрешённой роли. Выберите sport: ссылки и карточка соответствуют фактическому профилю; универсальный неподдерживаемый web adapter не выдумывается.
4. «Клиенты» → найти клиента → «История обращений» → «Открыть». Одна и та же разрешённая карточка из case API и directory, правильный профиль и закреплённая версия, без скрытого контакта/чужих заявок. Если две вкладки редактируют одного клиента, stale конфликт сохраняет пользовательский черновик и показывает текущую запись; загрузить её либо явно оставить свои правки, затем принять решение о сохранении.
5. «Сводка»: рабочие действия и области видимости, открытие той же очереди с реальным фильтром, historical stage titles группируются по pinned версиям. Closed/terminal обращения не прибавляются к действующему ожиданию, исторический receipt не оплата. Отдельные показатели room-night planning из этапа 6 остаются.
6. Проверить выбор профиля/организации, права employee и admin, настройки «Каналы», «Команда», уведомления и состояние ошибки/источника. Неуспешный переход tenant не превращает валидный сеанс в ложный login. UI не обещает реальной доставки только от настройки канала.
7. Номерной фонд, stage5 holiday preference и три языка остались. В production ключи, цены, source/реальные сообщения не проверялись заново; все пользовательские сценарии здесь синтетические.

## Согласованный жизненный цикл

Переписка / mode / владелец → отдельно case facts/consent → отдельно deal stage и результат операции. У кейса есть неизменяемая версия опубликованных правил, отдельная запись сотрудника не подменяет guest consent. Сервер проверяет роль, факты, stale revision, доказательство, незавершённые операции и причину перехода. Повторный просмотр истории из любого экрана направляет на тот же ID и фактический профиль, не создаёт новую заявку. Закрытый messenger thread и terminal deal не одно. Контекст клиента и связи разрешены только по существующим правилам доступа. Подробнее в продуктовой ревизии и ADR.

## Фактические проверки до общего прогона

- Процесс: actual restricted-role PostgreSQL verify_process_editor.py; read-only rehearsal произвольного этапа, required fields, role, pending/unresolved, disputed, reason, no changes; приватные/малформированный и unauthorized/foreign запросы отвергнуты. Stale publish и rollback отвергнуты, актуальная проверка пропускается, старый/new case закреплены за версиями. Одновременная mutation scenario and publish сериализована. 35/35 targeted graph/rehearsal TS; отдельная actual browser проверка draft сохраняет правки, внешний authorized update scenarios → 409, refresh/recheck → действительная publication.
- Клиенты: red test на отсутствующие pinned stage_title и profile; green 8/8 PostgreSQL customer suite, 11/11 contacts unit (включая mismatched returned profile guard). Actual browser same customer hotel+sport, открытие sport через history меняет workspace профиль с точным case ID, stale edit 409 сохраняет черновик/запрещает Save до explicit choice, сотрудник имеет доступ только к своей записи и contact hidden; RU/KY/EN, 390 px, no external.
- Оператор: temporary restricted-role PG verify_operator.py PASS: sport exact scope, masked private/request/stage before take, guest-token/foreign/other owner denied, claim/recover/overdue, synthetic web quote→accept→sales→aftercare cancellation→allowed lost, no real provider. 57 legacy pure + 6 new workbench tests.
- Сводка: 20/20 report/queue pure, real API+Chromium offline: hotel 2 waiting / 2 submitted sales / 1 review / 1 overdue, sport 1/0/0/0. Action drilldown query matches queue. В employee 4 unassigned visible, details=0 and review/late=0, journal denied; чужой tenant denied, pinned v2/v3 labels after rename, closed filter separate, revenue unknown, CSV same work label, RU/KY/EN, 320/390/768. Unicode whitespace CSV regression. Stage5 fixed holiday matrix 23/23 PASS на той же изолированной копии.
- В этом этапе никакие новые операции номерного фонда не добавляются; предыдущие тесты повторяются для отсутствия регрессий.

## Финальная сборка и полный регресс

| Проверка | Результат |
|---|---|
| Django + реальный PostgreSQL 18.7 | 1945/1945, exit 0, миграции и RLS проверены; новых миграций не требуется |
| Локальные stand Python unit tests | 315/315, exit 0 |
| Vitest | 294/294, 34 файла; 11 тестов contacts, 2 rehearsal rules, 6 workspace rules |
| TypeScript / Vite | Обычная и отдельная VITE_PRODUCTION=1 сборки успешны; нефатальное предупреждение общего chunk 502.70 kB |
| Actual Start-Demo.cmd и Start.cmd | Оба штатных запуска на оригинальном checkout, staff → реальная guest page, offline guide-only vs configured Gemini; без сообщений и внешних вызовов |
| Actual Start-Demo.cmd, расширенный путь | Реальный вход, rehearsal / stale publication, customer history / profile / explicit conflict retry; проверено в secret-free копии с отдельным PG |
| Actual Start.cmd, расширенный путь | Реальный вход, точные profile-aware links, operator claim/SLA/role и Summary; mock transport guard не зафиксировал ни одного model request |
| --verify-locale | 9 staff routes RU/KY/EN, guest greeting, сохранение authored data и unsent state, reload/cross-tab, 320/390/768, keyboard |
| Start-Demo.cmd --check и Start.cmd --check | Оба exit 0: смета, подтверждение суммы, альтернативы, подписанное уточнение, FAQ, 3 языка, 320–1392px |
| --verify-quote normal и offline | Оба exit 0: 29.12–02.01, Double, 4 взрослых, не блокирует свободный текст, no-package context, без брони и внешнего запроса |
| --verify-calendar | Exit 0: 7/14/30, conflict/atomic replacement, исходный TTL, audit, confirm/release, role/tenant, unknown, 3 языка, 320–1392px, предыдущая функциональность сохранена |
| --verify-summary | Exit 0 в normal mode с synthetic transport; точные drilldown, 2 профиля, role, pinned versions, CSV, partial cap branch (временный лимит 1 с двумя реальными synthetic records, восстановлен 300) |
| --verify-workspace-journey | Exit 0: кабинет admin/employee, failed switch сохраняет workspace, подтверждённый denial очищает protected view, config error/retry, no external, hotel/sport, 320/390/768/1366 |
| Исторический browser --verify | Exit 0 на финальном dist (2026-12-26 22:39 KG): CORE, C01–C04/D06, E03/E05/E06, E01/E04, AXON 0.77, P5 Telegram mock, P6 web chat mock. Проверены 155+ cases pagination, профиль/роль/tenant, publish/rollback/import, ownership, права, история, клавиатура, отправка mock, handoff, consent и aftercare. P5/P6 отдельно также exit 0. |

Новая кнопка-переходник в «Следующий шаг» теперь явно называется «К переходу: [этап]» (три языка), а не как реальное действие смены этапа. Историческая браузерная проверка дополнительно подтверждает: shortcut перемещает keyboard focus на реальный transition, не меняет этап, старый переход и подтверждение работают отдельно. Подсказки Telegram теперь прямо требуют отдельного явного Start.cmd --channels; обычный Start.cmd веб-чат-only. Ни одна из этих подсказок не выполняет команду автоматически. Проверен отдельный selector --verify-process, его browser context изолирован до общего Playwright.

Скриншоты синтетических сценариев: [репетиция перехода](../checks/stage7-process-rehearsal.png), [карточка клиента](../checks/stage7-customer-history.png), [оператор mobile](../checks/stage7-operator-mobile.png), [рабочий центр](../checks/axon-stage7-workspace-admin.png), [настройки каналов](../checks/axon-stage7-channel-config.png), [команда](../checks/axon-stage7-team.png), [mobile workspace](../checks/axon-stage7-workspace-mobile.png), [вход в demo](../checks/axon-stage7-login-demo.png). Отдельные детали: [аудит 9 разделов](stage7-crm-audit.md), [проверка редактора](process-editor-verification.md). Ни одна проверка не является живым тестом отеля. Финальный audit: git diff --check exit 0, Python AST, нет совпадений с паттернами API key в изменённых src/dist, core hashes after full test unchanged, прежние screenshots сохранились; HEAD и индекс остались неизменными. Snapshot проверяется восстановлением в отдельную папку.

## Что остаётся перед промышленной эксплуатацией

- P0: настоящий каталог/политики/авторизованный PMS и согласованная runtime архитектура; production auth, TLS/ingress, контейнеры и мониторинг; shared-zone согласование с напарником. No redeploy / no actual provider benchmark in this stage. Совместимая новая review-binding UI строже legacy клиентов, которые по-прежнему серверно проверяют актуальный draft/обязательные сценарии.
- P1: staging нагрузка, операционная работа персонала и реальный SLA/доставка, управление целостностью канала в нескольких админских вкладках, безопасное управление registry по утверждённому процессу (локальный UI не даёт runtime прав изменить реестр напрямую). Не путать configured и connected. Текущая GET-проверка конфигурации канала перед сохранением уменьшает риск stale edit, но не обеспечивает атомарный CAS. Доступ при 403 revalidate; periodic membership polling не добавлялось.
- P2: согласованный полевой научный эксперимент, UX/accessibility на настоящей выборке, измерения моделей отдельно по source; готовность локального regression не является production deployment.

Использованы существующие Graphify/ТЗ, native инструменты, Superpowers TDD/review/verification, ECC React/Django/security/verification и browser QA; никаких новых установок, выгрузки исходников или секретов, Work/Codex, коммитов/push/deploy.
