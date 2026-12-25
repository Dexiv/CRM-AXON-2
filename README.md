# CRM-AXON-2
Настраиваемая CRM с интеллектуальным ассистентом. Выпускная квалификационная работа, КГИПИ.

Предмет работы: новый вид бизнеса подключается настройкой через интерфейс, без правки кода, а ответы ассистента проходят детерминированную проверку перед отправкой клиенту.

## Тема ВКР

Разработка CRM-системы с настраиваемым интеллектуальным ассистентом для автоматизации клиентского обслуживания.

[Архитектура, этапы, распределение модулей и условия приёмки](docs/PLAN.md)

## AXON 0.77

Серверная сборка для испытаний. Ассистент сравнивает варианты, восстанавливает черновик по выбору клиента и перепроверяет стоимость и наличие после паузы. При смене собеседника веб-сессия закрывается. Данные клиентов и тарифы на стенде синтетические. Заявка требует подтверждения сотрудником.

- [Логика и результаты 0.77](axon/Логика-0.77.md) · [Ручные диалоги](outputs/pilot/dialogs-077.md) · [Сводка](outputs/pilot/summary-077.json)
- [Рабочее ТЗ](docs/ТЗ%20AXON.md) · [План запуска](docs/План%20запуска.md) · [Архитектура](docs/Архитектура.md)
- [Сервер](axon/README.md) · [Каналы](axon/channels/README.md) · [Exely](architecture/Exely.md)

Код сборки по `tools/versions.py` — `4caf342ae74f`. Для существующей базы нужны миграции до `0022_guest_reset_digest` включительно. Внешние каналы и Exely требуют отдельной проверки с реальными подключениями.

## Запуск проверок

Нужны Python 3.12 и PostgreSQL 18 с утилитами initdb, pg_ctl и psql. В Windows поддерживается стандартная установка PostgreSQL 18. Из корня проекта в PowerShell выполните следующие команды.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -B tools/local.py test
.\.venv\Scripts\python.exe -B tools/local.py smoke
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -p "test_*.py"
.\.venv\Scripts\python.exe -B -m unittest architecture.profiles.test_validator architecture.memory.test_reducer architecture.test_flow
.\.venv\Scripts\python.exe -B -m unittest tools.pilot_wire_test
.\.venv\Scripts\python.exe -B tools/context_eval.py --strict --json
.\.venv\Scripts\python.exe -B tools/versions.py
```

Для этих команд ключи поставщиков не требуются. Серверные проверки создают временную базу. В `outputs/pilot` сохранены результаты на синтетических данных. Для части исторических экспериментов нужны отдельные локальные архивы.

## Структура

- `axon/` — сервер, миграции, управление диалогами и интерфейс настройки.
- `architecture/` — модели состояния, профили и инварианты операций.
- `tests/` и `tools/` — сценарии, проверка протоколов и запуск стенда.
- `demo/` — отдельная демонстрация сценариев.
