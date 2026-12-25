# Telegram Serverless

## Что размещено в Telegram

Папка telegram содержит отдельный проект @tgcloud/cli 0.3.0 для @frontiers_game.
Бот отвечает на /start и /play. Для регистрации бот получает от Frontiers
одноразовый код и отправляет его только в личный чат пользователя Telegram.
Код привязан к запросу регистрации в браузере, действует пять минут и допускает
пять неверных попыток. Пароль не передаётся боту или игровому обработчику.
Один Telegram ID подтверждает один новый аккаунт. Старые аккаунты входят по паролю.

На https://app9040447466.tgcloud.ai/telegram размещается тот же игровой интерфейс,
изображения и звуки. ZIP-архив локальной среды Python не принимается облачным
хостингом. Среда для игры с ботом и обучения загружается с frontiersgame.top,
а локальные правила — из облачной сборки. API аккаунтов, общая очередь и WebSocket находятся на
frontiersgame.top. Разрешён только точный облачный origin, cookie передаются с
Secure, HttpOnly и SameSite=None. В Telegram Web и браузерах с запретом сторонних
cookie необходима проверка. По старому адресу frontiersgame.top/telegram работает
тот же интерфейс. Его вызовы SDK проходят через /api/session и /api/play на
облачные endpoints, что позволяет использовать cookie своего домена.

Первые FRONTIERS_PLATFORM_WAIT_SECONDS секунд поиск идёт внутри своей платформы,
затем на обеих. При одновременном выборе приоритет получает своя платформа.
Два подтверждённых пользователя Telegram получают backend=serverless. Облачный
обработчик проверяет ctx.initData.user и запрашивает закрытый снимок матча
у координатора по приватному ключу. Клиенту не передаются рука противника
и состояние случайного генератора.

Ход вычисляется в V8 Telegram. Координатор принимает результат по одноразовой
квитанции и ожидаемой версии. Повторный ответ не начисляет рейтинг повторно.
Если облачный запрос прервался, клиент сначала проверяет текущую версию
и при необходимости продолжает партию на основном сервере. Смешанная пара
Telegram–браузер играет на основном сервере. Приватные комнаты также остаются там.

## Правила игры

tools/build-serverless.py экспортирует методы авторитетного Python-движка,
каталог и определения фракций в telegram/tgcloud/lib/rules.js.
JavaScript-обработчик выполняет только эти заранее собранные правила.
Объекты исходного кода от клиента не принимаются. Отпечаток сборки проверяется
координатором, поэтому разные версии движка не смешиваются.

Проверка tests/check_serverless_engine.py сравнивает каждый закрытый снимок,
руки, случайный генератор, события и эффекты после ходов Python и JavaScript
на 60 полных матчах со всеми вариантами лидеров. Контрольная партия
tasks/checkEngine проверяет исполнение в настоящей среде Telegram.

## Подключение и выпуск

1. В BotFather включите Serverless для @frontiers_game и получите CLI Access token.
   В папке telegram выполните npm ci, затем npm run login. Ключ вводите только
   в терминале. CLI хранит его в исключённой из Git папке .tgcloud.
2. Выполните python tools/connect-serverless.py. Через настроенный SSH
   frontiers-admin он создаёт приватный ключ связи с VPS и файл
   telegram/tgcloud/lib/connection.js, исключённый из Git. Боевой режим остаётся
   выключен. Приватные override-файлы и backups нельзя публиковать.
3. Проверьте тесты и выпустите основной образ штатным tools/deploy-release.py.
   Перейдите в telegram и выполните npm run deploy. Сборка включает интерфейс
   и все файлы tgcloud. Миграция облачной базы не нужна, аккаунты остаются в SQLite
   координатора. Не запускайте Python-сервис getUpdates для этого же бота.
4. В папке telegram выполните npx tgcloud run tasks/checkConnection и
   npx tgcloud run tasks/checkEngine. Должны появиться compatible=true и passed=10.
5. В корне выполните python tools/connect-serverless.py --activate, затем
   python tools/deploy-release.py --remote --reconfigure <SHA текущего образа>.
   Скрипт дождётся завершения игр, сделает резервную копию и применит настройки.
6. Проверьте настоящую регистрацию, /play и матч в Telegram iOS/Android/Desktop.
   tasks/configureMenu устанавливает кнопку меню бота на облачную версию.
   Main Mini App в BotFather также можно направить на облачный адрес.

После изменения правил публикуйте оба компонента одной версии. Сначала
основной сервер, затем npm run deploy. Во время несовпадения версий облачные
ходы отклоняются и матч может продолжиться на основном сервере.
npm run status показывает состояние, npx tgcloud webhook проверяет управляемый
Telegram webhook. Файлы connection.js и .tgcloud не должны попадать в Git,
логи, клиентскую сборку или описание PR.

## Проверки

~~~powershell
python -m unittest discover -s tests
python tools/build-serverless.py
python tests/check_serverless_engine.py
python tests/browser_serverless.py --browser msedge
~~~

Браузерный сценарий имитирует проверку Telegram ID, использует настоящий
координатор, WebSocket и JavaScript-движок. Контрольный вызов Serverless запускает
те же правила на инфраструктуре Telegram. Для проверки телефонного интерфейса
требуется реальный запуск Mini App.

[Telegram Serverless](https://core.telegram.org/bots/serverless/) ·
[Mini Apps](https://core.telegram.org/bots/webapps)
