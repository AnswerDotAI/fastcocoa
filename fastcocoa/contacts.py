"Contacts, pythonified as you import from it"
import Contacts

from fastcocoa import modattr


def __getattr__(n): return modattr(Contacts, n)
