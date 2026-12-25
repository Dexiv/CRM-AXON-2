# AXON · Часть 1. Развёртывание на сервере

Редакция 25.12.2026. Основание — блок 4.1 основного ТЗ: Docker Compose, PostgreSQL 18, сервер приложения, воркер каналов, воркер доставки, nginx с HTTPS, секреты через окружение и их проверка при старте.

> **Статус проверки.** `docker compose config` проходит с заполненным `.env` и отказывает, если обязательная переменная пуста. `prod_settings.py` и `prod_urls.py` загружены локально без Docker: `manage.py check` без замечаний. При пустом `AXON_SECRET_KEY` и включённом `AXON_LOCAL` старт отклоняется с `ImproperlyConfigured`. Скрипт `entrypoint.sh` прошёл проверку синтаксиса (`sh -n`). **Сборка образов, запуск контейнеров, nginx (`nginx -t`) и получение сертификата не выполнялись.** Демон Docker на машине разработки во время работы не был запущен. Перед защитой нужен пробный запуск на сервере или в виртуальной машине.

> **Препятствие для реальной эксплуатации.** В форме входа (`src/App.tsx`, блок «Учётная запись») имя пользователя выбирается из фиксированного списка учётных записей стенда (`demo`, `employee`, `admin2` и др.). Пользователь с другим именем через интерфейс не войдёт. До промышленного запуска форму нужно заменить полем ввода. Это правка кода части 1, в `deploy/` она не входит. Заголовок интерфейса также называет систему «Учебный стенд».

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
| `nginx/axon.conf.template` | HTTPS, перенаправление с HTTP, ограничения частоты, журнал без строки запроса |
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

- **Две роли базы.** `axon_owner` создаёт таблицы. Он суперпользователь кластера и владелец таблиц, его пароль получают только `db` и `migrate`. `axon_runtime` используют приложение и воркеры: без `SUPERUSER` и `BYPASSRLS`, не владелец. Так соблюдается условие изоляции из основного ТЗ, раздел 2.4. Под владельцем RLS не действует, потому что таблицы используют ENABLE без FORCE (`results/ops-report.json`).
- **Воркеры.** Команды AXON выполняют один ограниченный пакет и завершаются (`channel_worker`: «One bounded batch. Run repeatedly under a supervisor»; `recover_pending`: «Schedule every 1–2 seconds per organization»). `entrypoint.sh` повторяет их в цикле с паузой `AXON_WORKER_INTERVAL` (по умолчанию 1 с), после ошибки ждёт 5 с. Воркер доставки — тот же `channel_worker` с флагом `--send`. Отдельного режима «только доставка» в AXON нет, поэтому воркер доставки тоже обрабатывает входящие. Одновременная работа двух воркеров безопасна: каждый шаг берёт блокировку строки канала (`select_for_update` в `process_one` и `deliver_one`).
- **Один канал на пару воркеров.** Команда принимает одну организацию и один канал. Для второго канала нужно продублировать сервисы `channel-worker` и `delivery-worker` с другим `AXON_WORKER_CHANNEL`.
- **Что не публикуется.** `prod_urls.py` не подключает из `axon.urls` страницы `studio/`, `builder/`, `editor/` и штатный `views.profile`. Они публикуют профиль без проверки обязательных сценариев (`lab_urls.guard_publication`). Если подключить их, эту проверку можно было бы обойти.

## 3. Проверка обязательных секретов при старте

Проверка идёт в три слоя. Любой из них останавливает запуск с понятным сообщением.

| Слой | Что проверяется | Где |
|---|---|---|
| Compose | `AXON_DOMAIN`, `AXON_SECRET_KEY`, `AXON_OWNER_PASSWORD`, `AXON_RUNTIME_PASSWORD`, `AXON_ORG_SLUG` не пусты. Иначе `docker compose` не стартует: `required variable … is missing a value` | `${NAME:?…}` в `docker-compose.yml` |
| Django | `AXON_SECRET_KEY` не короче 50 символов. `AXON_LOCAL`, `AXON_FIXTURES`, `AXON_SIMULATOR` не включены: при `AXON_LOCAL=1` AXON отключает защищённые cookie и перенаправление на HTTPS и разрешает фикстуры. `AXON_HOSTS` и `AXON_PASSWORD` заданы. Иначе `ImproperlyConfigured` | `prod_settings.py:_require_production_environment` |
| Роль контейнера | Общие: `AXON_SECRET_KEY`, `AXON_HOSTS`, `AXON_DB`, `AXON_HOST`, `AXON_USER`, `AXON_PASSWORD`; `AXON_USER` не совпадает с владельцем. `web`, воркеры и `recovery`: роль базы не суперпользователь, без `BYPASSRLS`, не владелец таблиц (`ops.check_runtime`). `channel-worker`: задан `AXON_CHANNEL_<id>_SECRET`. `delivery-worker`: заданы `AXON_CHANNEL_<id>_TOKEN` и `AXON_CHANNEL_<id>_ALLOW_SEND=1`. `migrate`: отчёт RLS без находок | `entrypoint.sh`, `provision_runtime.py` |

## 4. Порядок развёртывания

Команды выполняются из корня репозитория (`CRM-AXON-2`) на сервере с Docker Engine и плагином Compose v2.

1. **DNS и сертификат.** A-запись домена указывает на сервер. Сертификат Let's Encrypt удобно получить до первого запуска, пока порт 80 свободен:

   ```bash
   sudo certbot certonly --standalone -d crm.example.ru
   sudo mkdir -p part1/deploy/certs
   sudo cp /etc/letsencrypt/live/crm.example.ru/fullchain.pem part1/deploy/certs/
   sudo cp /etc/letsencrypt/live/crm.example.ru/privkey.pem part1/deploy/certs/
   ```

   Продление сертификата и повторное копирование настраиваются отдельно (cron или systemd-таймер certbot). Шаблон nginx уже отдаёт `/.well-known/acme-challenge/` из `/var/www/certbot`, но этот каталог в `docker-compose.yml` не смонтирован. Для продления через webroot смонтируйте его в сервис `proxy`.

2. **Секреты.**

   ```bash
   cp part1/deploy/.env.example part1/deploy/.env
   python3 -c "import secrets; print(secrets.token_urlsafe(64))"   # для AXON_SECRET_KEY и паролей
   ```

   Заполните `AXON_DOMAIN`, `AXON_SECRET_KEY`, `AXON_OWNER_PASSWORD`, `AXON_RUNTIME_PASSWORD`, `AXON_ORG_SLUG`, а для первого запуска также `AXON_ORG_NAME`, `AXON_BOOTSTRAP_ADMIN`, `AXON_BOOTSTRAP_ADMIN_PASSWORD`. Ограничьте доступ к файлу: `chmod 600 part1/deploy/.env`.

3. **Сборка и миграции.**

   ```bash
   docker compose -f part1/deploy/docker-compose.yml build
   docker compose -f part1/deploy/docker-compose.yml up -d db
   docker compose -f part1/deploy/docker-compose.yml run --rm migrate
   ```

   Ожидаемая последняя строка: `axon_runtime ready; RLS and a policy on all 16 checked tenant tables`.

4. **Первая организация** (один раз):

   ```bash
   docker compose -f part1/deploy/docker-compose.yml run --rm migrate bootstrap
   ```

   После этого удалите `AXON_BOOTSTRAP_ADMIN_PASSWORD` из `.env`. Сотрудников добавляют командой `manage.py shell` под владельцем по образцу функции `staff` внутри `stand.py:prepare`. Интерфейса управления командой в сборке нет, это задача E04.

5. **Запуск.**

   ```bash
   docker compose -f part1/deploy/docker-compose.yml up -d
   docker compose -f part1/deploy/docker-compose.yml ps
   ```

   Откройте `https://<домен>/`, произойдёт перенаправление на `/part1/`.

6. **Каналы** (после подключения канала администратором во вкладке «Каналы»):
   - скопируйте `channels.env.example` в `.env.channels` и задайте ключи для идентификатора канала;
   - укажите `AXON_WORKER_CHANNEL` в `.env`;
   - если нужен список разрешённых аккаунтов, задайте `AXON_ACCOUNTS_<org>`. Без режима фикстур AXON отклоняет аккаунт, которого нет в списке. Задать его нужно **до** подключения;
   - перезапустите и включите воркеры:

   ```bash
   docker compose -f part1/deploy/docker-compose.yml up -d app
   docker compose -f part1/deploy/docker-compose.yml --profile channels up -d
   ```

   Адрес уведомлений для кабинета провайдера: `https://<домен>` плюс путь, который показан в карточке канала (`/hooks/<org>/<id>`).

7. **Команда организации.** Веб-роль только читает реестр участников, поэтому страница «Команда» проверяет изменение и показывает команду, а применяет её оператор (под учётной записью владельца, с той же проверкой «организация не может остаться без активного администратора» и записью в журнал):

   ```bash
   docker compose -f part1/deploy/docker-compose.yml run --rm migrate team --org <org> disable <логин>
   docker compose -f part1/deploy/docker-compose.yml run --rm migrate team --org <org> role <логин> admin
   docker compose -f part1/deploy/docker-compose.yml run --rm -e TEAM_PASSWORD migrate team --org <org> invite <логин> employee
   ```

   `TEAM_PASSWORD` (от 12 символов) нужен только для новой учётной записи; у существующей пароль не меняется, команда об этом сообщает. На настоящем сервере эти команды не запускались: на стенде проверена та же функция `team_admin.apply_change` (verify_p3).

## 5. Резервное копирование

Копию снимает владелец через `pg_dump` в контейнере `db`: версия утилиты совпадает с сервером, PostgreSQL 18.

```bash
docker compose -f part1/deploy/docker-compose.yml exec -T db pg_dump -U axon_owner -Fc -d axon > backup/axon-$(date +%F).dump
```

Проверенное восстановление в отдельную базу описано в [инструкции](../docs/Инструкция_запуска_и_восстановления.md), раздел 5. Роль `axon_runtime` должна существовать до `pg_restore`. Сверка выполняется функциями `ops.counts`, `ops.digests`, `ops.report`. Копии нужно хранить вне сервера, например в объектном хранилище S3. Расчёт стоимости — в [экономической оценке](../docs/Экономическая_оценка.md).

## 6. Сбои

| Симптом | Что смотреть |
|---|---|
| `docker compose` пишет `required variable … is missing a value` | Не заполнен `.env` |
| `migrate` завершился с `RLS report findings` | В базе нет RLS или политики на таблице с арендатором. Сверить миграции, не запускать приложение |
| `startup refused: database role axon_runtime would bypass row level security` | Роль получила `SUPERUSER`, `BYPASSRLS` или владеет таблицами. Пересоздать роль через `migrate` |
| `ImproperlyConfigured: …` | Сообщение перечисляет все проблемы окружения сразу |
| `app` в состоянии `unhealthy` | `docker compose logs app`. Проверка здоровья запрашивает `/api/csrf` с заголовками `Host` и `X-Forwarded-Proto: https` |
| Цикл перенаправлений на HTTPS | В запросе к приложению нет `X-Forwarded-Proto: https`. Его выставляет nginx (`proxy_set_header X-Forwarded-Proto https`) |
| `delivery-worker` перезапускается с `AXON_CHANNEL_<id>_ALLOW_SEND=1 is required` | Отправка намеренно выключена. Включить её можно только явно |
| Воркер пишет `Check channel configuration and processing state.` | Канал выключен или удалён, неверный `AXON_WORKER_CHANNEL` или организация |

## 7. Что остаётся вне этого комплекта

- CI на сервере и линтеры архитектурных инвариантов (основное ТЗ, 4.3).
- Экран метрик и выгрузка журналов (основное ТЗ, 4.4). Метод `GET /api/<org>/diagnostics` подключён, интерфейса к нему нет.
- Автоматическое расписание копий и их вынос за пределы сервера.
- Ротация журналов контейнеров (настройка `logging` Docker).
- Права `axon_runtime` взяты из списка стенда (`tools/local.py:PERMISSIONS`). Если новая миграция добавит таблицу, список нужно дополнить, иначе приложение получит `permission denied`.
