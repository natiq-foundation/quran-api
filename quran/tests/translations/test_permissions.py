"""Write-permission coverage for translations routes."""

from quran.tests.permissions import SPECS, build_test_case

for _spec in SPECS:
    if _spec["route"] == "translations":
        globals()[_spec["class_name"]] = build_test_case(_spec, __name__)
