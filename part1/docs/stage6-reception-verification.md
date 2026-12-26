# Этап 6 · рабочее место администратора

## Что стало доступно

Вместо отдельных дублирующих приложений расширены существующие экраны CRM.

- **Номерной фонд:** поиск одного свободного номера остался; календарь 7/14/30 ночей показывает план по дням. Администратор видит учебные физические единицы, историю и действия, сотрудник — только агрегаты. Отмена/истечение не считаются активным блоком. Зарегистрированная опция или подтверждённый локальный резерв не являются реальной бронью. Неизвестный источник не превращается в нулевую загрузку.
- **Перенос:** старые и новые данные раздельно. Система повторно проверяет вместимость, актуальность исходного резерва и свободную физическую комнату на весь новый срок. При конфликте остаётся исходный резерв и введённые новые значения. Успех — атомарно закрытая старая запись и связанная замена с журналом. Повтор UUID не плодит запись, срок held не продлевается, истёкшая/отменённая запись не возрождается. Это операции учебного локального журнала, не внешняя запись PMS.
- **Диалоги/карточка:** журнал событий раньше уже существовал; добавлен структурированный контекст передачи: введённые факты, последний запрос, предпочтение «без пакета», причина и достоверность доказательств, время снимка и связь с перепиской. Снимок может устареть или быть заменён позднейшим сообщением. Сотрудник рассматривает факты и выбирает действие сам.
- **Сводка:** отдельные room-nights — gross, in-service, free, held, confirmed. Плановая доля подтверждённых и заблокированных ночей отличается от фактического проживания; выручка и actual occupancy неизвестны. Один календарный снимок, 1–30 ночей.

[ADR-0003](../../docs/adr/0003-local-reception-workspace.md) · [Контракт журнала](Inventory-ledger.md) · [Этап 5 — условия пакета и вместимость](stage5-package-verification.md) · [Номероночи: методика](room-night-planning.md).

## Быстрая приёмка владельцем

1. Остановить прежний временный стенд (Ctrl+C). Запустить part1/Start.cmd, войти как admin demo с текущим паролем из консоли. Открыть «Номерной фонд» → «Календарь номерного фонда». Выбрать 7/14/30 ночей; переключить дневной список/таблицу. Сотрудник не должен видеть физические идентификаторы или действия переноса.
2. В учебном фонде найти свободный Comfort на будущую ночь, удержать на 15 минут. В журнале «Перенести резерв», выбрать новый совместимый срок, проверить исходный и новый интервал, подтвердить. При конфликте исходное удержание остаётся. Показать связанные записи и историю.
3. Открыть «Сводка» → «Номероночи: планирование», период сегодня–через 7 ночей. До изменений: 42 gross, 35 in-service (7 исключено), 31 free, 4 confirmed, 0 held. Это не настоящая загрузка/выручка Nomad Camp. После удержания и переноса числа обновляются при проверке.
4. В обычном Start.cmd открыть «Диалоги» → гостевой веб-чат. Гость уточняет даты, число человек, категорию и «без пакета», затем просит сотрудника. Открыть ожидающий диалог и контекст передачи, взять диалог; проверить исходное намерение, ограничения, источник и время, перейти к переписке. Только явное решение сотрудника может использовать данные в своей записи, не подменяя гостевое согласие.
5. Start-Demo.cmd — автономный FAQ и локальный помощник; те же календарь/сводка персоналу. Свободные ответы внешней Gemini отключены. В stage6 проверки используют синтетические данные и транспорт; новых запросов к модели нет.

## Метод и измерения

Три раздельных уровня: **физические комнаты**, **ночь проживания [заезд, выезд)**, **состояние блока в момент чтения**. Необслуживаемые комнаты исключаются из знаменателя. Суммарные held/confirmed — disjoint partition доступного фонда; free = supply − held − confirmed. Если supply=0, ratio = null, не 0%. Если источник неполон/противоречив/вне покрытия, ответ unknown. Реальный PMS снапшот остаётся только read-only для существующей проверки наличия, не доказывает полный календарь и оплату. [Eurostat определение occupancy](https://ec.europa.eu/eurostat/statistics-explained/index.php?title=Glossary%3ANet_occupancy_rate) использует фактически занятые комнаты; здесь таких данных нет.

## Проверки до финальной сборки

- 35/35 целевых PostgreSQL тестов включая 8 новых calendar/replacement (8/8 повторно). Два независимых DB-соединения; одинаковые retries идемпотентны; конкуренция на target — один успех, проигравший сохраняет старый резерв. Прямые cross-tenant/self-link/изменение immutable original полей отвергаются. Restricted-role HTTP verify_inventory.py PASS: admin/employee/guest/cross-tenant, CSRF, calendar, original replay, audit.
- Миграция 0024 добавляет связи замены и DB guards; readiness требует эту схему. 5/5 health probes PASS. 5/5 static nginx policy PASS: bounded calendar и room-nights в существующей report bucket.
- Independent upgrade QA actual PG18.7: миграция 0023 с заполненными held+confirmed, переход 0024 сохраняет 11 исходных полей/статусы/tenant, новые поля null; restricted runtime создаёт связанную замену без продления TTL. PG dump/restore сохраняет все три записи и связь; без session tenant=0, чужой tenant=0, правильный=3; findings 0. Только изолированная БД.
- Playwright / fresh PostgreSQL 18.7: --verify-room-nights normal и --no-integrations PASS. Baseline 42/35/7/31/0/4, hold→confirm→reschedule→cancel, точные per-day counts, даты при RU/KY/EN, 320/390/768, guest denied, вне покрытия и другой tenant без источника unknown. Нет внешних API.
- 20/20 bounded local reads, 4 readers vs 6 transactional reschedules, согласованные снимки; median 5.46 ms, p95 77.40 ms, wall 0.211 s. TTL+16 минут делает held free; cancel restores. Небольшой локальный стресс-тест, не промышленная пропускная способность.
- Restricted-role verify_handoff_context.py PASS: guest/чужой tenant/другой сотрудник denied, два кейса одного диалога изолированы, ожидание не даёт direct POST, взятие диалога даёт разрешённому сотруднику контекст, fresh→stale, предпочтение сохраняется; admin non-owner POST denied, staff record после явного действия идемпотентен, принятая гостевая заявка не дублируется. Нет согласия гостя, брони или изменения его полей.

## Конечный прогон

- Обычная финальная сборка TypeScript/Vite в исходном part1/dist и отдельная VITE_PRODUCTION=1 сборка PASS. 32 файла / 282 Vitest PASS; 309/309 Python unit стенда. Предупреждение Vite shared chunk 502.08 kB (gzip 148.03 kB) известно, не ошибка сборки.
- В отдельной безопасной копии реально запущены Start-Demo.cmd и Start.cmd через Windows entry, браузер вошёл с временным паролем и открыл реальные экраны. В Start-Demo полный calendar lifecycle PASS: 7/14/30, отказ 409 сохраняет исходное и форму, успешная замена с прежним expiry, links/audit, confirm/release, no-source, employee aggregate, RU/KY/EN, клавиатура, 320–1392px. Исправлены найденные дефекты фокуса модалки и 320px overflow, повторный тест без ослабления проверок PASS.
- В Start.cmd actual staff calendar 6 учебных unit rows, 7 ночей; обе точки входа дают настоящую локальную сводку 35 supply/4 confirmed и unknown occupancy/revenue. Actual handoff: ожидающий диалог закрыт для не назначенного сотрудника; после явного взятия виден контекст, clipboard или ручной fallback, явное применение в черновик, до отправки нет staff snapshot, запись существующего кейса после подтверждения, источник «Веб-чат» и отсутствие согласия гостя, KY/EN/RU, переход к карточке/истории и 390px. Fake adapter sentinel отсутствует: внешнего вызова нет.
- Обе финальные Stage5 browser проверки --verify-quote (normal и offline) PASS: точный период 29.12.2026–02.01.2027, 4 Double, без детей, сохранение исходных фактов и room-only, no booking, 320–768px. Независимый прежний --verify-availability PASS на свежей Stage6 сборке. Финальная --verify-room-nights PASS с последним строгим контрактом даты/ratio, весь lifecycle.
- Ops-check на secret-free temp PG PASS: PostgreSQL 18.7, owner refused, 24 tenant scoped RLS, 9 append-only, clean restore counts/version digests/policies equal; 4.0 с. Отдельная заполненная migration/restore цепь проверена выше.
- Снимки из синтетических сценариев: [admin calendar](../checks/nomad-calendar-stage6-admin.png), [employee calendar](../checks/nomad-calendar-stage6-employee.png), [mobile calendar list](../checks/nomad-calendar-stage6-mobile-list.png), [room-night summary](../checks/stage6-room-nights.png), [handoff in case](../checks/stage6-handoff-mobile.png).
- Полный Django/PostgreSQL на frozen backend: **1944/1944 PASS** (523.421s), no schema drift, migration 0024, RLS и clean test DB shutdown.
- Оба штатных интерактивных запуска отдельно в исходном проекте: PASS, обычный видит существующую конфигурацию Gemini, автономный offline; ни одного отправленного сообщения/вызова модели. В браузере проверена фактическая навигация через авторизацию и «Диалоги» на веб-чат.
- Обе команды Start-Demo.cmd --check и Start.cmd --check PASS на финальном бандле. Старый тестовый locator Room inventory без exact теперь находил и добавленный Room inventory calendar; уточнено точное имя прежнего заголовка (и KY), сохранены все прежние assertions. Повтор обеих команд PASS. Глобальная локаль/9 staff routes/focus/draft/reload/cross-tab и 320/390/768 --verify-locale PASS.
- 85 Python AST, статическая проверка client source/dist: Google key/Bearer shapes, backend key names, console.log — 0 совпадений в проверенной области. 10 прежних скриншотов stage5 неизменны SHA256, все локальные ссылки разрешаются, diff whitespace PASS с учётом CRLF, .env.stand не отслеживается, staged пуст. Compose config base и read-only overlay из отдельной временной папки только с synthetic variables PASS; Docker daemon недоступен, nginx -t / фактический TLS/429/контейнеры не проверены.
- Полный исторический Chromium stand.py --verify завершён exit 0: p5 Telegram только fake, прежний p6 web consent/accept/takeover/reload, old queue 155 cases, ролевая изоляция, редактор/версионирование, delivery, history, keyboard/responsive. Все проверки завершены; тестовые процессы остановлены.

## P0/P1/P2 перед production

- **P0:** реальный авторизованный источник полного календаря, правила тарифов, PMS lifecycle/права. Локальный read-only контракт, неизвестные источники, tenant isolation и конфликты проверены; никаких реальных операций.
- **P0:** роли production, ingress/TLS, миграции и резервные копии, согласование общей границы с напарником. Реальный Docker/HTTPS/доступ к PMS не проверен. Web handoff не равнозначен согласию гостя.
- **P1:** оповещения, журнал и метрики с реальными retention/доступом, provider budget, worker monitoring, проверка длительной нагрузки и персонала; временная PostgreSQL и synthetic local stress не заменяют staging/production.
- **P2:** согласованный эксперимент в ВКР, полевой аудит доступности и языков, реальные occupancy/revenue только после источника фактических заездов и платежей, локальное обновление Graphify без внешней передачи.

## Проектные знания и навыки

UX-ориентиры: [Mews Timeline](https://help.mews.com/s/article/The-Timeline-An-overview) и [фильтры](https://help.mews.com/s/article/Configuring-the-Timeline-view), [WCAG reflow](https://www.w3.org/WAI/WCAG22/Understanding/reflow), [G206 linear alternative](https://www.w3.org/WAI/WCAG21/Techniques/general/G206). Собственная реализация, не копия интерфейса; мутация только явной формой, не drag-and-drop.

Применены read-only выборки старого Graphify (узлы Turn.handoff→event/message, views.cases→member/accessible) и ТЗ части 1/план каналов/контракты АИ-10, АИ-13, К-4.2. Старый граф не содержит нового ledger и не выдаётся за актуальное состояние. Superpowers systematic-debugging, test-driven-development, verification-before-completion, ECC verification-loop, django-security, postgres-patterns, react-patterns, a11y/browser-qa, ADR. Новых плагинов не скачивали; родные CLI Django/PG, Vitest/Vite, Playwright/Chromium, native Dot без отдельных Work/Codex задач. Без внешней передачи исходников, ключей и заметок, коммитов/push/deploy.
