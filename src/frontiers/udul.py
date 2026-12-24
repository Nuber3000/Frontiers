"""Удул Сурэг: орда, следующая за шаманом Гауром сквозь миры."""

from frontiers.cards import CombatRow as Row
from frontiers.models import CardDefinition


SOUL_LIMIT = 3


def unit(key, name, strength, row, *, copies=1, abilities=(), hero=False, group=""):
    key = "udul_" + key
    return CardDefinition(key, name, strength=strength, rows=row if isinstance(row, tuple) else (row,),
                          abilities=abilities, hero=hero,
                          copies=copies, faction="udul",
                          group=group or (key if "bond" in abilities or "muster" in abilities else ""))


UDUL_CARDS = [
    unit("mauler", "Крушитель миров", 6, Row.MELEE, copies=3, abilities=("bond",)),
    unit("spears", "Копейщики Чёрной тропы", 5, Row.MELEE, copies=3, abilities=("bond",)),
    unit("horde", "Рубаки Бесчисленной орды", 4, Row.MELEE, copies=4, abilities=("muster",)),
    unit("hunters", "Охотники Пепельного клана", 5, Row.RANGED, copies=3, abilities=("bond",)),
    unit("healer", "Шаманка костяного круга", 3, Row.RANGED, copies=2, abilities=("medic",)),
    unit("drummer", "Барабанщик похода", 2, Row.MELEE, copies=2, abilities=("morale",)),
    unit("engine", "Костяной камнемёт", 7, Row.SIEGE, copies=3, abilities=("bond",)),
    unit("gate_guard", "Стражи костяных врат", 5, Row.MELEE, copies=3, abilities=("muster",)),
    unit("ash_archers", "Стрелки тлеющих степей", 4, Row.RANGED, copies=3, abilities=("muster",), group="udul_ash_archers"),
    unit("warg_rider", "Всадники на пепельных варгах", 6, (Row.MELEE, Row.RANGED), copies=2),
    unit("soulbinder", "Ворожея", 14, Row.SIEGE, abilities=("ensoulment",)),
    unit("siege_ram", "Таран тлеющей степи", 7, Row.MELEE, abilities=("muster",), group="udul_ash_archers"),
    unit("ancestor_standard", "Знаменосец прародителей", 3, Row.RANGED, abilities=("horn",)),
    unit("executioner", "Ургат, палач орды", 7, Row.MELEE, abilities=("scorch_melee",)),
    unit("hero_warlord", "Громар, покоритель миров", 12, Row.MELEE, hero=True),
    unit("hero_huntress", "Шарга, копьё пустошей", 10, Row.RANGED, abilities=("scorch_ranged",), hero=True),
    unit("hero_shaman", "Морга, голос прародителей", 10, Row.RANGED, abilities=("medic",), hero=True),
    unit("hero_scout", "Таруг, идущий сквозь миры", 12, Row.MELEE, abilities=("scorch_melee",), hero=True),
    CardDefinition("udul_portal", "Портал", kind="special", copies=3, faction="udul",
                   description="Призывает из вашей колоды две случайные карты прямо на поле."),
]

UDUL_DECK = (
    ["udul_mauler"] * 3 + ["udul_spears"] * 3 + ["udul_horde"] * 4
    + ["udul_hunters"] * 3 + ["udul_healer"] * 2 + ["udul_drummer"] * 2
    + ["udul_engine"] * 3 + ["udul_executioner", "udul_hero_warlord",
       "udul_hero_huntress", "udul_hero_shaman", "udul_hero_scout"]
    + ["udul_gate_guard", "udul_ash_archers", "udul_warg_rider", "udul_soulbinder",
       "udul_siege_ram", "udul_ancestor_standard"]
    + ["decoy"] * 3 + ["scorch"] + ["udul_portal"] * 3 + ["horn", "frost", "clear"]
)

UDUL_LEADERS = {
    "udul_resilience": {"name": "Орочья стойкость", "description": "Пассивно: при переходе к следующему раунду сохраняет ещё один случайный собственный отряд на столе, включая героя. Вместе с особенностью фракции остаются до двух отрядов; их способности повторно не срабатывают.", "passive": True},
    "udul_rite": {"name": "Обряд", "description": "Выберите любую погодную карту из своей колоды и немедленно сыграйте её."},
    "udul_sacrifice": {"name": "Жертвоприношение", "description": "Сбросьте одну выбранную карту из руки и возьмите одну случайную карту из своей колоды."},
    "udul_necromancy": {"name": "Некромантия", "description": "Верните один выбранный отряд из своего отбоя прямо на поле. Герои и шпионы недоступны. Способности отряда срабатывают."},
    "udul_spirit": {"name": "Боевой дух", "description": "Возьмите командный рог из своей колоды и немедленно установите на выбранную свободную линию."},
    "udul_souls": {"name": "Собиратель душ", "description": "За каждую карту, уничтоженную вашей Казнью, и за каждого автоматически казнённого шпиона вы получаете одну душу. Максимум — три души. Потратьте три души, чтобы взять карту по выбору из своей колоды. Души сразу начинают копиться заново и сохраняются между раундами. Способность можно использовать один раз за раунд."},
}
for key, leader in UDUL_LEADERS.items():
    leader.update(faction="udul", portrait=f"leader_{key}.webp")

UDUL_FACTION = {
    "name": "Удул Сурэг", "leader": "Гаур", "playable": True,
    "description": "Бесчисленная орда орков из перенаселённого мира. Гаур, шаман четвёртого поколения, ведёт её через порталы к новым войнам.",
    "ability": "Способность лидера восстанавливается каждый раунд. Один случайный собственный отряд, включая героя, остаётся на следующий раунд. Все шпионы, попавшие на вашу сторону, немедленно казнятся. Удул Сурэг не может брать, разыгрывать или выбирать шпионов для своих способностей.",
    "emblem": "◉", "default_leader": "udul_rite", "card_limits": {"decoy": 3, "scorch": 4},
    "forbidden_abilities": ["spy"],
}
