# Backup runner «бункера»

Python 3.10+, стандартная библиотека. Скрипт не подключается к Docker API и не получает Docker socket. SQLite-файлы читаются напрямую через SQLite backup API. Для бота задан узкий путь к одному файлу Docker volume; перед включением на узле подтвердить mount и выдать пользователю backup только чтение к файлу/каталогу.

## Установка и права

1. Создать системного пользователя без интерактивного входа: useradd --system --user-group --home-dir /nonexistent --shell /usr/sbin/nologin backup.
2. Создать writable каталоги: install -d -o backup -g backup -m 0700 /var/lib/kovcheg-backup/tmp /var/lib/kovcheg-backup/cache /var/lib/kovcheg-backup/events.
3. Установить скрипт и конфиг в /opt/kovcheg-backup и /etc/kovcheg-backup; конфиг и unit-файлы доступны backup только на чтение.
4. Выдать точечные ACL для каждого source файла и право прохода по родительским каталогам. Полные проверяемые bash-команды для выдачи, проверки и отзыва ACL приведены в docs/PERMISSIONS.md; пути обязательно сверить с сервером. Пример: setfacl -m u:backup:--x /root; setfacl -m u:backup:--x /root/Barabashka; setfacl -m u:backup:--x /root/Barabashka/server; setfacl -m u:backup:r-- /root/Barabashka/server/data/gateway.db. Аналогично выдать только проход по каталогам и чтение конкретных env/compose-файлов; не давать backup доступ ко всему Docker socket или группе docker. ACL для каждого компонента пути проверяются администратором перед включением.
5. Для bot DB выдать read-only ACL только на файл /var/lib/docker/volumes/kovcheg-data/_data/bot.db и execute на родительские каталоги; предварительно подтвердить реальный mount. Если ACL на volume не подходят, не включать этот источник до подготовки отдельного узкого read-only пути.
6. Подготовить приватный restic repository в S3 и парольный файл вне репозитория и логов. Парольный файл доступен только backup (например, root:backup 0640). S3 credentials передать systemd EnvironmentFile, права 0600.
7. Скопировать backup.env.example в защищённый env-файл, задать значения вне репозитория. Скопировать пример JSON в config.json и подтвердить реальные пути.
8. Установить restic отдельно. Только после проверки ACL, конфигурации, ключа и S3 доступа включать timer. Этот проект не выполняет развёртывание.

Команды:
- python3 backup.py run --config /etc/kovcheg-backup/config.json
- python3 backup.py verify --config /etc/kovcheg-backup/config.json
- python3 backup.py drill-plan --config /etc/kovcheg-backup/config.json

Переменные restic: RESTIC_REPOSITORY, RESTIC_PASSWORD_FILE. S3 backend credentials задаются через стандартные AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY, AWS_DEFAULT_REGION; значения не печатаются. Скрипт не логирует окружение, аргументы секретов или stderr внешних команд.

## Retention и согласование с архитектурой

По постановке B2 применяется 7 daily / 4 weekly / 6 monthly. В исходной архитектуре было предложено 12 monthly; более конкретное требование B2 (6) имеет приоритет для реализации. Команда forget выполняется только после успешного snapshot: restic forget --keep-daily 7 --keep-weekly 4 --keep-monthly 6 --prune.

## Событие для будущего чтения Сторожем

После каждого запуска run атомарно записывается JSON по event_file из конфигурации, режим файла 0600:

```json
{
  "status": "backup_success",
  "time": "2026-12-11T03:00:00+00:00",
  "duration_seconds": 18.42,
  "size_bytes": 143360,
  "snapshot_id": "restic-snapshot-id",
  "error_stage": null,
  "error_class": null,
  "exit_code": 0
}
```

При ошибке status=backup_failed, snapshot_id может быть null, error_stage содержит короткое имя этапа, error_class — тип ошибки, exit_code — код. Событие не содержит файлов, путей источников, переменных окружения, секретов, паролей или текстов исключений. Сторож не изменяется.

## Ограничения

- Не копируется весь Docker volume; копируется только указанный SQLite-файл бота.
- Axel-Reels исключён до подтверждения формата и backup.sh.
- В конфиге перечислены env/compose, не весь /etc и не Docker state.
- Пути и ACL в примере требуют сверки с фактическим deployment; это не подтверждение доступности.
- Скрипт не создаёт S3 bucket и не управляет IAM.


Staging содержит только онлайн-снимки SQLite. Три файла конфигурации передаются restic напрямую по исходным путям, без копирования в staging.
