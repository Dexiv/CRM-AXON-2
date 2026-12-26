# AXON · Часть 1. Развёртывание на сервере

Редакция 26.12.2026 (этап 8). Основание — блок 4.1 основного ТЗ: Docker Compose, PostgreSQL 18, сервер приложения, воркер каналов, воркер доставки, nginx с HTTPS, секреты через окружение и их проверка при старте.

> **Статус проверки этапа 8.** Docker Desktop 28.5.1 и Compose 2.40.0. На синтетических данных прошли dummy Compose, реальное `nginx -t` и loopback HTTPS (`verify_edge_local.py`), а также HTTPS → nginx → настоящее Django с production-настройками и отдельной PostgreSQL 18.7 (`verify_proxy_app.py`). Использован только официальный nginx 1.28 Alpine linux/amd64 с digest `sha256:0dcc88822d45581e65ae329f8be769762bf628d3b2bb7d2a077d4aa5c98b30e3` (25 950 947 байт слоёв по OCI-манифесту). Все тестовые контейнеры удалены; сертификаты и данные временные. **Полная сборка app/proxy и запуск всего Compose, внешний домен и публичный сертификат, реальная модель, коммерческая нагрузка и внешние каналы не проверялись.** Образы Node/Python/PostgreSQL не загружались. Перед запуском у реального оператора нужен отдельный staging. См. [доказательства и точные команды](stage8-deployment-verification.md).

> **Экран входа.** Логин вводится вручную; в учебной сборке есть подсказки с демонстрационными записями. В production-сборке (`VITE_PRODUCTION=1`) эта справка скрыта. Справочник демонстрационного кейса Nomad Camp включается сервером только для гостиничного профиля локального стенда, а не для чужих организаций или рабочего отеля. Эти изменения не заменяют проверку контейнеров и реальных каналов перед развёртыванием.

### Проверка наличия и контроль готовности

По умолчанию готовой внешней выгрузки нет: гостиничные вопросы о наличии получают неизвестный результат, а тестовые комнаты не загружаются. [Опциональный read-only источник](../docs/availability-integration.md) принимает только свежий полный файл конкретной организации. HTTP-поиск ничего не обещает и не вызывает бронь у поставщика. Готовность контейнера проверяет доступность базы, безопасную runtime-роль и полный набор миграций текущей сборки (включая `0025_channel_config_revision`) через внутренний `/_health/ready`; конфигурация nginx не выдаёт эту пробу в Интернет. Проверить на отдельной базе, не подставляя производственные ключи: `uv run --no-project --python 3.12 --with-requirements ../requirements.txt python -B verify_snapshot_deployment.py` из `part1/`. Это тест приложения и настроек, не проверка боевого nginx/TLS или подключения реального отеля.

## 1. Состав

| Файл | Назначение |
|---|---|
| `docker-compose.yml` | Сервисы `db`, `migrate`, `app`, `recovery`, `proxy`; по профилю `channels` — `channel-worker`, `delivery-worker` |
| `Dockerfile` | Три стадии: `ui` (сборка React через `npm ci && npm run build`), `app` (Python 3.12, зависимости `requirements.txt` и gunicorn), `proxy` (nginx и собранные `assets`) |
| `Dockerfile.dockerignore` | Исключает `node_modules`, `.env`, результаты и документы из контекста сборки |
| `entrypoint.sh` | Роли образа и проверка обязательных секретов для каждой роли |
| `prod_settings.py` | Настройки AXON, плюс маршруты части 1, заголовок прокси и проверка окружения при старте |
| `prod_urls.py` | Маршруты `lab_urls.py` и служебные методы AXON (диагностика, источники, доставки и их сверка) |
| `provision_runtime.py` | После миграций: роль `axon_runtime`, права из `tools/local.py:PERMISSIONS`, отчёт RLS (`ops.report`), проверка роли (`ops.check_runtime`) |
| `bootstrap_org.py` | Первая организация, администратор, профили hotel и sport с воронкой `pipeline.json`, как в `stand.py:prepare` |
| `nginx/axon.conf.template` | HTTPS, канонический Host/SNI, заголовки безопасности, лимиты, access log без query string, request ID |
| `compose.acme-webroot.yml` | Опциональный read-only HTTP-01 webroot оператора |
| `verify_compose_config.py`, `verify_edge_local.py`, `verify_proxy_app.py` | Изолированные проверки с dummy-данными, без реального деплоя |
| `.env.example` | Обязательные и необязательные переменные без значений |
| `channels.env.example` | Ключи каналов. Настоящий файл — `.env.channels`, его не отслеживает git (правило `.env.*`) |

## 2. Как устроено

```text
Интернет ──443──► proxy (nginx, TLS) ──► app:8000 (gunicorn, axon.wsgi) ──► db:5432 (PostgreSQL 18)
                     │  /part1/assets/ из образа                      ▲
                     └─ /hooks/… с лимитом            channel-worker ─┤ (роль axon_runtime)
                                                     delivery-worker ─┤
                                                            recovery ─┘
migrate (однократно, роль axon_owner): migrate → роль axon_runtime → права → отчёт RLS
```

- **Две роли базы.** `axon_owner` создаёт таблицы. Он суперпользователь кластера и владелец таблиц, его пароль получают только `db` и `migrate` (и отдельно вызываемые команды владельца). Модельные и канальные ключи не передаются миграциям и recovery. `axon_runtime` используют приложение и воркеры: без `SUPERUSER` и `BYPASSRLS`, не владелец. Так соблюдается условие изоляции из основного ТЗ, раздел 2.4. Под владельцем RLS не действует, потому что таблицы используют ENABLE без FORCE (`results/ops-report.json`).
- **Сети.** Только proxy публикует порты. Proxy и app общаются по edge; база, migrate, app и воркеры — по data (internal). Канальные воркеры дополнительно подключены к egress для явно настроенных исходящих API. Proxy не находится в сети базы, app не публикует порт 8000 на хост. Прямой публичный доступ к app запрещён, иначе доверие к прокси-заголовкам опасно.
- **Воркеры.** Команды AXON выполняют один ограниченный пакет и завершаются (`channel_worker`: «One bounded batch. Run repeatedly under a supervisor»; `recover_pending`: «Schedule every 1–2 seconds per organization»). `entrypoint.sh` повторяет их в цикле с паузой `AXON_WORKER_INTERVAL` (по умолчанию 1 с), после ошибки ждёт 5 с; после пяти последовательных неуспешных пакетов процесс завершается явным отказом для перезапуска supervisor. При TERM завершает дочерний пакет. Запущенный процесс не доказывает успешную доставку; независимый worker может быть ненаблюдаемым из web-процесса. Воркер доставки — тот же `channel_worker` с флагом `--send`. Отдельного режима «только доставка» в AXON нет, поэтому воркер доставки тоже обрабатывает входящие. Одновременная работа двух воркеров безопасна: каждый шаг берёт блокировку строки канала (`select_for_update` в `process_one` и `deliver_one`).
- **Один канал на пару воркеров.** Команда принимает одну организацию и один канал. Для второго канала нужно продублировать сервисы `channel-worker` и `delivery-worker` с другим `AXON_WORKER_CHANNEL`.
- **Что не публикуется.** `prod_urls.py` не подключает из `axon.urls` страницы `studio/`, `builder/`, `editor/` и штатный `views.profile`. Они публикуют профиль без проверки обязательных сценариев (`lab_urls.guard_publication`). Если подключить их, эту проверку можно было бы обойти.

## 3. Проверка обязательных секретов при старте

Проверка идёт в три слоя. Любой из них останавливает запуск с понятным сообщением.

| Слой | Что проверяется | Где |
|---|---|---|
| Compose | `AXON_DOMAIN`, `AXON_SECRET_KEY`, `AXON_OWNER_PASSWORD`, `AXON_RUNTIME_PASSWORD`, `AXON_ORG_SLUG` не пусты. Иначе `docker compose` не стартует: `required variable … is missing a value` | `${NAME:?…}` в `docker-compose.yml` |
| Django | `AXON_SECRET_KEY` явно задан и не короче 50 символов, содержит не менее пяти различных символов и не начинается с django-insecure-. `AXON_LOCAL`, `AXON_FIXTURES`, `AXON_SIMULATOR` не включены: при `AXON_LOCAL=1` AXON отключает защищённые cookie и перенаправление на HTTPS и разрешает фикстуры. `AXON_HOSTS` содержит только точные имена/IP без wildcard, схемы и порта; CSRF origins — точные HTTPS origins разрешённых хостов; `AXON_PASSWORD` задан. Иначе `ImproperlyConfigured` | `prod_settings.py:_require_production_environment` |
| Роль контейнера | Общие: `AXON_SECRET_KEY`, `AXON_HOSTS`, `AXON_DB`, `AXON_HOST`, `AXON_USER`, `AXON_PASSWORD`; `AXON_USER` не совпадает с владельцем. `web`, воркеры и `recovery`: роль базы не суперпользователь, без `BYPASSRLS`, не владелец таблиц (`ops.check_runtime`). `channel-worker`: задан `AXON_CHANNEL_<id>_SECRET`. `delivery-worker`: заданы `AXON_CHANNEL_<id>_TOKEN` и `AXON_CHANNEL_<id>_ALLOW_SEND=1`. `migrate`: отчёт RLS без находок | `entrypoint.sh`, `provision_runtime.py` |

### HTTP, доступ и ограничения

- HTTPS-прокси отклоняет неизвестный Host/SNI, направляет HTTP только на канонический домен, перезаписывает `Host`, `X-Forwarded-Proto`, `X-Real-IP`, `X-Forwarded-For`; чужие `Forwarded`/forwarded-host/port удаляются. Приложение доверяет только приватному Compose-прокси. Gunicorn не публикуется.
- HSTS, CSP, nosniff, frame denial, referrer и permissions policy действуют на статике и ошибках HTTPS. Гостевой чат открывается отдельной страницей своего origin, не внешним iframe. Статические хешированные файлы immutable; приватные API и CSRF/session responses не должны кэшироваться общим прокси. Стандартный access log nginx/gunicorn не пишет query string, nginx создаёт request ID. Тяжёлые ошибки прокси всё ещё могут включать исходную строку запроса: ограничьте доступ, редактируйте чувствительные данные перед внешней отправкой; абсолютная PII-free гарантия не заявляется.
- Сессия сотрудника — Secure, HttpOnly, SameSite=Lax и 12 часов без скользящего продления. CSRF cookie HttpOnly; браузер получает маскированный CSRF из `/api/csrf`. Production-гость открывает чат с 64-hex `opening_key` и CSRF своего браузера. Скопированный bearer без соответствующего браузера и старый unkeyed API недопустимы: клиент открывает новый ключевой диалог. Явно сохранённый черновик доступен не более 7 дней; исходный ключ — не более 24 часов. Локальный исторический стенд поддерживает старый тестовый API.
- Nginx — основной ограничитель по источнику; GET polling не расходует отдельный bucket записей. Приложение имеет дополнительный ограниченный process-local throttle, не распределённый rate limiter: 429 с Retry-After 60; при проблеме локального limiter/cache общий 503. Подберите лимиты по реальному трафику в staging, а не по loopback-эксперименту.
- Миграции и recovery не получают модельные/канальные секреты. Production Compose допускает явную прямую конфигурацию AXON (`AXON_OPENAI_*`); локальный экспериментальный адаптер Gemini/OpenRouter из Start.cmd этим Compose не включается. По умолчанию модель выключена.

## 4. Порядок развёртывания

Команды выполняются из корня репозитория (`CRM-AXON-2`) на сервере с Docker Engine и плагином Compose v2.

1. **DNS и сертификат.** A-запись домена указывает на сервер. Сертификат Let's Encrypt удобно получить до первого запуска, пока порт 80 свободен:

   ```bash
   sudo certbot certonly --standalone -d crm.example.ru
   sudo mkdir -p part1/deploy/certs
   sudo cp /etc/letsencrypt/live/crm.example.ru/fullchain.pem part1/deploy/certs/
   sudo cp /etc/letsencrypt/live/crm.example.ru/privkey.pem part1/deploy/certs/
   ```

   Продление сертификата и безопасное повторное копирование/перезагрузка nginx настраиваются отдельно оператором. Для HTTP-01 webroot выберите уже существующий каталог, задайте абсолютный путь `AXON_ACME_WEBROOT` и подключите второй файл `-f part1/deploy/compose.acme-webroot.yml`. Nginx читает каталог в `/var/www/certbot` без доступа к аккаунту certbot и без права записи. Сертификат и ключ поставляются в заранее созданном `part1/deploy/certs` (read-only mount; отсутствующий путь не создаётся молча). После обновления сначала выполните `nginx -t` в контейнере proxy, затем `nginx -s reload` только при успешной проверке. Внешний сертификат в этом проектном тесте не получен.

2. **Секреты.**

   ```bash
   cp part1/deploy/.env.example part1/deploy/.env
   python3 -c "import secrets; print(secrets.token_urlsafe(64))"   # для AXON_SECRET_KEY и паролей
   ```

   Заполните `AXON_DOMAIN` (точное публичное DNS-имя без URL, порта и wildcard), `AXON_SECRET_KEY`, `AXON_OWNER_PASSWORD`, `AXON_RUNTIME_PASSWORD`, `AXON_ORG_SLUG`, а для первого запуска также `AXON_ORG_NAME`, `AXON_BOOTSTRAP_ADMIN`, `AXON_BOOTSTRAP_ADMIN_PASSWORD`. Ограничьте доступ к файлу: `chmod 600 part1/deploy/.env`. Для проверки структуры Compose используйте `config --quiet` вместе с явным `--env-file`; развёрнутую конфигурацию с секретами не печатайте в журнал. Автотест использует только временные dummy values.

3. **Сборка и миграции.**

   ```bash
   docker compose --env-file part1/deploy/.env -f part1/deploy/docker-compose.yml build
   docker compose --env-file part1/deploy/.env -f part1/deploy/docker-compose.yml up -d db
   docker compose --env-file part1/deploy/.env -f part1/deploy/docker-compose.yml run --rm migrate
   ```

   Ожидаемая последняя строка: `axon_runtime ready; RLS and a policy on all ... checked tenant tables`; число зависит от миграций.

4. **Первая организация** (один раз):

   ```bash
   docker compose --env-file part1/deploy/.env -f part1/deploy/docker-compose.yml run --rm migrate bootstrap
   ```

   После этого удалите `AXON_BOOTSTRAP_ADMIN_PASSWORD` из `.env`. Страница «Команда» проверяет изменение и показывает команду, а применяет её оператор под ролью владельца (см. шаг 7). Пароли не вводятся в веб-интерфейсе.

5. **Запуск.**

   ```bash
   docker compose --env-file part1/deploy/.env -f part1/deploy/docker-compose.yml up -d
   docker compose --env-file part1/deploy/.env -f part1/deploy/docker-compose.yml ps
   ```

   Откройте `https://<домен>/`, произойдёт перенаправление на `/part1/`.

6. **Каналы** (после подключения канала администратором во вкладке «Каналы»):
   - скопируйте `channels.env.example` в `.env.channels` и задайте ключи для идентификатора канала;
   - укажите `AXON_WORKER_CHANNEL` в `.env`;
   - если нужен список разрешённых аккаунтов, задайте `AXON_ACCOUNTS_<org>`. Без режима фикстур AXON отклоняет аккаунт, которого нет в списке. Задать его нужно **до** подключения;
   - перезапустите и включите воркеры:

   ```bash
   docker compose --env-file part1/deploy/.env -f part1/deploy/docker-compose.yml up -d app
   docker compose --env-file part1/deploy/.env -f part1/deploy/docker-compose.yml --profile channels up -d
   ```

   Адрес уведомлений для кабинета провайдера: `https://<домен>` плюс путь, который показан в карточке канала (`/hooks/<org>/<id>`).

7. **Команда организации.** Веб-роль только читает реестр участников, поэтому страница «Команда» проверяет изменение и показывает команду, а применяет её оператор (под учётной записью владельца, с той же проверкой «организация не может остаться без активного администратора» и записью в журнал):

   ```bash
   docker compose --env-file part1/deploy/.env -f part1/deploy/docker-compose.yml run --rm migrate team --org <org> disable <логин>
   docker compose --env-file part1/deploy/.env -f part1/deploy/docker-compose.yml run --rm migrate team --org <org> role <логин> admin
   docker compose --env-file part1/deploy/.env -f part1/deploy/docker-compose.yml run --rm -e TEAM_PASSWORD migrate team --org <org> invite <логин> employee
   ```

   `TEAM_PASSWORD` (от 12 символов) нужен только для новой учётной записи; у существующей пароль не меняется, команда об этом сообщает. На настоящем сервере эти команды не запускались: на стенде проверена та же функция `team_admin.apply_change` (verify_p3).

## 5. Резервное копирование

Копию снимает владелец через `pg_dump` в контейнере `db`: версия утилиты совпадает с сервером, PostgreSQL 18.

```bash
docker compose --env-file part1/deploy/.env -f part1/deploy/docker-compose.yml exec -T db pg_dump -U axon_owner -Fc -d axon > backup/axon-$(date +%F).dump
```

Проверенное восстановление в отдельную базу описано в [инструкции](../docs/Инструкция_запуска_и_восстановления.md), раздел 5. Роль `axon_runtime` должна существовать до `pg_restore`. Сверка выполняется функциями `ops.counts`, `ops.digests`, `ops.report`. Копии нужно хранить вне сервера, например в объектном хранилище S3. Расчёт стоимости — в [экономической оценке](../docs/Экономическая_оценка.md).

## 6. Сбои

| Симптом | Что смотреть |
|---|---|
| `docker compose` пишет `required variable … is missing a value` | Не заполнен `.env` |
| `migrate` завершился с `RLS report findings` | В базе нет RLS или политики на таблице с арендатором. Сверить миграции, не запускать приложение |
| `startup refused: database role axon_runtime would bypass row level security` | Роль получила `SUPERUSER`, `BYPASSRLS` или владеет таблицами. Пересоздать роль через `migrate` |
| `ImproperlyConfigured: …` | Сообщение перечисляет все проблемы окружения сразу |
| `app` в состоянии `unhealthy` | `docker compose logs app`. Проверка здоровья запрашивает `/_health/ready` с заголовками `Host` и `X-Forwarded-Proto: https` |
| Цикл перенаправлений на HTTPS | В запросе к приложению нет `X-Forwarded-Proto: https`. Его выставляет nginx (`proxy_set_header X-Forwarded-Proto https`) |
| `delivery-worker` перезапускается с `AXON_CHANNEL_<id>_ALLOW_SEND=1 is required` | Отправка намеренно выключена. Включить её можно только явно |
| Воркер пишет `Check channel configuration and processing state.` | Канал выключен или удалён, неверный `AXON_WORKER_CHANNEL` или организация |

## 7. Что остаётся вне этого комплекта

- CI на сервере и линтеры архитектурных инвариантов (основное ТЗ, 4.3).
- Экран метрик и выгрузка журналов (основное ТЗ, 4.4). Метод `GET /api/<org>/diagnostics` подключён, интерфейса к нему нет.
- Автоматическое расписание копий и их вынос за пределы сервера.
- Локальная ротация журналов контейнеров настроена (`local`, 10m × 5 на сервис). Внешний сборщик, политика доступа/хранения и редактирование чувствительных данных при экспорте остаются обязанностью оператора.
- Права `axon_runtime` взяты из списка стенда (`tools/local.py:PERMISSIONS`). Если новая миграция добавит таблицу, список нужно дополнить, иначе приложение получит `permission denied`.
