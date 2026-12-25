# Instagram в AXON

## Граница ответственности

[Парсер](instagram.py) получает разобранный JSON после проверки подписи вебхука и привязки канала. Вызов `parse(payload, account)` сам не проверяет подпись. Сети и записи в базу в нём нет. Учитываются только `object=instagram` и совпадающие `entry[].id` подключённого профессионального аккаунта. В Direct обязательно совпадение `recipient.id` и наличие отдельного `sender.id`. Ошибочные элементы пропускаются. Обработчик входящих событий отвечает за дедупликацию по каналу и идентификатору события.

| Событие | Поля | Результат |
| --- | --- | --- |
| Direct | `entry[].messaging[].message.mid`, `text`, `sender.id`, `timestamp` | Входящее сообщение. Метка события приводится к секундам Unix, при отсутствии равна 0. |
| Ответ на историю | `message.reply_to.story.id` | `story` с кодом конкретной истории. |
| Упоминание в истории | Вложение `story_mention` | `mention`, без привязки к собственной истории отеля. |
| Цитата в переписке | `message.reply_to.mid` | `message`. Поиск родительского сообщения ограничен тем же собеседником и каналом. |
| Пересылка или вложение | `message.attachments[].payload.ig_post_media_id`, типы `share`, `ig_reel`, `reel` | `post`, `share`, `reel` либо `attachment`. URL ресурса отбрасывается. |
| Реклама | `message.referral.ad_id` | `ad` с явным идентификатором. Текст ссылки `ref` не становится ни сообщением, ни ценой, ни правом на акцию. |
| Комментарии | `entry[].changes[].field` равен `comments` или `live_comments`. В `value` используются `id`, `text`, `from.id`, `media` и `parent_id` | Публичное событие `comment`. Для `media_product_type=REELS` пометка `reel`. При наличии добавляются `ad_id`, `original_media_id`, ссылка на родительский комментарий. Время берётся из `entry.time`. |

URL и имена пользователей не служат идентификаторами. Если пришла только ссылка на историю или пересылку, тип сохраняется с пустым ключом. Неизвестная ссылка блокирует автоматическое наследование контекста другой публикации. Текст сообщения остаётся пользовательским вводом, ссылки с параметрами запроса из него удаляются. Автоматический ответ на публичный комментарий не формируется.

Отбрасываются исходящие эхо, удаление, неподдерживаемые сообщения, уведомления передачи диалога, чтение, реакции, отдельные клики по ссылкам, статистика и события без необходимых идентификаторов. Уведомление `mentions` о теге в подписи не эквивалентно Direct. Для такого уведомления потребовалось бы отдельно выяснить источник и автора.

## Предпросмотр материалов администратором

[Клиент](media.py) реализует `fetch_media(account, token, version, kind)`. Запрос только на чтение собственных материалов через Instagram Login. Для `post` запрашивается путь `/{version}/{account}/media`, для `story` — `/{version}/{account}/stories`. Версия передаётся явно, например `v27.0`. При `media_product_type=REELS` клиент возвращает тип `reel`.

При Instagram Login используется `graph.instagram.com` по HTTPS. Для отдельного токена Facebook Login администратор сервера может включить чтение с `graph.facebook.com` для того же ID. Переключение при ошибке запрещено. Токен передаётся заголовком Bearer. Клиент не следует редиректам и не открывает адрес из `paging.next`. Для следующей страницы заново строит запрос по `paging.cursors.after`. Предпросмотр ограничен четырьмя страницами по 25 строк, каждая до 512 КиБ, таймаут сокета 5 секунд. Ошибка чтения поднимает `MediaError`, неверные входные параметры — `ValueError`. Ошибки не содержат тела ответа или токена.

Выход содержит `key`, `kind`, `media_type`, `caption`, `caption_source`, `permalink`. Согласно [справочнику IG Media](https://developers.facebook.com/documentation/instagram-platform/reference/instagram-media), поля `caption` и `media_product_type` доступны только с Facebook Login. Вариант с `FB_MEDIA_TOKEN` запрашивает эти поля. Клиент Instagram Login их не запрашивает. Для публикаций он запрашивает `alt_text`, если есть, и отмечает такой текст в `caption_source`. Альтернативное описание изображения может отличаться от авторской подписи. При отсутствии текста возвращается пустая строка. Ролик также определяется по явному пути `/reel/` в постоянной ссылке. Одного признака VIDEO недостаточно.

Временные URL файлов не запрашиваются. Из описаний удаляются ссылки, для постоянных ссылок Instagram отбрасываются параметры. Надписи на фото, речь, стикеры, цены, доступность и условия кампаний из этого ответа не извлекаются. Клиент сам ничего не публикует и не одобряет.

## Источники и границы проверки

Проверка документов на 13 декабря 2026 года.

- [Официальные примеры Instagram Messaging Webhooks](https://developers.facebook.com/documentation/business-messaging/instagram-messaging/webhooks) различают ответы на историю, упоминания, inline-ответы, рекламу и служебные сообщения. [Коллекция Meta в Postman](https://www.postman.com/meta/instagram/documentation/6yqw8pt/instagram-api?entity=request-23987686-af579d08-121e-4897-8f45-5fd41ace49df) предупреждает, что пересылка может содержать только URL.
- [Справочник webhook Instagram](https://developers.facebook.com/docs/graph-api/webhooks/reference/instagram/) описывает поля комментариев и `ig_post_media_id`. [История изменений Instagram Messaging](https://developers.facebook.com/documentation/business-messaging/instagram-messaging/changelog) описывает вложения Reels и идентификаторы рекламы. Реальную доставку комментариев Reels для выбранной подписки нужно подтвердить. [Отдельная инструкция для Graph API](https://developers.facebook.com/docs/graph-api/webhooks/getting-started/webhooks-for-instagram/) указывает ограничение для Reels.
- [Адреса API Meta](https://developers.facebook.com/documentation/instagram-platform/reference), [Instagram Login](https://developers.facebook.com/documentation/instagram-platform/instagram-api-with-instagram-login) и [IG Media](https://developers.facebook.com/documentation/instagram-platform/reference/instagram-media) описывают хост, доступ `instagram_business_basic` и поля объекта. [Начало работы с Instagram Login](https://developers.facebook.com/documentation/instagram-platform/instagram-api-with-instagram-login/get-started) показывает GET для `/media`. В примере [Stories](https://developers.facebook.com/documentation/instagram-platform/instagram-graph-api/reference/ig-user/stories) используется Facebook Login. Совместимость `/stories`, набора полей и прав именно с Instagram Login конкретного аккаунта остаётся проверить. Переход на другой хост при отказе исключён.

Формы `payload.story_id`, `media_id`, `attachment_id`, `video_id` и дополнительное расположение `messaging[].referral` обрабатываются при явном наличии. Доступность этих полей и совпадение идентификаторов пересылаемых роликов с каталогом собственных материалов не подтверждены на живом аккаунте. Необходимо сопоставить обезличенные контрольные события с публикациями владельца. До этого использовать только одобренные источники с точным совпадением типа и ключа.

## Локальная приёмка

Из корня запустить `python -m unittest axon.test_instagram axon.test_media -v`. Тесты использовали синтетические события и подменённое HTTPS-соединение. Проверяются конкретная история, упоминание без идентификатора, реклама, ответ на сообщение, Reel, комментарий, смешанная пачка аккаунтов, исключение служебных событий, ограничение страниц и размера, отсутствие переходов и утечки URL. Запросы с токеном к Meta и отправка сообщений не выполнялись.
