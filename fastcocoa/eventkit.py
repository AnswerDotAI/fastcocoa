"EventKit, pythonified as you import from it"
import EventKit

from fastcocoa import modattr


def __getattr__(n): return modattr(EventKit, n)
