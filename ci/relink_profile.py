#!/usr/bin/env python3
"""Read explicit hardware profiles; never infer a safe increase from idle RAM."""
import argparse
import json
import os
from pathlib import Path
import sys


def load_profile(name, *, experimental=False, path=None):
    path = path or Path(__file__).with_name("relink_profiles.json")
    value = json.loads(Path(path).read_text())
    if value.get("schema_version") != 1:
        raise ValueError("unsupported resource profile schema")
    profile = value["profiles"][name]
    if not profile["production_qualified"] and not experimental:
        raise ValueError("experimental resource profile requires explicit qualification mode")
    workers = profile["workers"]
    if type(workers) is not int or workers < 1 or profile["native_threads"] != 1:
        raise ValueError("invalid workers/native-thread budget")
    if profile.get("pool"):
        if not (0 < profile["heavy_growth_bytes"] < profile["private_cap_bytes"]
                < profile["heavy_private_cap_bytes"]
                < profile["address_space_bytes"] < profile["heavy_address_space_bytes"]):
            raise ValueError("invalid private/virtual memory hierarchy")
        if not 0 < profile["hard_floor_bytes"] < profile["soft_floor_bytes"]:
            raise ValueError("invalid memory pressure floors")
        if not 1 <= profile["heavy_slots"] <= workers:
            raise ValueError("invalid heavy-book concurrency")
    return profile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", choices=("local", "oracle", "server", "development", "local_overlap_experiment"))
    parser.add_argument("--experimental", action="store_true")
    parser.add_argument("--check-host", action="store_true")
    args = parser.parse_args()
    profile = load_profile(args.profile, experimental=args.experimental)
    if args.check_host:
        # Read the running VM, never another Windows account's WSL configuration.
        memory = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
        if memory < profile["min_memory_bytes"]:
            raise SystemExit("running host has less RAM than this qualified profile requires")
        if (os.cpu_count() or 1) < profile["workers"]:
            raise SystemExit("running host has fewer CPUs than this qualified profile requires")
    print(json.dumps({"name": args.profile, **profile}, sort_keys=True))


if __name__ == "__main__":
    main()
