"Foundation, pythonified as you import from it"
import Foundation

from fastcocoa import modattr


def __getattr__(n): return modattr(Foundation, n)
