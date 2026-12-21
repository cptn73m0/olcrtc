# VK Teams (vkteams / myteam) сервер на Windows — деплой и сторож

Проверено 16.12.2026: Ghostlane 1.0.521 (форк `cptn73m0/ghostlane`, ветка
`vkteams-rust`, Rust-ядро xray-rust PR #1, `olc-myteam`) ↔ этот сервер
(`vkteams`, `vp8channel`) — работает на Wi-Fi и мобильной сети.

## Что важно знать

- **Транспорт: `vp8channel`.** Rust-клиент `myteam` умеет только его.
  `videochannel` у Go-движка с профилем `VK_TEAMS` тоже работает (Go↔Go),
  но даёт ~2.8 КБ/с против ~100 КБ/с у `vp8channel`.
- **`room.id` должен посимвольно совпадать со строкой комнаты у клиента.**
  `vp8channel` считает binding token как FNV-1a 32 от `room.channel`, а при
  пустом `room.channel` — от строки `room URL`. Русский клиент берёт RoomID
  прямо из подписки (`olcrtc://vkteams?videochannel@<ROOMID>#…`), у нас это
  голый hash. Поэтому и сервер должен получить голый hash: с полным
  `https://…/join/<hash>` сервер отбрасывает кадры Rust-клиента с
  `vp8channel: incoming frame token mismatch got=… want=…`.
  (см. также `docs/providers.ru.md`, контракт room id для binding token)
- **`debug: true` убивает скорость** (десятки МБ лога и ~2 КБ/с) — только `false`.
- `stats.listen` отдаёт `GET /stats`: `{"link":"up","keys":{…},"total":{…}}`;
  `link` = `connecting` / `up` / `down`. На этом строится сторож.

## Конфиг

Смотри `docs/vkteams-windows/server.example.yaml`. `key.hex` — тот же ключ,
что в URI подписки (64 hex). Проверить, что линк поднялся:

```powershell
Invoke-RestMethod http://127.0.0.1:9464/stats
```

## Сборка (Windows exe)

```powershell
$env:GOOS='windows'; $env:GOARCH='amd64'; $env:CGO_ENABLED='0'
go build -trimpath -ldflags "-s -w" -o olcrtc-vkteams.exe ./cmd/olcrtc
```

## Автозапуск и сторож

`contrib/vkteams-windows/vkteams-watchdog.ps1` кладём рядом с exe и конфигом
(`server-vp8-bare.yaml` — имя можно поменять в скрипте). Скрипт:

- если процесса `olcrtc-vkteams.exe` с этим конфигом нет — запускает;
- если `GET http://127.0.0.1:9464/stats` отвечает `link != up`
  (и процесс живёт уже больше 120 с), либо stats не отвечает — убивает и
  запускает заново;
- пишет журнал в `watchdog.log`.

Задача Планировщика (при входе в систему + каждые 2 минуты), без прав админа:

```powershell
$action = New-ScheduledTaskAction -Execute 'powershell.exe' `
  -Argument '-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File "D:\Development\_vkteams-test\vkteams-watchdog.ps1"'
$logon = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
$rep   = New-ScheduledTaskTrigger -Once -At (Get-Date).AddSeconds(90) -RepetitionInterval (New-TimeSpan -Minutes 2)
$s     = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Minutes 5) -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName 'VKTeamsServerWatchdog' -Action $action -Trigger @($logon,$rep) -Settings $s -User "$env:USERDOMAIN\$env:USERNAME" -Force
```

Проверка: `Get-ScheduledTaskInfo VKTeamsServerWatchdog` (`LastTaskResult = 0`),
`Get-Content watchdog.log -Tail 5`.

## Ссылки

- Приложение (форк Ghostlane): `cptn73m0/ghostlane`, ветка `vkteams-rust`, релиз `vkteams-1.0.521-r2`.
- Rust-ядро: `ghostlane-project/xray-rust` PR #1 (`olc-myteam`), коммит `0f8f0270`.
- Этот сервер: ветка `vkteams` (PR #90 `ghostlane-project/olcrtc`, head `7b70498`).

## Хостинг на домашнем сервере, egress через VPS

VK Teams пускает не все IP (с финской VPS авторизация падает по TLS/таймауту),
поэтому `vkteams`-сервер можно держать на домашнем сервере (РФ), а выход
пользователей пустить через VPS:

- на домашнем сервере `socks.proxy_addr: 127.0.0.1`, `proxy_port: 17891` в
  конфиге сервера — egress идёт через SOCKS;
- `ssh -D 127.0.0.1:17891 root@<VPS IPv6>` с отдельным ключом держит этот SOCKS
  (адрес VPS — литерал IPv6; **без `-6`**, иначе локальный listener тоже станет
  IPv6-only и `127.0.0.1` не забиндится);
- проверено: `curl --socks5-hostname 127.0.0.1:17891 https://api.ipify.org` →
  IP VPS (152.234.218.18);
- watchdog: `contrib/vkteams-windows/vkteams-home-watchdog.py` (Python 3, только
  stdlib) + cron у пользователя:
  ```
  @reboot sleep 30; /usr/bin/python3 /home/denuwa/vkteams-server/watchdog.py >/dev/null 2>&1
  * * * * * /usr/bin/python3 /home/denuwa/vkteams-server/watchdog.py >/dev/null 2>&1
  ```
  Поднимает ssh-туннель и сервер, если их нет; перезапускает сервер, если
  `/stats` `link != up` дольше 120 с или stats не отвечает.

### Обновление 21.12.2026: liveness-обрыв и пиры

`/stats` не показывает число пиров (`keys` — кумулятивные счётчики с момента
старта), поэтому сторож разбирает `server.err.log`:

- если последняя строка `session closed: id=… reason=liveness` и после неё не
  было `Current peers count: N>0`, сейчас счётчик 0 и прошло ≥180 с —
  перезапустить сервер (лог: `no peers after liveness close … -> restart`);
- обычный `reason=left` и простой без liveness перезапуск не вызывают;
- уже выполненный перезапуск запоминается в `watchdog-state.json`, чтобы не
  перезапускать каждую минуту до прихода клиента.
