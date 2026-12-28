"""python3 -m unittest discover tools"""
import unittest

import build


def show(**kw):
    return dict(dict(date="2027-01-30", country="England", bouts=[dict(red="A", blue="B", rounds=12), dict(red="C", blue="D", rounds=10), dict(red="E", blue="F", rounds=6)]), **kw)


def clock(t):
    return t.astimezone(build.UK).strftime("%d %H:%M")


class Estimates(unittest.TestCase):
    def test_uk_show_without_times_uses_the_usual_slot(self):
        start, basis, walks = build.estimate(show())
        self.assertEqual((clock(start), basis, clock(walks[0][0]), walks[0][1]), ("30 19:00", "typical", "30 22:15", "typical"))

    def test_undercard_runs_backwards_from_the_main_event(self):
        _, _, walks = build.estimate(show(start="2027-01-30T18:00", mainWalk="2027-01-30T22:00"))
        self.assertEqual([clock(w) for w, _ in walks], ["30 22:00", "30 21:15", "30 20:40"])

    def test_long_card_is_squeezed_to_fit_after_the_start(self):
        bouts = [dict(red=f"A{i}", blue=f"B{i}", rounds=12) for i in range(9)]
        start, _, walks = build.estimate(show(start="2027-01-30T19:00", mainWalk="2027-01-30T22:00", bouts=bouts))
        self.assertGreater(walks[-1][0], start)
        self.assertEqual(sorted(walks, reverse=True), walks)

    def test_clock_change_night(self):
        # Clocks go forward at 1am on 28 March 2027, so a 4am walk is only 3am GMT.
        _, _, walks = build.estimate(show(date="2027-03-27", country="United States", start="2027-03-28T00:30"))
        self.assertEqual(walks[0][0].astimezone(build.dt.timezone.utc).hour, 3)

    def test_unknown_place_and_time_stays_unknown(self):
        self.assertEqual(build.estimate(show(country=""))[2][0], (None, "typical"))


class Parsing(unittest.TestCase):
    def test_lengths(self):
        for raw, cm in (("6 ft 5 in", 196), ("5 ft 5+1/2 in", 166), ("72 in<ref name=x/>", 183), ("{{convert|68|in|cm|0|abbr=on}}", 173), ("194cm", 194), ("1.79 m", 179), ("", None)):
            self.assertEqual(build.to_cm(raw), cm, raw)

    def test_history_row(self):
        text = """==Boxing record==
===Professional===
{{BoxingRecordSummary
|ko-wins=1
}}
{|class="wikitable"
!No.
|-
|1
|{{yes2}}Win
|1–0
|style="text-align:left;"|[[Some One|Someone]]
|{{abbr|MD|Majority decision}}
|6 (8), {{small|2:59}}
|[[An event|Dec 24, 2026]]
|align=left|{{small|[[Hall]], Leeds}}
|align=left|{{small|Won [[List of WBO champions#Heavyweight|WBO title]]}}
|}
"""
        self.assertEqual(build.history(text), [dict(result="Win", opponent="Someone", method="MD", round="6 (8), 2:59", date="Dec 24, 2026", place="Hall, Leeds", note="Won WBO title")])


if __name__ == "__main__":
    unittest.main()
