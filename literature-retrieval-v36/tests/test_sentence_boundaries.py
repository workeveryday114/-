import sys, pathlib, unittest
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / 'scripts'))
from rank import sentence_ends

def boundaries(text):
    return sorted(set(sentence_ends(text)))

class SentenceBoundaryTests(unittest.TestCase):
    def test_abbreviation_e_g_is_not_a_boundary(self):
        text = 'We used eye tracking (e.g. SR Research). The next sentence is different.'
        self.assertEqual(boundaries(text)[0], text.index(').') + 2)

    def test_decimal_is_not_a_boundary(self):
        text = 'The threshold was 3.5. We then measured eye movements.'
        self.assertEqual(boundaries(text)[0], text.index('5.') + 2)

    def test_et_al_is_not_a_boundary(self):
        text = 'Smith et al. (2020) measured reading. Results followed.'
        self.assertEqual(boundaries(text)[0], text.index('reading.') + len('reading.'))

    def test_fig_and_number_is_not_a_boundary(self):
        text = 'See Fig. 2. We used eye tracking.'
        self.assertEqual(boundaries(text)[0], text.index('2.') + 2)


    def test_us_and_ie_and_vs_are_not_boundaries(self):
        for text, first in [
            ('The U.S. sample was small. We used eye tracking.', 26),
            ('This is i.e. a test. Methods follow.', 20),
            ('Condition A vs. B. We used eye tracking.', 40),
            ('Dr. Smith used eye tracking. Results follow.', 28),
            ('See No. 5. Methods follow.', 10),
        ]:
            self.assertEqual(boundaries(text)[0], first, text)

    def test_chinese_punctuation(self):
        text = '中文第一句。中文第二句！中文第三句？'
        self.assertEqual(boundaries(text), [len('中文第一句。'), len('中文第一句。中文第二句！'), len(text)])

if __name__ == '__main__':
    unittest.main()
