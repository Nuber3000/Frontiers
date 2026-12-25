"""Differential replay. Both runtimes must preserve every private game field."""

import json
import random
import subprocess
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from frontiers.catalog import DECKS, LEADERS
from frontiers.engine import Game
from frontiers.telegram_backend import dump_game, load_game


@contextmanager
def worker():
    process = subprocess.Popen(
        ["node", str(Path(__file__).with_name("serverless_engine.mjs"))],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )
    try:

        def play(game, side, action, ids):
            process.stdin.write(
                json.dumps(
                    {
                        "game": dump_game(game),
                        "side": side,
                        "action": action,
                        "version": game.version,
                        "ids": ids,
                    }
                )
                + "\n"
            )
            process.stdin.flush()
            result = json.loads(process.stdout.readline())
            if "error" in result:
                raise RuntimeError(result)
            return result["game"]

        yield play
    finally:
        process.stdin.close()
        process.wait(timeout=10)
        process.stdout.close()


def run():
    rng = random.Random(652)
    leaders = list(LEADERS)
    count = 0
    with worker() as remote:
        for seed in range(60):
            chosen = [
                leaders[seed % len(leaders)],
                leaders[(seed * 7 + 3) % len(leaders)],
            ]
            decks = [
                next(
                    preset["cards"]
                    for preset in DECKS.values()
                    if preset["faction"] == LEADERS[key]["faction"]
                )
                for key in chosen
            ]
            game = Game.create(["First", "Second"], decks, chosen, seed=seed)
            for step in range(160):
                if game.phase == "finished":
                    break
                side = step if step < 2 else game.turn
                moves = [m for m in game.legal_moves(side) if m["type"] != "concede"]
                if not moves:
                    break
                action = rng.choice(moves)
                if step < 2 and game.players[side].hand:
                    action = {
                        **action,
                        "card_ids": [c.id for c in game.players[side].hand[:2]],
                    }
                ids = [f"{seed:08x}{step:08x}{i:016x}" for i in range(64)]
                cloud = remote(game, side, action, ids)
                pool = iter(ids)
                with patch(
                    "frontiers.engine.uuid.uuid4",
                    side_effect=lambda pool=pool: type("ID", (), {"hex": next(pool)})(),
                ):
                    expected = game.act(side, action, game.version)
                local = json.loads(json.dumps(dump_game(expected)))
                if local != cloud:
                    for key in local:
                        if local[key] != cloud.get(key):
                            print(
                                "DIFF",
                                seed,
                                step,
                                chosen,
                                action,
                                key,
                                str(local[key])[:400],
                                str(cloud.get(key))[:400],
                            )
                    raise AssertionError("Engine mismatch")
                game = load_game(cloud)
                count += 1
            assert game.phase == "finished", (seed, chosen, game.phase)
    print("PASS", count, "moves across 60 complete games and all leader variants")


if __name__ == "__main__":
    run()
