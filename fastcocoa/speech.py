"Speech, pythonified as you import from it"
import Speech

from fastcocoa import modattr


def __getattr__(n): return modattr(Speech, n)
