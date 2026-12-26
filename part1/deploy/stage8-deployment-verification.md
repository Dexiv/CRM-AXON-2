# Этап 8 — проверка развёртывания и защитных границ

**Дата локального прогона: 26.12.2026, Alto (Windows).** Данные полностью синтетические; реальные ключи, клиенты, платежи, сообщения, PMS и модель не использованы. Никаких публичных портов, внешней регистрации, выпуска настоящего сертификата или запуска пользовательского стека. Операции проведены только над созданными тестами временными базами/контейнерами.

## 1. Что исправлено в production-конфигурации

| Область | Изменение |
|---|---|
| Граница TLS/Host | Канонический HTTPS redirect (308), неизвестный Host отклоняется (421), неизвестный SNI прерывает TLS handshake. TLS 1.2/1.3, временные session tickets отключены. |
| Прокси-заголовки | На границе перезаписываются X-Real-IP, X-Forwarded-For, X-Forwarded-Proto, Host и X-Request-ID. Forwarded и чужие forwarded-host/port удаляются. Только proxy публикует порты. |
| Заголовки и статика | Единые HSTS, CSP, nosniff, frame denial, referrer и permissions policy. Cache-Control immutable только для Vite assets, без потери остальных заголовков в nginx 1.28. CSP разрешает собственные JS/CSS и API; inline styles разрешены из-за React, inline scripts нет. |
| Защита входа | Раздельные per-IP buckets login, chat write, guest questions, отчёты, hooks; GET polling existing chat не расходует write bucket. Read-only question body до 8 KiB. |
| Журнал | Найдена реальная проблема: базовый nginx image имел свой http-level main access log с query, который наследовался вместе с добавленным глобальным форматом. Явный **per-vhost access_log** теперь заменяет наследование, корреляция по X-Request-ID. Обычные и rate-limit sentinel queries в проверке не оказались в логах. Тяжёлые ошибки прокси всё ещё могут содержать исходную строку запроса: ограничивать доступ, редактировать до внешней отправки; не утверждать, что любой error log полностью PII-free. |
| Compose | data (internal) отделена от edge, у channel/delivery есть egress, migrate/recovery не получают провайдерские/канальные ключи, только db/migrate получают owner password, локальные журналы 10m × 5 на сервис. Не публикуются DB и Gunicorn. |
| Работа процессов | Проверка формата worker UUID/slug, интервал 1–60, выход после пяти неуспешных последовательных bounded batches для supervisor restart, обработка TERM и init. Running не равно успешно доставляет. |
| Запуск владельца | Runtime role явно NOSUPERUSER/NOBYPASSRLS/NOCREATEROLE/NOCREATEDB/NOREPLICATION/NOINHERIT, RLS report и проверка роли. Bootstrap проверяет непустой уникальный перечень поддержанных профилей, slug/login/name/password до записи. |
| Сертификаты | Явные mount certs и template без автоматического создания пустого пути. Опциональный существующий ACME webroot подключается read-only, без передачи ключа аккаунта certbot. |

## 2. Фактически выполненные проверки

Docker Desktop был установлен, но daemon остановлен. Запущен обычным пользовательским процессом без администратора; Docker Engine 28.5.1 Linux/x86_64, Compose v2.40.0-desktop.1. Свободное место перед проверкой ~67.8 GiB. Полные образы Node/Python/Postgres отсутствовали в кэше, поэтому **не загружены и не собраны**. После проверки OCI manifest загружен только официальный nginx:1.28-alpine linux/amd64, 25 950 947 байт сжатых слоёв (~24.75 MiB), digest sha256:0dcc88822d45581e65ae329f8be769762bf628d3b2bb7d2a077d4aa5c98b30e3. Все запущенные тестовые контейнеры имели уникальный label/ID, только собственные loopback ephemeral порты и временные файлы. После прогона оба класса тестовых контейнеров — **0 оставшихся**; существующие контейнеры/образы не менялись и никакой prune не выполнялся. Daemon оставлен включённым как был запущен.

| Проверка | Результат |
|---|---|
| Dummy Compose config | PASS: обязательный домен fail-closed, зависимости и readiness, роли secrets, сети, только proxy ports, rotation, опциональные PMS/ACME read-only binds. Реальная .env не читается. |
| Linux shell | PASS: /bin/sh -n в cached nginx Alpine, файл entrypoint.sh нормализован LF, ни одна роль не исполнялась этой проверкой. |
| Реальный nginx syntax + echo-пробник | PASS: nginx -t; доверенный в конкретном тестовом клиенте ephemeral сертификат/имя, loopback HTTPS; Host/ SNI и spoofed forwarded headers отклонены/перезаписаны; 413, 429 login/chat; GET polling 200; приватный /_health 404; static cache + security headers включая 404/429; локальный ACME challenge fixture; access/rate-limit queries с sentinel отсутствуют в нормальном журнале. |
| Реальный nginx TLS → Django production → PG | PASS: отдельная PostgreSQL 18.7, migrations, synthetic bootstrap двух арендаторов, synthetic employee через операторское provision, restricted role и RLS checks; приватная readiness 200/публичная 404; неправильный Origin и пропуск CSRF 403; корректный вход, Secure/HttpOnly/Lax cookie, 12 часов; admin/employee/tenant barriers, нет источника stock → unknown; guest без opening key 400, с ключом 200, исходный браузер GET 200, другой браузер с переданным токеном 403. **Ни одного сообщения гостя/модели не отправлено**. Gunicorn в этом пробном прогоне не использован: это локальный WSGI server с production Django settings за подлинным nginx. Это не запуск полного Docker Compose. |
| Сборка всего production-image/Compose | НЕ ВЫПОЛНЕНА: base images отсутствуют, загрузка и сборка намеренно не запускались. |
| Публичный TLS/DNS, live PMS/model/channel, real users/SLA | НЕ ПРОВЕРЯЛИСЬ. |

## 3. Ограниченная фактическая HTTP нагрузка (локальный стенд)

Скрипт запускает настоящий stand.initialize и stand.browser_server (однопроцессный локальный WSGI), временную базу PostgreSQL 18.7, 12 новых синтетических открытых обращений без подачи заявки. Четыре клиента одновременно выполняют по 12 реальных HTTP запросов: два администратора, сотрудник и гость; разные очереди, диалоги, клиенты, сводки hotel/sport, календарь, room-night, наличие, команда/каналы и 12 read-only typed availability asks на RU/KY/EN. Измерено от отправки локального HTTP до JSON decoding, замеры без поднятия БД и входа. Используются отдельные cookie jars каждого клиента. Три ожидаемых 403 сотрудник/гость/чужой арендатор проверены отдельно, не входят в timing. До/после timed run число case/conversation/hold/submission совпало.

| Метрика (один локальный прогон) | Результат |
|---|---:|
| Конкурирующих клиентов / запросов | 4 / 48 |
| Успешные 200 / неожиданные ошибки | 48 / 0 |
| Median latency | 299.77 ms |
| p95 nearest-rank (46-й из 48 упорядоченных) | 472.19 ms |
| Max | 536.21 ms |
| Wall clock timed sample | 3.957 s |
| Read-side mutation | 0 |

Прогоны выполнялись на Alto параллельно с другой локальной разработкой; цифры включают ожидание в однопоточном WSGI и могут меняться. Это ограниченный проверочный sample, **не production throughput/SLA, не нагрузочная ёмкость гостиницы и не benchmark gunicorn**.

## 4. Воспроизведение без реальных credentials

Из part1/, с теми же Python requirements:

    python -B deploy/verify_compose_config.py
    uv run --no-project --python 3.12 --with-requirements ../requirements.txt python -B verify_stage8_http_load.py

Опционально, если ровно проверенный официальный nginx digest уже кэширован и Docker Desktop запущен (никакого pull внутри скриптов):

    python -B deploy/verify_edge_local.py
    uv run --no-project --python 3.12 --with-requirements ../requirements.txt python -B deploy/verify_proxy_app.py

Второй nginx probe использует Windows Docker Desktop host.docker.internal → loopback; в иной среде не пытайтесь публиковать backend ради выполнения теста. Обычные unit/browser/production settings PG тесты выполняются независимо от Docker. Для настоящего запуска сначала создайте отдельную staging среду и проверьте полную сборку, схему grants, отказ зависимостей, worker observation, DNS/TLS renewal, ротацию и восстановление копии; затем только явно разрешённые каналы и конфигурации.

## 5. Первичные технические справочники

- [nginx add_header и наследование](https://nginx.org/en/docs/http/ngx_http_headers_module.html) — объясняет, почему конфигурация location с собственным заголовком не наследует родительские в 1.28.
- [nginx TLS, ssl_reject_handshake](https://nginx.org/en/docs/http/ngx_http_ssl_module.html).
- [nginx proxy_set_header](https://nginx.org/en/docs/http/ngx_http_proxy_module.html) — пустой заголовок не передаётся upstream.
- [Docker Compose startup dependencies](https://docs.docker.com/compose/how-tos/startup-order/).
- [Docker Compose networking](https://docs.docker.com/compose/how-tos/networking/) — раздельные edge/data, internal network.
- [Docker local logging driver](https://docs.docker.com/engine/logging/drivers/local/).
- [Django secure proxy header / settings](https://docs.djangoproject.com/en/5.2/ref/settings/#secure-proxy-ssl-header).

Документ отражает только измеренные свойства локального контура. Нельзя переносить эти утверждения на доступность настоящего Nomad Camp или коммерческий сервер без отдельного пилота.

