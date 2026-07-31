"AppKit, pythonified as you import from it"
import AppKit

from fastcocoa import modattr


def __getattr__(n): return modattr(AppKit, n)
