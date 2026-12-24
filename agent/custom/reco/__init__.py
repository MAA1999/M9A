from importlib import import_module

RECO_MODULES = (
    "general",
    "bank",
    "event_shop",
    "activity",
    "auto_promotion",
    "auto_trail",
    "combat",
    "compare_numbers",
    "lucidscape",
    "syndrome_of_silence",
    "sos_node_template",
    "critter_crash",
    "close_ad",
    "cosmic_conquest",
    "character",
)


def register_all() -> None:
    for module_name in RECO_MODULES:
        import_module(f"custom.reco.{module_name}")


__all__ = ["register_all"]
