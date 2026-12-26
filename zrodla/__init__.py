"""Rejestr źródeł danych: każdy plik .py w tym katalogu (bez "_" na początku) z klasą dziedziczącą
po rdzen.Zrodlo jest wczytywany automatycznie. Wzór nowego źródła: _szablon.py."""
import importlib
import pkgutil
import traceback

from rdzen import Zrodlo

ZRODLA: dict[str, Zrodlo] = {}
BLEDY: dict[str, str] = {}  # moduł -> błąd wczytywania (pokazywany w programie)

for _modul in pkgutil.iter_modules(__path__):
    if _modul.name.startswith("_"):
        continue
    try:
        _m = importlib.import_module(f"{__name__}.{_modul.name}")
    except Exception:
        BLEDY[_modul.name] = traceback.format_exc(limit=3)
        continue
    for _obiekt in vars(_m).values():
        if isinstance(_obiekt, type) and issubclass(_obiekt, Zrodlo) and _obiekt is not Zrodlo and _obiekt.id:
            ZRODLA[_obiekt.id] = _obiekt()
