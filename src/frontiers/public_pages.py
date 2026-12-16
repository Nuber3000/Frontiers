"""Indexable bilingual pages. Game translations remain shared with i18n.js."""

from functools import lru_cache
from html import escape
from html.parser import HTMLParser
import json
from pathlib import Path
import re

STATIC = Path(__file__).with_name("static")
PUBLIC_EN: dict[str, str] = {}
SITE_VERIFICATION = {
    "https://frontiersgame.top": {
        "google-site-verification": "JL1tf2tsJsAh_j0kxgBcJQxokhvOtdV8KJqrefXslEo",
        "yandex-verification": "4e5bdf5025660e3b",
    },
}


def verification_values(origin, google="", yandex=""):
    """Public ownership tokens travel with the official site's release image."""
    class MetaValues(HTMLParser):
        def __init__(self):
            super().__init__()
            self.values = {}

        def handle_starttag(self, tag, attrs):
            attrs = dict(attrs)
            if tag == "meta" and attrs.get("content"):
                self.values[attrs.get("name")] = attrs["content"]

    defaults = SITE_VERIFICATION.get(origin, {})
    values = []
    for name, value in (("google-site-verification", google), ("yandex-verification", yandex)):
        value = value.strip()
        if re.match(r"<meta\b", value, re.I):
            parser = MetaValues()
            parser.feed(value)
            value = parser.values.get(name, value).strip()
        values.append(value or defaults.get(name, ""))
    return tuple(values)


def copy(ru: str, en: str) -> str:
    PUBLIC_EN[ru] = en
    return ru


HOME_TITLE = copy("Frontiers — карточная игра онлайн с друзьями и ботом",
                  "Frontiers — Online Card Game with Friends and Bots")
HOME_DESCRIPTION = copy(
    "Играйте в Frontiers бесплатно в браузере: собирайте колоды, выбирайте фракцию и сражайтесь с другом или ботом. Без установки и регистрации.",
    "Play Frontiers free in your browser. Build decks, choose a faction and challenge a friend or a bot. No installation or account required.")
HOME_HEADING = copy("Frontiers — карточная игра для двоих", "Frontiers — a card game for two")
copy("Играть", "Play")
copy("Правила", "Rules")
copy("Руководство новичку", "Beginner's guide")
copy("Об игре", "About the game")
copy("Комнат в сети: —", "Rooms online: —")
copy("Смотреть правила", "Read the rules")
copy("Открыть руководство", "Read the beginner's guide")
copy("Игровой стол Frontiers: три боевые линии и карты в руке", "The Frontiers game board: three combat rows and a hand of cards")


def section(ru_title, en_title, *paragraphs):
    heading = copy(ru_title, en_title)
    return f"<section><h2>{escape(heading)}</h2>" + "".join(
        f"<p>{escape(copy(ru, en))}</p>" for ru, en in paragraphs) + "</section>"


ABOUT_CONTENT = (
    section("Карточные дуэли прямо в браузере", "Card duels in your browser",
            ("Frontiers — бесплатная стратегическая карточная игра для двух игроков. Выберите фракцию и лидера, соберите колоду и побеждайте в раундах, сохраняя карты для решающего хода.",
             "Frontiers is a free strategy card game for two players. Choose a faction and leader, build a deck and win rounds while saving cards for the decisive play."),
            ("Игра запускается на компьютере и телефоне без установки и создания аккаунта. Для начала достаточно ввести имя. Без входа колоды и история сохраняются в этом браузере. В аккаунте они доступны и на других устройствах.",
             "Play on a computer or phone without installing anything or creating an account. Enter a name to get started. As a guest, decks and match history stay in this browser. Sign in to access them on other devices."))
    + section("Играйте с другом, соперником или ботом", "Play with a friend, an opponent or a bot",
              ("Создайте комнату и отправьте другу ссылку-приглашение. Или нажмите «Найти соперника», чтобы встать в очередь на матч с другим игроком.",
               "Create a room and send a friend an invitation link. Or choose Find opponent to join the queue for a match with another player."),
              ("Для самостоятельной игры доступен бот с тремя уровнями сложности. Он работает в вашем браузере и не видит закрытые карты. Интерактивное обучение поможет собрать первую колоду и освоить игровой стол.",
               "For solo play, choose a bot with one of three difficulty levels. It runs in your browser and cannot see hidden cards. The interactive tutorial helps you build your first deck and learn the board."))
    + section("Одна рука — на весь матч", "One hand for the entire match",
              ("Размещайте отряды на трёх боевых линиях: ближний бой, дальний бой и осада. Используйте погоду, шпионов, лекарей и способности лидеров. Погода влияет на обе стороны, поэтому сильная карта может изменить весь раунд.",
               "Deploy units across three combat rows: melee, ranged and siege. Use weather, spies, medics and leader abilities. Weather affects both sides, so a well-timed card can change the whole round."),
              ("Пас завершает ваши ходы до конца раунда. Иногда выгоднее уступить раунд и сохранить карты: обычного добора между раундами нет, а матч заканчивается, когда у игрока не остаётся жетонов жизни.",
               "Passing ends your turns for the round. Sometimes it is better to give up a round and save cards: there is no regular draw between rounds, and the match ends when a player runs out of life tokens."))
    + section("Пять фракций с разными подходами к победе", "Five factions with different paths to victory",
              ("Бургундия добирает карту за выигранный раунд. Широн побеждает при равной силе против другой фракции. Сконе возвращает отряды из сброса в третьем раунде. Эллифарн начинает с увеличенной рукой и расширенной заменой карт. Удул Сурэг восстанавливает способность лидера каждый раунд и сохраняет случайный отряд на следующий.",
               "Burgundy draws a card after winning a round. Shiron wins tied scores against another faction. Skone brings discarded units back in the third round. Ellifarn starts with a larger hand and more redraws. Udul Sureg refreshes its leader ability each round and retains a random unit for the next."))
    + '<figure><img src="/static/images/common/game-preview.jpg" width="1366" height="768" loading="lazy" decoding="async" alt="Игровой стол Frontiers: три боевые линии и карты в руке"><figcaption>'
    + escape(copy("Игровой стол: следите за силой рядов и запасом карт.", "The game board: watch row strength and the cards you have left.")) + '</figcaption></figure>'
    + section("Нужна ли регистрация и можно ли играть бесплатно?", "Do I need an account, and is it free?",
              ("Регистрация не требуется, все доступные фракции и карты открыты для игры бесплатно. Достаточно браузера и подключения к сайту. Первый запуск бота и обучения загружает локальный игровой движок и может занять больше времени.",
               "No account is required, and all available factions and cards are free to play. You need a browser and a connection to the site. Starting a bot game or tutorial for the first time downloads the local game engine and may take longer."))
)

RULES_TITLE = copy("Правила Frontiers — колода, ходы и победа в раундах", "Frontiers Rules — Decks, Turns and Winning Rounds")
RULES_DESCRIPTION = copy("Узнайте правила Frontiers: сборка колоды, замена карт, боевые линии, пас, погода и победа в карточной дуэли.", "Learn the rules of Frontiers: deck building, redraws, combat rows, passing, weather and winning a card duel.")
RULES_CONTENT = (
    section("Колода и подготовка", "Decks and preparation",
            ("Выберите фракцию и один из вариантов её лидера. В колоде должно быть не меньше 22 отрядов и не больше 10 особых карт, включая погоду; общий предел — 60 карт. Лимиты копий показаны в редакторе. Отряды других фракций добавить нельзя.",
             "Choose a faction and a leader variant. A deck needs at least 22 units and may contain at most 10 special cards, including weather, with a total limit of 60 cards. The deck editor shows copy limits. You cannot add units from other factions."),
            ("Обычно в начале матча вы получаете 10 карт и можете заменить до двух. Эллифарн получает 11 карт, может заменить до четырёх и выбрать первого игрока; если оба выбрали Эллифарн, право выбора определяется случайно.",
             "You normally draw 10 cards at the start and may redraw up to two. Ellifarn draws 11, may redraw up to four and chooses the starting player; if both players choose Ellifarn, the right to choose is decided randomly."))
    + section("Как проходит ход", "Taking a turn",
              ("Игроки ходят по очереди. В свой ход разыграйте одну карту, используйте активную способность лидера или спасуйте. Если карта требует выбрать цель, завершите её действие до следующего хода.",
               "Players take turns. On your turn, play one card, use an active leader ability or pass. If a card needs a target, finish its effect before the next turn."),
              ("Активный лидер обычно используется один раз за матч и занимает ход. Удул Сурэг восстанавливает его способность каждый раунд. Пассивные способности действуют автоматически согласно своему описанию.",
               "An active leader is normally usable once per match and takes a turn. Udul Sureg refreshes its ability each round. Passive abilities work automatically as described."))
    + section("Линии, сила и погода", "Rows, strength and weather",
              ("Отряды размещаются на линиях ближнего боя, дальнего боя и осады. Суммарная сила всех ваших линий определяет результат раунда. Подвижный отряд может выбрать одну из доступных ему линий.",
               "Units are placed in melee, ranged or siege rows. The total strength of all your rows determines the round result. Agile units may choose one of their allowed rows."),
              ("Мороз действует на ближний бой, Туман — на дальний бой, Ливень — на осаду. Шторм затрагивает дальний бой и осаду. Погода общая для обеих сторон и обычно снижает базовую силу обычных отрядов до 1. Ясное небо убирает погоду. Герои невосприимчивы к погоде и усилениям.",
               "Frost affects melee, Fog affects ranged, and Rain affects siege. Storm affects ranged and siege. Weather applies to both sides and normally reduces ordinary units' base strength to 1. Clear Weather removes weather effects. Heroes are unaffected by weather and strength boosts."))
    + section("Способности карт", "Card abilities",
              ("Шпион размещается на стороне соперника и позволяет добрать до двух карт из своей колоды. Лекарь возвращает обычный отряд из вашего сброса. Призыв выводит связанные отряды из руки и колоды. Чучело возвращает свой обычный отряд с поля в руку; так можно забрать и шпиона соперника на вашей стороне.",
               "A spy is placed on the opponent's side and lets you draw up to two cards from your deck. A medic revives an ordinary unit from your discard pile. Muster brings linked units from your hand and deck. A decoy returns an ordinary unit on your side to your hand, including an opponent's spy."),
              ("Казнь уничтожает сильнейшие обычные отряды на обеих сторонах, если их текущая сила одинакова и максимальна. Герои не становятся её целями. Перед розыгрышем читайте описание карты: у отдельных отрядов и фракций есть исключения.",
               "Scorch destroys the strongest ordinary units on both sides when their current strength equals the maximum. Heroes cannot be targeted. Read each card's description before playing: individual units and factions have exceptions."))
    + section("Пас, раунды и победа", "Passing, rounds and victory",
              ("После паса вы больше не ходите в текущем раунде, но соперник может продолжать играть. Когда оба спасовали, сравнивается суммарная сила. Проигравший теряет один из двух жетонов жизни; при ничьей жетон теряют оба. Широн выигрывает равенство против другой фракции.",
               "After passing, you take no more turns that round, but your opponent may keep playing. When both players pass, total strength is compared. The loser loses one of two life tokens; a tie costs both players a token. Shiron wins tied scores against a different faction."),
              ("Игрок без жетонов проигрывает матч. Если последние жетоны закончились у обоих одновременно, матч завершается ничьей. Между раундами поле и погода очищаются с учётом способностей фракций и карт. Обычного добора нет; Бургундия получает карту за победу в раунде.",
               "A player with no life tokens loses the match. If both lose their last token together, the match is a draw. Between rounds, the board and weather are cleared, subject to faction and card abilities. There is no regular draw; Burgundy draws a card after winning a round."))
)

GUIDE_TITLE = copy("Как играть в Frontiers — руководство новичку", "How to Play Frontiers — Beginner's Guide")
GUIDE_DESCRIPTION = copy("Начните играть в Frontiers: обучение, первый матч с ботом, приглашение друга и советы по колоде и пасу.", "Get started with Frontiers: tutorials, your first bot match, inviting friends, deck building and knowing when to pass.")
GUIDE_CONTENT = (
    section("1. Начните с обучения", "1. Start with the tutorial",
            ("На главной странице откройте «Обучение». Интерактивные подсказки проведут вас через выбор фракции, создание колоды и основные действия на поле. Вводное обучение также предлагается перед первой игрой.",
             "Open Tutorial on the home page. Interactive guidance walks you through choosing a faction, building a deck and the main board actions. An introductory tutorial is also offered before your first game."))
    + section("2. Сыграйте с ботом", "2. Try a bot match",
              ("Введите имя, выберите «Играть с ботом» и лёгкую сложность. При первом запуске дождитесь загрузки движка. Выберите фракцию, оставьте готовую колоду и нажмите «Готов к матчу». Бот не видит ваши закрытые карты.",
               "Enter a name, choose Play against bot and select Easy. Wait for the engine to download on the first launch. Choose a faction, keep the preset deck and select Ready to play. The bot cannot see your hidden cards."))
    + section("3. Пригласите друга", "3. Invite a friend",
              ("Нажмите «Создать комнату», скопируйте приглашение и отправьте другу. Он сможет открыть ссылку, ввести своё имя и присоединиться. Для двух игроков на одном компьютере используйте разные браузеры или приватное окно. Оба игрока выбирают колоды и подтверждают готовность.",
               "Choose Create room, copy the invitation and send it to a friend. They can open the link, enter a name and join. For two players on one computer, use different browsers or a private window. Both players choose decks and confirm they are ready."))
    + section("4. Следите за запасом карт", "4. Manage your remaining cards",
              ("Не выкладывайте всю руку ради первого раунда. Перед каждым ходом сравнивайте силу на поле и количество оставшихся карт. Иногда пас при небольшом отставании позволяет сохранить сильные комбинации на следующие раунды.",
               "Do not spend your entire hand just to win the first round. Before each turn, compare board strength and remaining cards. Sometimes passing while slightly behind saves strong combinations for later rounds."),
              ("Изучайте карты перед розыгрышем: шпион усиливает сторону соперника, погода затрагивает обоих игроков, а Казнь может уничтожить ваши собственные отряды. Сильные герои защищены от многих эффектов, но их тоже важно играть вовремя.",
               "Read cards before playing them: a spy adds strength to the opponent, weather affects both players, and Scorch can destroy your own units. Powerful heroes resist many effects, but timing still matters."))
    + section("5. Настройте свою колоду", "5. Customize your deck",
              ("Сначала попробуйте готовые колоды разных фракций. Затем меняйте по несколько карт и проверяйте результат в игре с ботом. Сохраняйте понравившиеся составы в «Мои колоды». Войдите в аккаунт, чтобы видеть колоды и историю на других устройствах. Гостевые данные хранятся в браузере.",
               "Start by trying preset decks from different factions. Then change a few cards at a time and test them against a bot. Save favorites in My decks. Sign in to access decks and history on other devices. Guest data stays in this browser."))
)

ABOUT_TITLE = copy("Об игре Frontiers — карточные дуэли в браузере", "About Frontiers — Card Duels in Your Browser")
ABOUT_DESCRIPTION = copy("Познакомьтесь с Frontiers: бесплатные карточные дуэли, пять фракций, игра с другом и ботом, тактика и скриншот игрового стола.", "Discover Frontiers: free card duels, five factions, friend and bot matches, tactics and a screenshot of the game board.")

PAGES = {"": (HOME_TITLE, HOME_DESCRIPTION, ""),
         "about": (ABOUT_TITLE, ABOUT_DESCRIPTION, ABOUT_CONTENT),
         "rules": (RULES_TITLE, RULES_DESCRIPTION, RULES_CONTENT),
         "guide": (GUIDE_TITLE, GUIDE_DESCRIPTION, GUIDE_CONTENT)}


@lru_cache(maxsize=1)
def translations():
    # Keep the first Object.freeze argument in i18n.js a JSON object; tested below.
    script = (STATIC / "i18n.js").read_text(encoding="utf-8")
    game, _ = json.JSONDecoder().raw_decode(script.split("Object.freeze(", 1)[1])
    return {**game, **PUBLIC_EN}


class EnglishHTML(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.raw = False

    def handle_starttag(self, tag, attrs):
        raw = self.get_starttag_text()
        def attribute(match):
            key, quote, value = match.groups()
            return f"{key}={quote}{escape(translations().get(value, value), quote=True)}{quote}"
        raw = re.sub(r'(aria-label|placeholder|alt)=(\"|\x27)(.*?)\2', attribute, raw)
        self.parts.append(raw)
        if tag in {"script", "style"}:
            self.raw = True

    def handle_endtag(self, tag):
        self.parts.append(f"</{tag}>")
        if tag in {"script", "style"}:
            self.raw = False

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)

    def handle_data(self, data):
        if self.raw:
            self.parts.append(data)
        else:
            source = data.strip()
            self.parts.append(escape(data.replace(source, translations().get(source, source)), quote=False) if source else data)

    def handle_comment(self, data):
        self.parts.append(f"<!--{data}-->")

    def handle_decl(self, decl):
        self.parts.append(f"<!{decl}>")


def localized(markup, language):
    if language == "ru":
        return markup
    parser = EnglishHTML()
    parser.feed(markup)
    return "".join(parser.parts)


def page_path(language, page=""):
    return f"/{language}/" + page


def navigation(language, landing=False):
    links = (("about", "Об игре"), ("rules", "Правила"), ("guide", "Руководство новичку"))
    if not landing:
        links = (("", "Играть"), *links)
    return '<nav class="public-nav" aria-label="Frontiers">' + "".join(
        f'<a data-local-path="{page}" href="{page_path(language, page)}">{label}</a>'
        for page, label in links) + '</nav>'


def standard_controls():
    """Use the game's actual controls and sound dialog on the public pages too."""
    template = (STATIC / "index.html").read_text(encoding="utf-8")
    controls = re.search(r'<div id="display-controls".*?</div>', template, re.S).group()
    dialog = re.search(r'<dialog id="sound-dialog".*?</dialog>', template, re.S).group()
    return controls, dialog


def metadata(language, page, origin, google="", yandex=""):
    title, description, _ = PAGES[page]
    if language == "en":
        title, description = PUBLIC_EN[title], PUBLIC_EN[description]
    url = origin + page_path(language, page)
    image_name = "social-preview-ru.jpg" if language == "ru" else "social-preview.jpg"
    image = origin + "/static/images/common/" + image_name
    image_alt = "Frontiers — карточные дуэли" if language == "ru" else "Frontiers — Card duels"
    tags = [f'<title>{escape(title)}</title>',
            f'<meta name="description" content="{escape(description, quote=True)}">',
            f'<link rel="canonical" href="{url}">']
    for lang in ("ru", "en"):
        tags.append(f'<link rel="alternate" hreflang="{lang}" href="{origin}{page_path(lang, page)}">')
    tags.append(f'<link rel="alternate" hreflang="x-default" href="{origin + "/" if not page else origin + page_path("en", page)}">')
    values = {"og:type": "website", "og:site_name": "Frontiers", "og:title": title,
              "og:description": description, "og:url": url, "og:locale": "ru_RU" if language == "ru" else "en_US",
              "og:image": image, "og:image:width": "1200", "og:image:height": "630", "og:image:alt": image_alt,
              "twitter:card": "summary_large_image", "twitter:title": title, "twitter:description": description, "twitter:image": image, "twitter:image:alt": image_alt}
    for name, value in values.items():
        attr = "property" if name.startswith("og:") else "name"
        tags.append(f'<meta {attr}="{name}" content="{escape(value, quote=True)}">')
    for name, value in (("google-site-verification", google), ("yandex-verification", yandex)):
        if value:
            tags.append(f'<meta name="{name}" content="{escape(value, quote=True)}">')
    schema = {"@context": "https://schema.org", "@type": "VideoGame" if not page else "WebPage",
              "name": "Frontiers" if not page else title, "url": url, "description": description,
              "inLanguage": language, "image": image}
    if not page:
        schema.update(genre=["Strategy", "Card game"], gamePlatform="Web browser",
                      applicationCategory="Game", operatingSystem="Any",
                      isAccessibleForFree=True, numberOfPlayers={"@type": "QuantitativeValue", "minValue": 1, "maxValue": 2})
    tags.append('<script type="application/ld+json">' + json.dumps(schema, ensure_ascii=False).replace("<", "\\u003c") + '</script>')
    return "\n".join(tags)


@lru_cache(maxsize=24)
def render_page(language, page, origin, google="", yandex=""):
    head = metadata(language, page, origin, google, yandex)
    nav = navigation(language, landing=not page)
    if not page:
        markup = (STATIC / "index.html").read_text(encoding="utf-8")
        markup = markup.replace("<!-- SEO_HEAD -->", head)
        # Ship only the short home copy; articles and their translations live on their own URLs.
        home_translations = {text: PUBLIC_EN[text] for text in (HOME_TITLE, HOME_DESCRIPTION, HOME_HEADING,
                             "Играть", "Об игре", "Правила", "Руководство новичку", "Комнат в сети: —")}
        markup = markup.replace("<!-- SEO_TRANSLATIONS -->", '<script id="public-translations" type="application/json">' + json.dumps(home_translations, ensure_ascii=False).replace("<", "\\u003c") + '</script>')
        markup = markup.replace("<!-- SEO_NAV -->", nav)
        markup = markup.replace('data-local-path="" href="/"', f'data-local-path="" href="{page_path(language)}"')
    else:
        controls, sound_dialog = standard_controls()
        labels = ("Настройки звука", "Включить эффекты", "Выключить эффекты", "Включить музыку",
                  "Выключить музыку", "На весь экран", "Выйти из полноэкранного режима",
                  "Выйти из полноэкранного режима (Esc)")
        control_translations = {text: translations().get(text, text) for text in labels} if language == "en" else {}
        control_data = '<script id="public-controls-translations" type="application/json">' + json.dumps(control_translations, ensure_ascii=False).replace("<", "\\u003c") + '</script>'
        title = {"about": "Об игре", "rules": "Правила", "guide": "Руководство новичку"}[page]
        markup = ('<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
                  '<meta name="theme-color" content="#241719"><link rel="icon" href="/static/images/common/favicon.svg" type="image/svg+xml">'
                  + head + control_data + '<link rel="stylesheet" href="/static/public.css"><script src="/static/sound.js" defer></script><script src="/static/public-navigation.js" defer></script><script src="/static/offline.js" defer></script></head><body class="public-page">'
                  f'<header class="public-header"><a class="public-brand" href="{page_path(language)}">FRONTIERS</a>'
                  + controls + '</header>'
                  '<main class="public-content">' + nav + f'<h1>{title}</h1>' + PAGES[page][2] + nav + '</main>'
                  '<footer>Frontiers · <a href="https://t.me/Nuber3000" rel="noopener noreferrer">Tg @Nuber3000</a></footer>' + sound_dialog + '</body></html>')
    markup = localized(markup, language)
    if page:
        markup = markup.replace("</head>", '<link rel="manifest" href="/static/app.webmanifest">\n<link rel="apple-touch-icon" href="/static/images/common/app-icon-black.png" sizes="1024x1024">\n<meta name="apple-mobile-web-app-capable" content="yes">\n<meta name="apple-mobile-web-app-title" content="Frontiers">\n<meta name="apple-mobile-web-app-status-bar-style" content="default">' + "</head>")
    return markup.replace('<html lang="ru">', f'<html lang="{language}" data-page-language="{language}">')
