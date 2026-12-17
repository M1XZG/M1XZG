#!/usr/bin/env python3

import sys
import os
import re
import shutil
import time
import requests
from datetime import datetime, timezone
from urllib.parse import quote
sys.path.insert(0, os.path.join(os.path.dirname(__file__), 'python-requirements'))
from hours_history import append_history_row
from minsert import MarkdownFile

# Hours consistently missing from the API that we want to add back
OFFSET_MISSING_HOURS = 13.0
WIGLE_BADGE_URL = "https://wigle.net/bi/WkoSmTxhhOrSbz9bThNm+g.png"
WIGLE_CACHE_PLACEHOLDER = "WIGLE_CACHE_VERSION"
HOURS_HISTORY_FILE = "./data/vrchat-hours.csv"

DEFAULT_BADGE_COLOUR = "ae4aff"

def format_vrchat_hours_badge(hours, colour=DEFAULT_BADGE_COLOUR):
    formatted = f"{hours:,.1f}"
    label = quote(f"{formatted} hrs", safe="")
    return (
        '<a href="#-my-current-hours"><img src="https://img.shields.io/badge/'
        f'VRChat-{label}-{colour}?style=for-the-badge&logo=vrchat&logoColor=white" '
        f'alt="{formatted} VRChat hours" /></a>'
    )

def get_existing_wigle_cache_version(filename):
    """Read the current WiGLE cache version from an existing README."""
    try:
        with open(filename, "r") as file:
            content = file.read()
    except FileNotFoundError:
        return None

    match = re.search(
        rf'{re.escape(WIGLE_BADGE_URL)}\?v=([^"&]+)',
        content
    )
    return match.group(1) if match else None

def get_wigle_cache_version(readme_filename, debug=False):
    """Return a URL-safe version derived from WiGLE's current image metadata."""
    try:
        response = requests.head(
            WIGLE_BADGE_URL,
            allow_redirects=True,
            timeout=15
        )
        response.raise_for_status()
        version_source = response.headers.get("ETag") or response.headers.get("Last-Modified")
        if not version_source:
            raise ValueError("WiGLE returned neither an ETag nor Last-Modified header")

        version = quote(version_source.strip('"'), safe="")
        if debug:
            print(f"[DEBUG] WiGLE cache version: {version}")
        return version
    except (requests.RequestException, ValueError) as error:
        existing_version = get_existing_wigle_cache_version(readme_filename)
        if existing_version:
            print(
                f"Warning: Failed to retrieve WiGLE image metadata ({error}); "
                f"preserving cache version {existing_version}.",
                file=sys.stderr
            )
            return existing_version

        print(
            f"Error: Failed to retrieve WiGLE image metadata and no existing "
            f"cache version is available: {error}",
            file=sys.stderr
        )
        sys.exit(1)

def insert_wigle_cache_version(filename, version):
    """Replace the WiGLE cache placeholder in a generated README."""
    with open(filename, "r") as file:
        content = file.read()

    if WIGLE_CACHE_PLACEHOLDER not in content:
        print(
            f"Error: '{WIGLE_CACHE_PLACEHOLDER}' was not found in '{filename}'.",
            file=sys.stderr
        )
        sys.exit(1)

    with open(filename, "w") as file:
        file.write(content.replace(WIGLE_CACHE_PLACEHOLDER, version))

def load_steam_vars(filename, debug=False):
    """Load Steam API credentials from config file"""
    steam_vars = {}
    try:
        with open(filename, "r") as file:
            for line in file:
                key, value = line.strip().split("=")
                steam_vars[key] = value
    except FileNotFoundError:
        print(f"Error: '{filename}' not found. Please create it with your Steam API key and Steam ID.")
        sys.exit(1)
    except ValueError:
        print(f"Error: Invalid format in '{filename}'. Ensure it's formatted as KEY=VALUE.")
        sys.exit(1)
    if debug:
        print(f"[DEBUG] Loaded steam_vars from {filename}: {steam_vars}")
    return steam_vars.get("STEAM_API_KEY"), steam_vars.get("STEAM_ID")

STEAM_OWNED_GAMES_URL = "https://api.steampowered.com/IPlayerService/GetOwnedGames/v1/"
# Steam's GetOwnedGames sometimes answers with an empty {"response": {}} for a
# few minutes, so retry before treating the library as unavailable.
STEAM_RETRY_DELAYS = (10, 30, 60)


def fetch_owned_games(steam_id, api_key, debug=False):
    """Return the owned-games list, retrying errors and empty responses."""
    params = {
        "key": api_key,
        "steamid": steam_id,
        "include_played_free_games": True,
        "format": "json"
    }
    attempts = len(STEAM_RETRY_DELAYS) + 1
    for attempt in range(1, attempts + 1):
        problem = None
        try:
            response = requests.get(STEAM_OWNED_GAMES_URL, params=params, timeout=30)
            if response.status_code != 200:
                problem = f"HTTP {response.status_code}"
            else:
                games = response.json().get("response", {}).get("games")
                if games is not None:
                    return games
                problem = "response contained no game list"
        except (requests.RequestException, ValueError) as error:
            problem = type(error).__name__
        if debug:
            print(f"[DEBUG] Steam attempt {attempt}/{attempts} failed: {problem}")
        if attempt < attempts:
            delay = STEAM_RETRY_DELAYS[attempt - 1]
            print(f"Steam API attempt {attempt}/{attempts} failed ({problem}); retrying in {delay}s.")
            time.sleep(delay)
    print(f"Error: Steam API gave no game list after {attempts} attempts (last problem: {problem}).")
    sys.exit(1)


def get_playtime(steam_id, app_id, api_key, debug=False):
    """Fetch playtime from Steam API"""
    for game in fetch_owned_games(steam_id, api_key, debug=debug):
        if game["appid"] == int(app_id):
            playtime_minutes = game["playtime_forever"]
            playtime_hours = round(playtime_minutes / 60, 1)
            if debug:
                print(f"[DEBUG] Found appid {app_id}: {playtime_minutes} min, {playtime_hours} hrs")
            return playtime_hours
    print("Game not found in the user's library.")
    sys.exit(1)

def main():
    import argparse
    parser = argparse.ArgumentParser(description="Update playtime in README from Steam API (Unified).")
    parser.add_argument("GAMEID", help="Steam App/Game ID")
    parser.add_argument("config_file", help="Steam config file (e.g., steam_vars_main.txt or steam_vars_afk.txt)")
    parser.add_argument("user_type", choices=['main', 'afk'], help="User type: main or afk")
    parser.add_argument("-v", "--verbose", action="store_true", help="Enable verbose/debug output")
    args = parser.parse_args()

    GAMEID = args.GAMEID
    config_file = args.config_file
    user_type = args.user_type
    debug = args.verbose

    STEAM_API_KEY, STEAM_ID = load_steam_vars(config_file, debug=debug)
    if debug:
        print(f"[DEBUG] STEAM_API_KEY: {STEAM_API_KEY}")
        print(f"[DEBUG] STEAM_ID: {STEAM_ID}")
        print(f"[DEBUG] GAMEID: {GAMEID}")
        print(f"[DEBUG] User Type: {user_type}")

    playtime_hours = get_playtime(STEAM_ID, GAMEID, STEAM_API_KEY, debug=debug)

    # Apply the fixed offset and round to one decimal place
    adjusted_hours = round(playtime_hours + OFFSET_MISSING_HOURS, 1)
    if debug:
        print(f"[DEBUG] Raw playtime hours: {playtime_hours:.1f}")
        print(f"[DEBUG] Offset applied: +{OFFSET_MISSING_HOURS}")
        print(f"[DEBUG] Adjusted playtime hours: {adjusted_hours:.1f}")

    formatted_hours = f"{adjusted_hours:,.1f}"

    now = datetime.now().astimezone()
    current_date = now.strftime("%Y-%m-%d @ %H:%M %Z")
    recorded_at = (
        now.astimezone(timezone.utc)
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z")
    )
    if debug:
        print(f"[DEBUG] Current date: {current_date}")
        print(f"[DEBUG] Playtime hours (formatted): {formatted_hours}")

    # Determine placeholder and suffix based on user type
    if user_type == 'main':
        placeholder = "myhoursHERE"
        suffix = "lifetime hrs"
    else:  # afk
        placeholder = "afkhoursHERE"
        suffix = "AFK lifetime hrs"

    hours_data = {
        placeholder: f"As of <strong>{current_date}</strong> - {formatted_hours} <sup>{suffix}</sup>",
    }

    # The unified approach: collect data from both accounts before writing
    data_file = './TMP-hours-data.txt'
    
    # Store the hours data for this account
    if debug:
        print(f"[DEBUG] Writing {user_type} hours data to {data_file}")
    
    with open(data_file, 'a') as f:
        f.write(
            f"{placeholder}={adjusted_hours:.1f}|{formatted_hours}|"
            f"{suffix}|{current_date}|{recorded_at}\n"
        )
    
    # If this is the AFK account (last to run), process the complete README
    if user_type == 'afk':
        if debug:
            print("[DEBUG] Processing complete README with both accounts")
        
        # Read all collected data
        all_data = {}
        numeric_hours = {}
        recorded_times = {}
        with open(data_file, 'r') as f:
            for line in f:
                key, value = line.strip().split('=', 1)
                raw_hours, hours, suffix_text, date, timestamp = value.split('|')
                numeric_hours[key] = float(raw_hours)
                recorded_times[key] = timestamp
                all_data[key] = (
                    f"As of <strong>{date}</strong> - {hours} "
                    f"<sup>{suffix_text}</sup>"
                )

        missing_accounts = {"myhoursHERE", "afkhoursHERE"} - numeric_hours.keys()
        if missing_accounts:
            raise ValueError(
                f"Missing collected hours for: {', '.join(sorted(missing_accounts))}"
            )

        # Backup and create final README
        if debug:
            print("[DEBUG] Backing up README.md to README.md.bak")
        shutil.copy('./README.md', './README.md.bak')
        
        temp_file = './TMP-README-unified.md'
        if debug:
            print(f"[DEBUG] Copying template to {temp_file}")
        shutil.copy('./templates/README-template.md', temp_file)
        with open(temp_file, encoding="utf-8") as file:
            colour = re.search(r"^<!-- vrchat-badge-colour: ([0-9a-fA-F]{6}) -->$", file.read(), re.M)
        all_data["vrchatBadgeHERE"] = format_vrchat_hours_badge(
            numeric_hours["myhoursHERE"], colour[1] if colour else DEFAULT_BADGE_COLOUR
        )

        wigle_cache_version = get_wigle_cache_version('./README.md', debug=debug)
        insert_wigle_cache_version(temp_file, wigle_cache_version)
        
        # Insert all hours data at once
        if debug:
            print(f"[DEBUG] Inserting all hours data into {temp_file}")
        file = MarkdownFile(temp_file)
        file.insert(all_data)

        append_history_row(
            HOURS_HISTORY_FILE,
            recorded_times["afkhoursHERE"],
            numeric_hours["myhoursHERE"],
            numeric_hours["afkhoursHERE"],
        )
        
        # Clean up data file
        os.remove(data_file)
        if debug:
            print(f"[DEBUG] Done processing both accounts.")
    else:
        if debug:
            print(f"[DEBUG] Done collecting {user_type} account data.")

if __name__ == "__main__":
    main()
