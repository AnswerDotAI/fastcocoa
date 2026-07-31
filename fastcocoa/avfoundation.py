"AVFoundation, pythonified as you import from it"
import AVFoundation

from fastcocoa import modattr


def __getattr__(n): return modattr(AVFoundation, n)
