# Установка и эксплуатация Сторожа

Сторож запускается как одноразовый Python 3 процесс раз в минуту через systemd timer. Используется только стандартная библиотека Python. Сторож не исправляет состояние служб и не перезапускает контейнеры.

## Установка

1. Создать системного пользователя storozh без интерактивного входа. Установить каталог приложения в /opt/storozh; скопировать каталог storozh/ и config.example.json.
2. Перед настройкой мониторинга проверить фактические имена контейнеров командой:

       docker ps --format '{{.Names}}  {{.Status}}'

   Пример expected_containers содержит deploy-gateway-1, kovcheg-bot и axel-axel-api-1; сверить их с выводом на сервере.
3. Скопировать config.example.json в /etc/storozh/config.json. Создать /var/lib/storozh с владельцем storozh и правами 0700. Каталог /run/storozh создаётся helper-скриптом, файл containers.txt доступен на чтение.
4. Установить deploy/containers-dump.sh в /usr/local/sbin/containers-dump.sh и сделать исполняемым. Установить deploy/storozh-containers-dump.service и deploy/storozh-containers-dump.timer; включить timer. Helper запускается от root и записывает только пары «имя состояние».
5. Установить deploy/storozh.service и deploy/storozh.timer. WorkingDirectory /opt/storozh и пользователь/группа storozh должны существовать до запуска. Включить storozh.timer.
6. Создать /etc/storozh/secrets.env с владельцем root и правами 0600. Допустимые переменные: STORAZH_TG_TOKEN, STORAZH_TG_CHAT, STORAZH_MAX_TOKEN, а для получателя в MAX одна из двух: STORAZH_MAX_USER (личный диалог, ваш user_id) или STORAZH_MAX_CHAT (чат или канал). Значения не передавать аргументами командной строки и не записывать в конфиг.

## Каналы доставки

Канал включается только при одновременном наличии токена и идентификатора чата в окружении. Для Telegram используются STORAZH_TG_TOKEN и STORAZH_TG_CHAT.

MAX реализован по официальному [методу POST /messages](https://dev.max.ru/docs-api/methods/POST/messages/):
- адрес: POST https://platform-api2.max.ru/messages?chat_id={chat_id};
- заголовок авторизации: Authorization: {access_token};
- параметр получателя для группового чата/канала: query-параметр chat_id (для личного диалога API использует user_id);
- тело JSON: {"text": "текст сообщения"}.
Токен передаётся только в заголовке, не в URL. MAX Bot API ограничивает отправку до двух сообщений в секунду на один диалог/чат/канал.

## Ручной запуск

От пользователя storozh из каталога приложения:

    python3 -m storozh --config /etc/storozh/config.json --state /var/lib/storozh/state.json

Журнал: journalctl -u storozh.service. Таймеры: systemctl list-timers storozh.timer storozh-containers-dump.timer. Не проверять тревоги путём остановки production-сервисов.

## Известные ограничения

Пороги: три сбоя подряд, TLS менее 14 дней, диск более 85%, MemAvailable менее 15%, повторная тревога раз в шесть часов, суточное сообщение «Сторож жив». События очереди старше трёх суток удаляются; содержимое удалённых событий в журнал не записывается.
