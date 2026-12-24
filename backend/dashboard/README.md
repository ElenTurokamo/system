# Dashboard
Команды выполняются в папке с docker-compose.yml.
1. Добавьте в .env: `DASHBOARD_PASSWORD=` (от 10 символов), при желании `DASHBOARD_USER`, `DASHBOARD_PORT`, `RETENTION_DAYS`.
2. Запуск: `docker compose --profile dashboard up -d --build dashboard docker-proxy`
3. Остановка: `docker compose stop dashboard docker-proxy` (не используйте `down`, он остановит и бота)
4. Логи: `docker compose logs -f dashboard`
5. Проверка: `curl http://127.0.0.1:8080/health`
6. Доступ с компьютера: `ssh -L 8080:127.0.0.1:8080 user@VPS`, затем http://localhost:8080

Порт слушает только localhost. Для доступа из интернета нужен HTTPS reverse proxy.
docker-proxy разрешает только чтение, но inspect контейнеров показывает их переменные окружения: не подключайте к его сети другие сервисы.
Диск измеряется по файловой системе, где лежит /etc/hostname (обычно корневая).

Доступ через Tailscale (вместо SSH-туннеля): `sudo tailscale serve --bg --http=8080 localhost:8080`
