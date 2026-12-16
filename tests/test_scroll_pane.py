"""What `scroll down` moves when a window has more than one pane."""
from freefall.act.ax_table import main_pane, overflows

WINDOW = (488, 220, 1048, 640)
SIDE, CONTENT = (496, 228, 272, 624), (488, 272, 1048, 1386)


def test_content_taller_than_its_window_scrolls():
    assert overflows(CONTENT, WINDOW) and not overflows(WINDOW, WINDOW)


def test_the_hand_on_a_side_list_still_scrolls_the_main_pane():
    assert main_pane([("side", SIDE), ("content", CONTENT)], WINDOW, near=(600, 400)) == "content"


def test_a_narrow_card_beside_a_map_scrolls_and_not_the_map():
    window, card = (448, 78, 1024, 768), (664, 86, 282, 1280)
    assert overflows(card, window)
    assert main_pane([("card", card)], window, near=(1200, 400)) == "card"


def test_of_two_big_panes_the_one_under_the_hand_wins():
    left, right = (488, 220, 500, 640), (990, 220, 546, 640)
    assert main_pane([("left", left), ("right", right)], WINDOW, near=(600, 400)) == "left"


def test_what_is_out_of_view_says_which_way():
    from freefall.act.ax_table import how_far, out_of_view

    assert out_of_view((900, 100, 80, 40), WINDOW) == "above"
    assert out_of_view((900, 1200, 80, 40), WINDOW) == "below"
    assert out_of_view((1700, 500, 80, 40), WINDOW) == "to the side"
    assert how_far((488, 220, 1048, 1386), WINDOW) == 0.0
    assert how_far((488, 220 - 746, 1048, 1386), WINDOW) == 1.0
