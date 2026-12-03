from copy import deepcopy
import unittest

from frontiers.cards import CombatRow as Row
from frontiers.catalog import CATALOG, LEADERS, validate_deck
from frontiers.engine import Game, RuleError
from frontiers.shiron import SHIRON_DECK
from frontiers.udul import UDUL_DECK
from test_engine import fixture, put, play


class UdulExpansionTests(unittest.TestCase):
    def test_decoy_preset_and_four_scorch_custom_deck(self):
        self.assertEqual(UDUL_DECK.count('decoy'), 3)
        for key in LEADERS:
            if key.startswith('udul_'):
                validate_deck(UDUL_DECK, key)
                validate_deck([k for k in UDUL_DECK if k != 'decoy'] + ['scorch']*3, key)
        game=fixture(['decoy'], ['knight'], 'udul_rite')
        target=put(game,0,'udul_healer')
        hero=put(game,0,'udul_hero_warlord')
        self.assertFalse(any(m.get('target_id') == hero.id for m in game.legal_moves(0)))
        game=play(game,0,'decoy',target=target)
        self.assertIn(target.id,[c.id for c in game.players[0].hand])
        self.assertEqual([p.card.key for p in game.players[0].board],['decoy','udul_hero_warlord'])

    def test_sacrifice_random_draw_skips_spies_and_keeps_secret(self):
        results=set()
        for seed in range(12):
            game=fixture(['udul_mauler'],['knight'],'udul_sacrifice')
            game.rng.seed(seed)
            game.players[0].deck=[game._new_card(k) for k in ('spy_scribe','udul_hero_warlord','decoy')]
            game=game.act(0,{'type':'leader'},game.version)
            card=game.players[0].hand[0]
            move={'type':'choose','card_id':card.id}
            self.assertIn(move,game.legal_moves(0))
            again=deepcopy(game).act(0,move,game.version)
            game=game.act(0,move,game.version)
            self.assertEqual(game.players[0].hand,again.players[0].hand)
            self.assertIsNone(game.selection)
            self.assertEqual(game.turn,1)
            self.assertEqual([c.key for c in game.players[0].discard],['udul_mauler'])
            results.add(game.players[0].hand[0].key)
            self.assertFalse(any('Громар' in event for event in game.view(1)['events']))
        self.assertEqual(results,{'udul_hero_warlord','decoy'})

    def test_sacrifice_with_empty_deck_still_discards_one(self):
        game=fixture(['frost'],['knight'],'udul_sacrifice')
        game=game.act(0,{'type':'leader'},game.version)
        game=game.act(0,{'type':'choose','card_id':game.players[0].hand[0].id},game.version)
        self.assertEqual([c.key for c in game.players[0].discard],['frost'])
        self.assertFalse(game.players[0].hand)
        self.assertIsNone(game.selection)

    def test_nullify_rounds_one_two_three_for_both_sides(self):
        for side in (0,1):
            decks=[SHIRON_DECK,UDUL_DECK];leaders=['shiron_nullify','udul_rite']
            if side==0:decks.reverse();leaders.reverse()
            game=Game.create(['A','B'],decks,leaders,seed=8)
            game.phase='playing'
            for number,blocked in ((1,True),(2,False),(3,True)):
                self.assertEqual(game.round_number,number)
                game.turn=side
                self.assertEqual(game.players[side].leader_blocked,blocked)
                self.assertEqual({'type':'leader'} in game.legal_moves(side),not blocked)
                if number==3:break
                # Split the first two wins to reach a real third round.
                for player in game.players:
                    player.board.clear();player.passed=False
                put(game,side if number==1 else 1-side,'champion')
                game.players[1-side].passed=True
                game=game.act(side,{'type':'pass'},game.version)

    def test_resilience_is_passive_and_saves_two_without_retrigger(self):
        for count in (0,1,2,4):
            game=fixture(['udul_mauler'],['knight'],'udul_resilience','shiron_nullify')
            game._sync_leader_blocks()
            self.assertFalse(game.players[0].leader_blocked)
            self.assertNotIn({'type':'leader'},game.legal_moves(0))
            with self.assertRaises(RuleError):game.act(0,{'type':'leader'},game.version)
            keys=('udul_healer','udul_hero_warlord','udul_soulbinder','udul_spears')[:count]
            cards=[put(game,0,key) for key in keys]
            game.players[0].discard.append(game._new_card('udul_engine'))
            game.players[1].passed=True
            game=game.act(0,{'type':'pass'},game.version)
            self.assertEqual(game.round_number,2)
            self.assertEqual(len(game.players[0].board),min(2,count))
            self.assertTrue({c.card.id for c in game.players[0].board} <= {c.id for c in cards})
            self.assertFalse(game.pending)
            self.assertTrue(game.players[0].leader_used)
            self.assertFalse(game.players[0].leader_blocked)

    def test_new_unit_roles(self):
        game=fixture(['udul_gate_guard'],['knight'],'udul_rite')
        ally=put(game,0,'udul_spears')
        game=play(game,0,'udul_gate_guard')
        self.assertEqual(game.strengths(0)[ally.id],5)
        game=fixture(['udul_ash_archers'],['knight'],'udul_rite')
        game.players[0].deck=[game._new_card('udul_ash_archers') for _ in range(2)]
        game=play(game,0,'udul_ash_archers')
        self.assertEqual(len(game.players[0].board),3)
        for row in (Row.MELEE,Row.RANGED):
            game=fixture(['udul_warg_rider'],['knight'],'udul_rite')
            game=play(game,0,'udul_warg_rider',row)
            self.assertEqual(game.players[0].board[0].row,row)
        game=fixture(['udul_soulbinder'],['knight'],'udul_rite')
        game=play(game,0,'udul_soulbinder')
        self.assertFalse(game.pending)
        self.assertEqual(game.total(0),14)
        game=fixture(['udul_ancestor_standard'],['knight'],'udul_rite')
        ally=put(game,0,'udul_hunters')
        game=play(game,0,'udul_ancestor_standard')
        self.assertEqual(game.strengths(0)[ally.id],10)


if __name__=='__main__':unittest.main()
