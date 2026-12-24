import unittest
from frontiers.cards import CombatRow as Row
from frontiers.catalog import CATALOG, validate_deck
from frontiers.engine import WeatherEffect
from frontiers.udul import UDUL_DECK
from test_engine import fixture, put, play


class EnsoulmentTests(unittest.TestCase):
    def game(self, enemy_turn=False):
        game=fixture(['scorch','udul_mauler'], ['scorch','knight'], 'udul_souls')
        witch=put(game,0,'udul_soulbinder')
        game.weather=[WeatherEffect(0,'rain')]
        game.players[0].discard=[game._new_card(k) for k in ('udul_spears','udul_drummer','udul_hero_warlord','spy_scribe')]
        for _ in range(3):put(game,1,'knight')
        game.turn=int(enemy_turn)
        return game,witch.id

    def revive(self,game):
        move=next(m for m in game.legal_moves(0) if m['type']=='choose')
        self.assertNotIn(move['card_id'],[c.id for c in game.players[0].discard if CATALOG[c.key].hero or 'spy' in CATALOG[c.key].abilities])
        return game.act(0,move,game.version)

    def test_own_execution_immediate_and_repeats(self):
        game,_=self.game()
        game=play(game,0,'scorch')
        self.assertEqual((game.turn,game.pending[0]),(0,'Одухотворение'))
        self.assertEqual(game.players[0].board[0].ensoulment_souls,0)
        self.assertEqual(game.players[0].souls,3)  # Independent leader counter.
        game=self.revive(game)
        self.assertEqual(game.turn,1)
        game.turn=0
        game.players[0].hand.append(game._new_card('scorch'))
        for _ in range(3):put(game,1,'knight')
        game=play(game,0,'scorch')
        self.assertEqual(game.pending,['Одухотворение'])
        game=self.revive(game)
        self.assertFalse(game.pending)
        self.assertEqual(game.turn,1)

    def test_enemy_execution_defers_and_preserves_normal_turn(self):
        game,_=self.game(True)
        game=play(game,1,'scorch')
        self.assertEqual(game.turn,0)
        self.assertEqual(game.pending,['Одухотворение'])
        self.assertEqual(game.round_resume_turn,0)
        game=self.revive(game)
        self.assertEqual(game.turn,0)
        self.assertIsNone(game.round_resume_turn)
        game=play(game,0,'udul_mauler')
        self.assertEqual(game.turn,1)

    def test_no_targets_resets_and_only_opposing_deaths_count(self):
        game,witch=self.game()
        game.players[0].discard.clear()
        own=[put(game,0,'udul_horde') for _ in range(3)]
        game._execute_units({c.id for c in own}, executor=0)
        self.assertEqual(game.players[0].board[0].ensoulment_souls,0)
        game.players[0].discard.clear()
        game._execute_units({c.card.id for c in game.players[1].board}, executor=0)
        game._finish_action(0)
        self.assertFalse(game.pending)
        self.assertEqual(game.players[0].board[0].ensoulment_souls,0)
        game.players[0].discard.append(game._new_card('udul_spears'))
        game.turn=0
        game._finish_action(0)
        self.assertFalse(game.pending)

    def test_incoming_enemy_spy_counts_once_for_both_sides_and_hero_spies(self):
        for side in (0,1):
            for spy_key in ('spy_scribe','shiron_spy_hero'):
                with self.subTest(side=side,spy=spy_key):
                    game=fixture(['udul_mauler'],['udul_mauler'],'udul_souls','udul_souls')
                    for actor in (0,1):put(game,actor,'udul_soulbinder')
                    enemy=1-side
                    game.players[enemy].leader='shiron_levy'
                    game.players[enemy].hand=[game._new_card(spy_key)]
                    game.players[enemy].deck=[game._new_card('knight') for _ in range(2)]
                    game.turn=enemy
                    game=play(game,enemy,spy_key)
                    self.assertEqual(game.players[side].board[0].ensoulment_souls,1)
                    self.assertEqual(game.players[enemy].board[0].ensoulment_souls,0)
                    self.assertEqual(game.players[side].souls,1)
                    self.assertEqual(game.players[enemy].souls,0)
                    self.assertEqual(len(game.players[enemy].hand),2)
                    self.assertEqual(len(game.scorched),1)

    def test_spy_third_soul_revives_at_start_and_keeps_regular_action(self):
        game=fixture(['udul_mauler'],['spy_scribe','knight'],'udul_souls')
        put(game,0,'udul_soulbinder')
        game.players[0].board[0].ensoulment_souls=2
        game.players[0].discard=[game._new_card('udul_spears')]
        game.turn=1
        game=play(game,1,'spy_scribe')
        self.assertEqual(game.pending,['Одухотворение'])
        self.assertEqual(game.turn,0)
        self.assertEqual(game.players[0].board[0].ensoulment_souls,0)
        game=self.revive(game)
        self.assertEqual(game.turn,0)
        self.assertFalse(game.pending)
        game=play(game,0,'udul_mauler')
        self.assertEqual(game.turn,1)

    def test_spy_third_soul_resets_without_reviving_the_spy(self):
        game=fixture(['udul_mauler'],['spy_scribe','knight'],'udul_rite')
        put(game,0,'udul_soulbinder')
        game.players[0].board[0].ensoulment_souls=2
        game.turn=1
        game=play(game,1,'spy_scribe')
        self.assertEqual(game.players[0].board[0].ensoulment_souls,0)
        self.assertFalse(game.pending)
        self.assertFalse(game._medic_targets(0))

    def test_partial_counter_and_no_target_reset_on_enemy_turn(self):
        game,witch=self.game(True)
        game.players[0].discard.clear()
        victims=[c.card.id for c in game.players[1].board]
        game._execute_units(set(victims[:2]), executor=0)
        self.assertEqual(game.players[0].board[0].ensoulment_souls,2)
        game._execute_units({victims[2]}, executor=0)
        self.assertEqual(game.players[0].board[0].ensoulment_souls,0)
        self.assertFalse(game.pending)
        game,witch=self.game(True)
        game.players[0].discard.clear()
        game=play(game,1,'scorch')
        self.assertFalse(game.pending)
        self.assertEqual(game.players[0].board[0].ensoulment_souls,0)

    def test_killed_witch_does_not_trigger_and_new_witch_starts_empty(self):
        game,witch=self.game()
        game._execute_units({witch} | {c.card.id for c in game.players[1].board}, executor=0)
        game._finish_action(0)
        self.assertFalse(game.pending)
        game.turn=0
        game.players[0].hand.append(game._new_card('udul_soulbinder'))
        game=play(game,0,'udul_soulbinder')
        self.assertFalse(game.pending)
        self.assertEqual(game.players[0].board[0].ensoulment_souls,0)

    def test_two_witches_each_receive_souls_and_keep_turn_until_both_choices(self):
        game,_=self.game()
        put(game,0,'udul_soulbinder')
        game=play(game,0,'scorch')
        game=self.revive(game)
        self.assertEqual(game.pending,['Одухотворение'])
        game=self.revive(game)
        self.assertFalse(game.pending)
        self.assertEqual(game.turn,1)

    def test_muster_links_both_directions_and_ram_copy_limit(self):
        self.assertEqual(CATALOG['udul_soulbinder'].copies,1)
        with self.assertRaises(ValueError):validate_deck(UDUL_DECK+['udul_soulbinder'],'udul_rite')
        self.assertEqual(CATALOG['udul_siege_ram'].copies,1)
        validate_deck(UDUL_DECK,'udul_rite')
        with self.assertRaises(ValueError):validate_deck(UDUL_DECK+['udul_siege_ram'],'udul_rite')
        for key,other in (('udul_siege_ram','udul_ash_archers'),('udul_ash_archers','udul_siege_ram')):
            game=fixture([key],['knight'],'udul_rite')
            game.players[0].deck=[game._new_card(other)]
            game=play(game,0,key)
            self.assertCountEqual([c.card.key for c in game.players[0].board],[key,other])
            self.assertEqual({c.row for c in game.players[0].board},{Row.MELEE,Row.RANGED})
        game=fixture(['udul_gate_guard'],['knight'],'udul_rite')
        game.players[0].deck=[game._new_card('udul_gate_guard') for _ in range(2)]
        game=play(game,0,'udul_gate_guard')
        self.assertEqual([game.strengths(0)[c.card.id] for c in game.players[0].board],[5,5,5])
