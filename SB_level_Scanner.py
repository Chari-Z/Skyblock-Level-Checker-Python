#!/usr/bin/env python3
"""
SkyBlock Level checker (Hypixel API) - v2 endpoints + interactive dialogs

What this version adds:
- Interactive prompts (API key, search by single player vs guild, file vs manual list, etc.)
- If "file": scans current directory for .txt files and lets you pick with 1/2/3...
- Retry: if an API error happens (NOT an invalid API key / HTTP 403), waits 5s and retries that player once
- Guild mode: look up guild by (exact) name, by guild id, or by a player's IGN (find their guild)
- Uses Hypixel v2 endpoints + API-Key header auth

Notes:
- Hypixel v2 guild endpoint supports: id, name, or player UUID params. (No official partial-name search endpoint in v2 docs.)
  Docs: /v2/guild query params are {id, player, name}; invalid key is typically HTTP 403. https://api.hypixel.net/ docs.
"""

from __future__ import annotations

import csv
import json
import os
import sys
import time
import traceback
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

import requests

HYPIXEL_BASE = "https://api.hypixel.net"
MOJANG_PROFILE = "https://api.mojang.com/users/profiles/minecraft/{ign}"

DEFAULT_TIMEOUT: Tuple[int, int] = (6, 25)  # (connect, read)

# Retry policy requested
RETRY_WAIT_S = 5.0
MAX_ATTEMPTS_PER_PLAYER = 2  # try + 1 retry


# ---------- Debug helpers ----------
def eprint(*args: Any) -> None:
    print(*args, file=sys.stderr, flush=True)


def dprint(*args: Any) -> None:
    print(*args, flush=True)


# ---------- Errors ----------
class ApiError(RuntimeError):
    pass


@dataclass
class ProfileResult:
    ign: str
    uuid: Optional[str]
    status: str  # OK / NOT_FOUND / NO_SB / ERROR / OK_NO_LEVEL
    chosen_profile: Optional[str]
    chosen_profile_id: Optional[str]
    skyblock_level: Optional[float]
    profiles_found: int
    error: Optional[str] = None


# ---------- HTTP ----------
def get_json(
    url: str,
    *,
    key: str,
    params: Optional[Dict[str, Any]] = None,
    timeout: Tuple[int, int] = DEFAULT_TIMEOUT,
) -> Dict[str, Any]:
    headers = {"API-Key": key}  # v2 auth uses API-Key header
    dprint(f"[HTTP] GET {url} params={params} headers={{'API-Key': '***'}}")
    r = requests.get(url, params=params, headers=headers, timeout=timeout)
    dprint(f"[HTTP] status={r.status_code} bytes={len(r.content)}")
    if r.status_code != 200:
        raise ApiError(f"HTTP {r.status_code} for {url}: {r.text[:300]}")
    return r.json()


def mojang_ign_to_uuid(ign: str) -> Optional[str]:
    url = MOJANG_PROFILE.format(ign=ign)
    dprint(f"[MOJANG] resolve ign={ign} url={url}")
    r = requests.get(url, timeout=DEFAULT_TIMEOUT)
    dprint(f"[MOJANG] status={r.status_code}")
    if r.status_code == 204:
        return None
    if r.status_code != 200:
        raise ApiError(f"Mojang HTTP {r.status_code}: {r.text[:200]}")
    data = r.json()
    uuid = data.get("id")
    dprint(f"[MOJANG] uuid={uuid}")
    return uuid


# ---------- Hypixel (v2) ----------
def hypixel_player(uuid: str, key: str) -> Dict[str, Any]:
    return get_json(f"{HYPIXEL_BASE}/v2/player", key=key, params={"uuid": uuid})


def hypixel_skyblock_profiles(uuid: str, key: str) -> Dict[str, Any]:
    return get_json(f"{HYPIXEL_BASE}/v2/skyblock/profiles", key=key, params={"uuid": uuid})


def hypixel_guild_by_params(
    *,
    key: str,
    guild_id: Optional[str] = None,
    guild_name: Optional[str] = None,
    player_uuid: Optional[str] = None,
) -> Dict[str, Any]:
    # v2/guild supports id, name, or player (uuid)
    params: Dict[str, Any] = {}
    if guild_id:
        params["id"] = guild_id
    if guild_name:
        params["name"] = guild_name
    if player_uuid:
        params["player"] = player_uuid

    if not params:
        raise ValueError("Must provide guild_id, guild_name, or player_uuid")

    return get_json(f"{HYPIXEL_BASE}/v2/guild", key=key, params=params)


# ---------- SkyBlock parsing ----------
def extract_member_blob(profile_obj: Dict[str, Any], uuid: str) -> Optional[Dict[str, Any]]:
    members = profile_obj.get("members")
    if isinstance(members, dict):
        if uuid in members and isinstance(members[uuid], dict):
            return members[uuid]
        dashed = f"{uuid[0:8]}-{uuid[8:12]}-{uuid[12:16]}-{uuid[16:20]}-{uuid[20:32]}"
        if dashed in members and isinstance(members[dashed], dict):
            return members[dashed]
        for _, v in members.items():
            if isinstance(v, dict) and (v.get("player_id") == uuid or v.get("player_id") == dashed):
                if isinstance(v.get("profile"), dict):
                    return v.get("profile")
                return v
    return None


def extract_skyblock_level(member: Dict[str, Any]) -> Optional[float]:
    leveling = member.get("leveling") or {}
    lvl = leveling.get("level")
    if isinstance(lvl, (int, float)):
        return float(lvl)

    exp = leveling.get("experience")
    if isinstance(exp, (int, float)):
        # NOTE: fallback proxy only; real curve is not linear
        return float(exp) / 100.0

    alt = member.get("skyblock_level") or member.get("sb_level")
    if isinstance(alt, (int, float)):
        return float(alt)

    return None


def choose_profile(profiles: List[Dict[str, Any]], uuid: str, mode: str) -> Tuple[Optional[Dict[str, Any]], Optional[float]]:
    best_profile = None
    best_level = None
    best_metric = None

    for p in profiles:
        member = extract_member_blob(p, uuid)
        if not isinstance(member, dict):
            continue

        lvl = extract_skyblock_level(member)

        if mode == "last_save":
            last_save = member.get("last_save")
            metric = last_save if isinstance(last_save, int) else -1
        else:
            metric = lvl if isinstance(lvl, (int, float)) else -1

        if best_metric is None or metric > best_metric:
            best_metric = metric
            best_profile = p
            best_level = lvl

    return best_profile, best_level


# ---------- Retry helpers ----------
def is_invalid_key_error(err: BaseException) -> bool:
    # Hypixel docs indicate invalid key returns HTTP 403 on key-required endpoints.
    # Our get_json raises ApiError("HTTP 403 ...")
    msg = str(err)
    return "HTTP 403" in msg or "invalid api key" in msg.lower() or "forbidden" in msg.lower()


def run_with_retry(fn, *, what: str) -> Any:
    last_exc: Optional[BaseException] = None
    for attempt in range(1, MAX_ATTEMPTS_PER_PLAYER + 1):
        try:
            return fn()
        except (ApiError, requests.RequestException) as e:
            last_exc = e
            if is_invalid_key_error(e):
                raise
            if attempt < MAX_ATTEMPTS_PER_PLAYER:
                eprint(f"[WARN] {what}: API/network error (attempt {attempt}/{MAX_ATTEMPTS_PER_PLAYER}): {e}")
                eprint(f"[WARN] Waiting {RETRY_WAIT_S:.0f}s then retrying...")
                time.sleep(RETRY_WAIT_S)
                continue
            raise
    if last_exc:
        raise last_exc
    raise RuntimeError("Unexpected retry state")


# ---------- Main logic (single player by IGN) ----------
def check_one_by_ign(ign: str, key: str, mode: str, sleep_s: float = 0.15) -> ProfileResult:
    ign = ign.strip()
    if not ign:
        return ProfileResult(
            ign="",
            uuid=None,
            status="NOT_FOUND",
            chosen_profile=None,
            chosen_profile_id=None,
            skyblock_level=None,
            profiles_found=0,
            error="Empty IGN",
        )

    dprint(f"\n=== Checking IGN: {ign} ===")

    def work() -> ProfileResult:
        uuid = mojang_ign_to_uuid(ign)
        if not uuid:
            return ProfileResult(
                ign=ign,
                uuid=None,
                status="NOT_FOUND",
                chosen_profile=None,
                chosen_profile_id=None,
                skyblock_level=None,
                profiles_found=0,
                error="IGN not found on Mojang",
            )

        return check_one_by_uuid(uuid=uuid, ign_hint=ign, key=key, mode=mode)

    try:
        return run_with_retry(work, what=f"{ign}")
    except Exception as e:
        eprint("[ERROR] Exception while checking:", ign)
        eprint("Type:", type(e).__name__)
        eprint("Message:", str(e))
        eprint(traceback.format_exc())
        return ProfileResult(
            ign=ign,
            uuid=None,
            status="ERROR",
            chosen_profile=None,
            chosen_profile_id=None,
            skyblock_level=None,
            profiles_found=0,
            error=f"{type(e).__name__}: {e}",
        )
    finally:
        if sleep_s > 0:
            time.sleep(sleep_s)


# ---------- Main logic (player by UUID) ----------
def check_one_by_uuid(uuid: str, ign_hint: str, key: str, mode: str) -> ProfileResult:
    dprint(f"[INFO] checking uuid={uuid} ign_hint={ign_hint}")

    pdat = hypixel_player(uuid, key)
    if not pdat.get("success", False):
        return ProfileResult(
            ign=ign_hint,
            uuid=uuid,
            status="ERROR",
            chosen_profile=None,
            chosen_profile_id=None,
            skyblock_level=None,
            profiles_found=0,
            error=f"/v2/player failed: {json.dumps(pdat)[:400]}",
        )

    dprint("[HYPIXEL] /v2/player success")

    sb = hypixel_skyblock_profiles(uuid, key)
    if not sb.get("success", False):
        return ProfileResult(
            ign=ign_hint,
            uuid=uuid,
            status="ERROR",
            chosen_profile=None,
            chosen_profile_id=None,
            skyblock_level=None,
            profiles_found=0,
            error=f"/v2/skyblock/profiles failed: {json.dumps(sb)[:400]}",
        )

    profiles = sb.get("profiles") or []
    dprint(f"[HYPIXEL] profiles_found={len(profiles)}")

    if not profiles:
        return ProfileResult(
            ign=ign_hint,
            uuid=uuid,
            status="NO_SB",
            chosen_profile=None,
            chosen_profile_id=None,
            skyblock_level=None,
            profiles_found=0,
            error="No SkyBlock profiles",
        )

    chosen, lvl = choose_profile(profiles, uuid, mode=mode)
    if not chosen:
        return ProfileResult(
            ign=ign_hint,
            uuid=uuid,
            status="NO_SB",
            chosen_profile=None,
            chosen_profile_id=None,
            skyblock_level=None,
            profiles_found=len(profiles),
            error="Profiles exist but member blob missing (API settings / coop?)",
        )

    cute = chosen.get("cute_name")
    pid = chosen.get("profile_id")

    dprint(f"[CHOSEN] cute_name={cute} profile_id={pid} lvl={lvl}")

    status = "OK" if lvl is not None else "OK_NO_LEVEL"
    return ProfileResult(
        ign=ign_hint,
        uuid=uuid,
        status=status,
        chosen_profile=str(cute) if cute is not None else None,
        chosen_profile_id=str(pid) if pid is not None else None,
        skyblock_level=float(lvl) if isinstance(lvl, (int, float)) else None,
        profiles_found=len(profiles),
        error=None if lvl is not None else "Level not present in response; fallback used",
    )


# ---------- CSV ----------
def write_csv(path: str, results: List[ProfileResult]) -> None:
    dprint(f"[CSV] writing: {os.path.abspath(path)}")
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["ign", "uuid", "status", "skyblock_level", "profile_name", "profile_id", "profiles_found", "error"])
        for r in results:
            w.writerow(
                [
                    r.ign,
                    r.uuid or "",
                    r.status,
                    r.skyblock_level if r.skyblock_level is not None else "",
                    r.chosen_profile or "",
                    r.chosen_profile_id or "",
                    r.profiles_found,
                    r.error or "",
                ]
            )


# ---------- Interactive UI helpers ----------
def prompt(text: str) -> str:
    return input(text).strip()


def prompt_nonempty(text: str) -> str:
    while True:
        v = prompt(text)
        if v:
            return v
        print("Please enter something.")


def prompt_int_choice(title: str, options: List[str]) -> int:
    """
    Returns 0-based index.
    """
    while True:
        print("\n" + title)
        for i, opt in enumerate(options, 1):
            print(f"{i}. {opt}")
        raw = prompt("Enter a number: ")
        try:
            n = int(raw)
            if 1 <= n <= len(options):
                return n - 1
        except ValueError:
            pass
        print(f"Invalid choice. Enter 1-{len(options)}.")


def scan_txt_files_in_cwd() -> List[str]:
    cwd = os.getcwd()
    files = []
    for name in sorted(os.listdir(cwd)):
        if name.lower().endswith(".txt") and os.path.isfile(os.path.join(cwd, name)):
            files.append(name)
    return files


def load_players_from_file(path: str) -> List[str]:
    dprint(f"[FILE] loading players from: {os.path.abspath(path)}")
    with open(path, "r", encoding="utf-8") as f:
        out = [line.strip() for line in f if line.strip() and not line.strip().startswith("#")]
    dprint(f"[FILE] loaded {len(out)} names")
    return out


def dedupe_preserve_order(items: List[str]) -> List[str]:
    seen = set()
    out: List[str] = []
    for x in items:
        if x not in seen:
            seen.add(x)
            out.append(x)
    return out


def prompt_players_manual() -> List[str]:
    print("\nEnter IGNs. You can paste a space/comma-separated list, or type one per line.")
    print("Press ENTER on an empty line when done.\n")

    players: List[str] = []
    while True:
        line = input("> ").strip()
        if not line:
            break
        # allow comma/space separated
        parts = [p.strip() for p in line.replace(",", " ").split()]
        players.extend([p for p in parts if p])
    return dedupe_preserve_order(players)


# ---------- Guild mode ----------
def get_guild_members_uuids(guild_obj: Dict[str, Any]) -> Tuple[str, List[str]]:
    guild = guild_obj.get("guild") or {}
    name = str(guild.get("name") or "Unknown Guild")
    members = guild.get("members") or []
    uuids: List[str] = []
    for m in members:
        u = m.get("uuid")
        if isinstance(u, str) and u:
            uuids.append(u.replace("-", ""))  # normalize to undashed
    return name, uuids


def uuid_to_displayname(uuid: str, key: str) -> str:
    # best-effort: pull displayname from /v2/player
    pd = hypixel_player(uuid, key)
    player = pd.get("player") or {}
    dn = player.get("displayname")
    if isinstance(dn, str) and dn:
        return dn
    return uuid


def interactive_single_player_flow(api_key: str) -> None:
    mode_idx = prompt_int_choice(
        "Choose profile selection mode:",
        ["highest (pick profile with highest SkyBlock level found)", "last_save (pick most recently saved profile)"],
    )
    mode = "highest" if mode_idx == 0 else "last_save"

    input_idx = prompt_int_choice("How do you want to provide players?", ["Use a .txt file in this folder", "Type/paste IGNs"])
    players: List[str] = []

    if input_idx == 0:
        txts = scan_txt_files_in_cwd()
        if not txts:
            print("No .txt files found in the current directory.")
            return
        file_idx = prompt_int_choice("Select a .txt file:", txts)
        players = load_players_from_file(txts[file_idx])
    else:
        players = prompt_players_manual()

    players = dedupe_preserve_order([p.strip() for p in players if p.strip()])
    if not players:
        print("No players provided.")
        return

    csv_name = prompt("Output CSV filename [skyblock_levels.csv]: ") or "skyblock_levels.csv"
    sleep_s_raw = prompt("Sleep between players in seconds [0.15]: ") or "0.15"
    try:
        sleep_s = float(sleep_s_raw)
    except ValueError:
        sleep_s = 0.15

    results: List[ProfileResult] = []
    for ign in players:
        dprint(f"[LOOP] About to check: {ign}")
        r = check_one_by_ign(ign, key=api_key, mode=mode, sleep_s=sleep_s)
        results.append(r)
        if r.status.startswith("OK"):
            dprint(f"[RESULT] {r.ign}: level={r.skyblock_level} (profile={r.chosen_profile}, profiles={r.profiles_found})")
        else:
            dprint(f"[RESULT] {r.ign}: {r.status} ({r.error})")

    write_csv(csv_name, results)
    print(f"\nDone. Wrote CSV: {csv_name}")


def interactive_guild_flow(api_key: str) -> None:
    lookup_idx = prompt_int_choice(
        "How do you want to find the guild?",
        [
            "By guild name (exact match)",
            "By guild id",
            "By a player's IGN (find that player's guild)",
        ],
    )

    guild_obj: Dict[str, Any]

    try:
        if lookup_idx == 0:
            name = prompt_nonempty("Enter the guild name (exact): ")
            guild_obj = run_with_retry(lambda: hypixel_guild_by_params(key=api_key, guild_name=name), what=f"guild name={name}")
        elif lookup_idx == 1:
            gid = prompt_nonempty("Enter the guild id: ")
            guild_obj = run_with_retry(lambda: hypixel_guild_by_params(key=api_key, guild_id=gid), what=f"guild id={gid}")
        else:
            ign = prompt_nonempty("Enter a player's IGN to find their guild: ")
            uuid = mojang_ign_to_uuid(ign)
            if not uuid:
                print("That IGN was not found on Mojang.")
                return
            guild_obj = run_with_retry(
                lambda: hypixel_guild_by_params(key=api_key, player_uuid=uuid),
                what=f"guild by player={ign}",
            )
    except ApiError as e:
        if is_invalid_key_error(e):
            print("\nERROR: Your API key appears invalid (HTTP 403). Please re-run and enter a valid key.")
            return
        print(f"\nERROR: Failed to retrieve guild: {e}")
        return
    except Exception as e:
        print(f"\nERROR: Failed to retrieve guild: {type(e).__name__}: {e}")
        return

    if not guild_obj.get("success", False) or not guild_obj.get("guild"):
        print("No guild found with that lookup.")
        return

    guild_name, member_uuids = get_guild_members_uuids(guild_obj)
    print(f"\nGuild: {guild_name}")
    print(f"Members found: {len(member_uuids)}")

    if not member_uuids:
        return

    mode_idx = prompt_int_choice(
        "Choose profile selection mode for members:",
        ["highest (pick profile with highest SkyBlock level found)", "last_save (pick most recently saved profile)"],
    )
    mode = "highest" if mode_idx == 0 else "last_save"

    csv_name = prompt(f"Output CSV filename [{guild_name}_skyblock_levels.csv]: ") or f"{guild_name}_skyblock_levels.csv"

    # Resolve each member's displayname (best-effort) then check by UUID for SkyBlock
    results: List[ProfileResult] = []
    for i, uuid in enumerate(member_uuids, 1):
        dprint(f"\n[LOOP] Guild member {i}/{len(member_uuids)} uuid={uuid}")

        def work_member() -> ProfileResult:
            ign_hint = uuid_to_displayname(uuid, api_key)
            return check_one_by_uuid(uuid=uuid, ign_hint=ign_hint, key=api_key, mode=mode)

        try:
            r = run_with_retry(work_member, what=f"guild_member uuid={uuid}")
        except Exception as e:
            # run_with_retry already handled the "retry once after 5s"; if we're here it failed
            r = ProfileResult(
                ign=uuid,
                uuid=uuid,
                status="ERROR",
                chosen_profile=None,
                chosen_profile_id=None,
                skyblock_level=None,
                profiles_found=0,
                error=f"{type(e).__name__}: {e}",
            )

        results.append(r)

        if r.status.startswith("OK"):
            dprint(f"[RESULT] {r.ign}: level={r.skyblock_level} (profile={r.chosen_profile}, profiles={r.profiles_found})")
        else:
            dprint(f"[RESULT] {r.ign}: {r.status} ({r.error})")

        time.sleep(0.15)

    write_csv(csv_name, results)
    print(f"\nDone. Wrote CSV: {csv_name}")


# ---------- Entry ----------
def main() -> int:
    dprint("SCRIPT STARTED")
    dprint("Python:", sys.version.replace("\n", " "))

    api_key = prompt_nonempty("Enter your Hypixel API key: ")

    top_idx = prompt_int_choice(
        "What do you want to do?",
        [
            "Search by single player(s)",
            "Search by guild (get SB levels for guild members)",
            "Exit",
        ],
    )
    if top_idx == 2:
        return 0

    if top_idx == 0:
        interactive_single_player_flow(api_key)
    else:
        interactive_guild_flow(api_key)

    return 0 


if __name__ == "__main__":
    raise SystemExit(main())
