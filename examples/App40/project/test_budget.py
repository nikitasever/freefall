import unittest
from budget import balance
class TestBudget(unittest.TestCase):
    def test_difference(self):
        self.assertEqual(balance(7500,6200),1300)
