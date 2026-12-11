# Точечные права пользователя backup

Инструкция для bash на целевом Linux-сервере. Команды основаны на путях из config.example.json. **До выполнения обязательно проверьте каждый путь на сервере**: расположение файлов, реальные mount points Docker volume, владельцев и ACL могут отличаться. Не запускайте команды до сверки с фактическим deployment.

Пользователь backup должен иметь только:
- право прохода (x) по перечисленным родительским каталогам;
- право чтения (r--) только двух SQLite-файлов и трёх файлов конфигурации;
- никаких прав на чтение каталогов, соседних файлов, всего Docker volume или Docker socket.

## 1. Проверить пути на сервере

Выполнить от администратора:

```bash
getent passwd backup
namei -l /root/Barabashka/server/data/gateway.db
namei -l /var/lib/docker/volumes/kovcheg-data/_data/bot.db
namei -l /root/Barabashka/server/.env
namei -l /root/Barabashka/server/deploy/docker-compose.bunker.yml
namei -l /root/kovcheg-bot/.env
test -f /root/Barabashka/server/data/gateway.db
test -f /var/lib/docker/volumes/kovcheg-data/_data/bot.db
test -f /root/Barabashka/server/.env
test -f /root/Barabashka/server/deploy/docker-compose.bunker.yml
test -f /root/kovcheg-bot/.env
```

Если любой путь не совпадает с сервером, сначала исправьте локальный конфиг backup и эту инструкцию. Не подменяйте путь предположением.

## 2. Выдать только проход по родительским каталогам

Выполнить от root или через sudo. На каталогах задаётся только --x, без права листинга и чтения:

```bash
setfacl -m u:backup:--x /root
setfacl -m u:backup:--x /root/Barabashka
setfacl -m u:backup:--x /root/Barabashka/server
setfacl -m u:backup:--x /root/Barabashka/server/data
setfacl -m u:backup:--x /root/Barabashka/server/deploy
setfacl -m u:backup:--x /root/kovcheg-bot
setfacl -m u:backup:--x /var
setfacl -m u:backup:--x /var/lib
setfacl -m u:backup:--x /var/lib/docker
setfacl -m u:backup:--x /var/lib/docker/volumes
setfacl -m u:backup:--x /var/lib/docker/volumes/kovcheg-data
setfacl -m u:backup:--x /var/lib/docker/volumes/kovcheg-data/_data
```

## 3. Выдать чтение только пяти конкретных файлов

Выполнить от root или через sudo:

```bash
setfacl -m u:backup:r-- /root/Barabashka/server/data/gateway.db
setfacl -m u:backup:r-- /var/lib/docker/volumes/kovcheg-data/_data/bot.db
setfacl -m u:backup:r-- /root/Barabashka/server/.env
setfacl -m u:backup:r-- /root/Barabashka/server/deploy/docker-compose.bunker.yml
setfacl -m u:backup:r-- /root/kovcheg-bot/.env
```

Каталоги не получают права чтения, конфигурационные файлы не копируются в staging: restic получает их исходные пути непосредственно аргументами команды. У пользователя backup нет права записи в эти файлы.

## 4. Проверить доступ от имени backup

Каждая команда ниже должна завершиться с кодом 0:

```bash
sudo -u backup test -r /root/Barabashka/server/data/gateway.db && echo "OK gateway.db"
sudo -u backup test -r /var/lib/docker/volumes/kovcheg-data/_data/bot.db && echo "OK bot.db"
sudo -u backup test -r /root/Barabashka/server/.env && echo "OK gateway.env"
sudo -u backup test -r /root/Barabashka/server/deploy/docker-compose.bunker.yml && echo "OK bunker-compose.yml"
sudo -u backup test -r /root/kovcheg-bot/.env && echo "OK bot.env"
```

Дополнительно проверьте отсутствие чтения соседних файлов и листинга каталогов. Подставьте существующие контрольные файлы, не входящие в разрешённый список:

```bash
sudo -u backup test ! -r /root/Barabashka/server/.env.example
sudo -u backup test ! -r /root/Barabashka/server/data
sudo -u backup test ! -r /var/lib/docker/volumes/kovcheg-data/_data
```

## 5. Посмотреть выданные ACL

```bash
getfacl /root
getfacl /root/Barabashka
getfacl /root/Barabashka/server
getfacl /root/Barabashka/server/data/gateway.db
getfacl /root/Barabashka/server/deploy/docker-compose.bunker.yml
getfacl /root/kovcheg-bot/.env
getfacl /var/lib/docker/volumes/kovcheg-data/_data/bot.db
```

## 6. Отозвать выданные права

Команды удаляют только именованную ACL-запись пользователя backup и не сбрасывают ACL других пользователей:

```bash
setfacl -x u:backup /root/Barabashka/server/data/gateway.db
setfacl -x u:backup /var/lib/docker/volumes/kovcheg-data/_data/bot.db
setfacl -x u:backup /root/Barabashka/server/.env
setfacl -x u:backup /root/Barabashka/server/deploy/docker-compose.bunker.yml
setfacl -x u:backup /root/kovcheg-bot/.env
setfacl -x u:backup /root
setfacl -x u:backup /root/Barabashka
setfacl -x u:backup /root/Barabashka/server
setfacl -x u:backup /root/Barabashka/server/data
setfacl -x u:backup /root/Barabashka/server/deploy
setfacl -x u:backup /root/kovcheg-bot
setfacl -x u:backup /var
setfacl -x u:backup /var/lib
setfacl -x u:backup /var/lib/docker
setfacl -x u:backup /var/lib/docker/volumes
setfacl -x u:backup /var/lib/docker/volumes/kovcheg-data
setfacl -x u:backup /var/lib/docker/volumes/kovcheg-data/_data
```

После отзыва проверьте, что чтение запрещено:

```bash
sudo -u backup test ! -r /root/Barabashka/server/data/gateway.db
sudo -u backup test ! -r /var/lib/docker/volumes/kovcheg-data/_data/bot.db
sudo -u backup test ! -r /root/Barabashka/server/.env
sudo -u backup test ! -r /root/Barabashka/server/deploy/docker-compose.bunker.yml
sudo -u backup test ! -r /root/kovcheg-bot/.env
```

Отзыв ACL на родительских каталогах может одновременно заблокировать доступ к другим ресурсам, если эти же каталоги нужны backup для иных согласованных задач. Перед отзывом сверьте текущий список ACL и назначение пользователя.
