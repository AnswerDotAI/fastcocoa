"Photos, pythonified as you import from it"
import Photos

from fastcocoa import modattr


def __getattr__(n): return modattr(Photos, n)
