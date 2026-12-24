"""
Warriors live game tracker, Bay Area sunset theme.
Tap the bar on the left to switch pages: score, leaders, quarters, team stats,
every player on both teams, and who is out.
The page updates itself while a game is on.

Works in Pythonista or on a computer. In Pythonista there is nothing to install:
paste into a new script and tap play. Close the page with the X to stop it.
(On a computer, first run: pip install requests. Press Ctrl+C to stop it.)
"""

import datetime as dt
import html
import json
import random
import time
import webbrowser
from pathlib import Path

import requests

try:
    import ui   # only exists in Pythonista; shows the page inside the app
except ImportError:
    ui = None

# ============ SETTINGS ============
TEAM = "GS"                  # ESPN's short code
NICKNAME = "Warriors"
SLOGAN = "Dub Nation"
CONFERENCE = "Western Conference"
# Banners on the sides of the Score page (computers only). Add a year when they win again!
LEFT_BANNERS = ["DUB", "1947", "1956", "1975"]
RIGHT_BANNERS = ["2015", "2017", "2018", "2022"]
VERSION = 13                 # shown at the bottom of each page
TEST_CONFETTI = False        # change to True to see the confetti any time
REFRESH_SECONDS = 20         # how often to check for a new score
# ==================================

# ESPN shares the same data at two addresses. Sometimes one is behind, so we check both.
SITES = ["https://site.api.espn.com", "https://site.web.api.espn.com"]
NBA = "/apis/site/v2/sports/basketball/nba/"
PLAYER_STATS = ["REB", "AST", "STL", "BLK", "TO", "FG", "3PT", "FT", "+/-", "MIN"]
COMPARE = [("Field goal %", ["fieldGoalPct"]),
           ("3-point %", ["threePointFieldGoalPct", "threePointPct"]),
           ("Rebounds", ["totalRebounds", "rebounds"]),
           ("Assists", ["assists"]),
           ("Turnovers", ["totalTurnovers", "turnovers"])]


# ---------- PART 1: get the data ----------

def get_json(path, site=SITES[0], **params):
    params["_"] = int(time.time())   # a new number each time, so we never get a saved copy
    reply = requests.get(site + NBA + path, params=params, timeout=20,
                         headers={"User-Agent": "Mozilla/5.0", "Cache-Control": "no-cache"})
    reply.raise_for_status()
    return reply.json()


def minutes_played(data):
    """Adds up every player's minutes. The copy with the most is the newest."""
    total = 0
    for team in data.get("boxscore", {}).get("players", []):
        for table in team.get("statistics", []):
            for person in table.get("athletes", []):
                if person.get("stats"):
                    total += whole(person["stats"][0].split(":")[0])
    return total


def get_newest_summary(game_id):
    copies, problem = [], None
    for site in SITES:
        try:
            copies.append(get_json("summary", site, event=game_id))
        except Exception as error:
            problem = error
    if not copies:
        raise problem
    return max(copies, key=minutes_played)


def is_us(team):
    return team.get("abbreviation", "").upper() == TEAM.upper()


def state_of(event):
    """ESPN's words: 'pre' = not started, 'in' = being played, 'post' = finished."""
    return event["competitions"][0]["status"]["type"]["state"]


def find_game():
    """Today's game if there is one, otherwise the last finished game."""
    for event in get_json("scoreboard")["events"]:
        if any(is_us(t["team"]) for t in event["competitions"][0]["competitors"]):
            return event["id"]
    events = get_json(f"teams/{TEAM.lower()}/schedule")["events"]
    finished = [e for e in events if state_of(e) == "post"]
    if not finished:
        raise ValueError("No game found.")
    return max(finished, key=lambda e: e["date"])["id"]


rosters = {}   # each team's roster is saved here, so it is only downloaded once


def get_roster(team_id):
    if team_id not in rosters:
        try:
            people = get_json(f"teams/{team_id}/roster")["athletes"]
            rosters[team_id] = [person["displayName"] for person in people]
        except Exception as error:
            print("Could not get a roster, using the injury list only:", error)
            return []
    return rosters[team_id]


place_saved = {"text": "", "check_again": 0}


def ordinal(number):
    """1 -> 1st, 2 -> 2nd, 10 -> 10th"""
    ending = "th" if 10 <= number % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(number % 10, "th")
    return f"{number}{ending}"


def get_place():
    """Something like '10th in the Western Conference (15-14)'. Checked every 10 minutes."""
    if time.time() >= place_saved["check_again"]:
        try:
            records = get_json(f"teams/{TEAM.lower()}")["team"]["record"]["items"]
            overall = next(r for r in records if r["type"] == "total")
            seed = next(int(s["value"]) for s in overall["stats"] if s["name"] == "playoffSeed")
            place_saved["text"] = f"{ordinal(seed)} in the {CONFERENCE} ({overall['summary']})"
            place_saved["check_again"] = time.time() + 600
        except Exception as error:   # keep the last known place and try again in a minute
            print("Could not get the standings:", error)
            place_saved["check_again"] = time.time() + 60
    return place_saved["text"]


def injury_reason(injury):
    """Turns ESPN's details into words, like 'Left knee soreness'."""
    info = injury.get("details", {})
    parts = [info.get("side"), info.get("type"), info.get("detail")]
    words = " ".join(part for part in parts if part and part != "Not Specified")
    return words.capitalize() or injury.get("status", "Out")


def find_inactive(data, team_id, players):
    """Hurt players, plus anyone on the roster who is not listed for this game."""
    played = {p["name"] for p in players if p["played"]}
    listed = {p["name"] for p in players}
    inactive = {}
    for team in data.get("injuries", []):
        if team["team"]["id"] != team_id:
            continue
        for injury in team.get("injuries", []):
            name = injury["athlete"]["displayName"]
            out = injury.get("status", "").lower() not in ("day-to-day", "questionable", "probable")
            if name not in played and (out or (listed and name not in listed)):
                inactive[name] = injury_reason(injury)
    if listed:   # before the game this is empty, so we can't compare yet
        for name in get_roster(team_id):
            if name not in listed:
                inactive.setdefault(name, "Not on the list for this game")
    return inactive


def get_game(game_id):
    data = get_newest_summary(game_id)
    game = data["header"]["competitions"][0]
    us = next(t for t in game["competitors"] if is_us(t["team"]))
    them = next(t for t in game["competitors"] if t is not us)

    # ESPN uses UTC time, so change it to your own time zone
    start = dt.datetime.strptime(game["date"][:16], "%Y-%m-%dT%H:%M")
    start = start.replace(tzinfo=dt.timezone.utc).astimezone()

    box = data.get("boxscore", {})
    team_stats = {}
    for team in box.get("teams", []):
        side = "us" if is_us(team["team"]) else "them"
        team_stats[side] = {s["name"]: s["displayValue"] for s in team.get("statistics", [])
                            if "name" in s and "displayValue" in s}

    players = {"us": [], "them": []}
    for team in box.get("players", []):
        if not team.get("statistics"):
            continue
        side = "us" if is_us(team["team"]) else "them"
        table = team["statistics"][0]
        labels = table.get("labels") or table.get("names") or []
        for person in table.get("athletes", []):
            stats = person.get("stats") or []
            players[side].append({
                "name": person["athlete"]["displayName"],
                "starter": person.get("starter", False),
                "played": bool(stats),   # ESPN leaves this empty until he enters the game
                **dict(zip(labels, stats)),
            })
    for group in players.values():   # played first, then most points
        group.sort(key=lambda p: (p["played"], whole(p.get("PTS"))), reverse=True)

    return {
        "state": game["status"]["type"]["state"],
        "status": game["status"]["type"].get("shortDetail", ""),
        "start": start, "home": us["homeAway"] == "home",
        "us": side_info(us), "them": side_info(them), "place": get_place(),
        "team_stats": team_stats, "players": players,
        "inactive": {"us": find_inactive(data, us["team"]["id"], players["us"]),
                     "them": find_inactive(data, them["team"]["id"], players["them"])},
    }


def side_info(team):
    full_name = team["team"]["displayName"]
    return {"code": team["team"]["abbreviation"], "name": full_name,
            "nickname": team["team"].get("name") or full_name.split()[-1],
            "score": team.get("score", "0"),
            "quarters": [q.get("displayValue", "") for q in team.get("linescores", [])]}


def whole(text):
    try:
        return int(text)
    except (TypeError, ValueError):
        return 0


# ---------- PART 2: build the page ----------

def draw_skyline():
    """Makes up a row of buildings with lit windows, a little different each run."""
    buildings, windows, x = "", "", 0
    while x < 1600:
        width = random.randint(18, 34)
        in_front_of_sun = 725 < x < 860   # shorter here so the sun stays in view
        height = random.randint(24, 52) if in_front_of_sun else random.randint(34, 92)
        buildings += f'<rect x="{x}" y="{120 - height}" width="{width}" height="{height}"/>'
        for wx in range(x + 4, x + width - 5, 7):
            for wy in range(126 - height, 114, 9):
                if random.random() < 0.35:
                    twinkle = ' class="twinkle"' if random.random() < 0.12 else ""
                    windows += f'<rect{twinkle} x="{wx}" y="{wy}" width="3" height="4"/>'
        x += width + random.randint(-1, 3)
    return f'<g fill="#1c1f4f">{buildings}</g><g fill="#ffd47a">{windows}</g>'


def draw_scene():
    ripples = "".join(
        f'<rect class="ripple" style="animation-delay:-{n * 0.7:.1f}s" x="{800 - w / 2}" '
        f'y="{127 + n * 9}" width="{w}" height="2.5" rx="1"/>'
        for n, w in enumerate([130, 92, 118, 70, 88, 46]))
    return f"""<svg class="scene" viewBox="0 0 1600 180" preserveAspectRatio="xMidYMax slice"
aria-hidden="true"><defs>
<linearGradient id="water" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#b04a72"/>
<stop offset="1" stop-color="#0b1f4b"/></linearGradient>
<radialGradient id="glow"><stop offset="0" stop-color="#ffe59a" stop-opacity=".9"/>
<stop offset="1" stop-color="#ffe59a" stop-opacity="0"/></radialGradient>
<filter id="blur" x="-20%" y="-200%" width="140%" height="500%">
<feGaussianBlur stdDeviation="8"/></filter></defs>
<circle class="glow" cx="800" cy="78" r="100" fill="url(#glow)"/>
<circle cx="800" cy="78" r="50" fill="#ffe59a"/>{draw_skyline()}
<rect y="120" width="1600" height="60" fill="url(#water)"/><g fill="#ffd47a">{ripples}</g>
<g fill="#fff" opacity=".45" filter="url(#blur)"><ellipse class="fog" cx="680" cy="116" rx="130" ry="8"/>
<ellipse class="fog slow" cx="930" cy="104" rx="110" ry="7"/>
<ellipse class="fog slow" cx="420" cy="112" rx="170" ry="8"/>
<ellipse class="fog" cx="1200" cy="114" rx="180" ry="8"/></g></svg>"""


def draw_banners(names, side):
    flags = ""
    for n, name in enumerate(names):
        year = name.isdigit()
        flags += (f'<div class="flag {"" if n in (0, 3) else "gold"}" '
                  f'style="animation-delay:-{n * 1.1:.1f}s"><svg viewBox="0 0 40 40">'
                  '<circle cx="20" cy="20" r="17"/><path d="M20 3v34M3 20h34M8 8q10 12 0 24M32 8q-10 12 0 24"/>'
                  f'</svg><b>{name}</b><span>{"CHAMPIONS" if year else "NATION"}</span></div>')
    return f'<div class="flags {side}" aria-hidden="true">{flags}</div>'


STYLE = """
* { box-sizing: border-box; margin: 0; }
body { font: 16px -apple-system, "Segoe UI", Roboto, sans-serif; color: #fff;
  background: #0b1f4b; }
.flags { display: none; }
.sky { position: relative; min-height: 100vh; display: flex; flex-direction: column; background: linear-gradient(#33246f, #7d3377 32%, #c2436f 58%, #ff8a45 82%, #ffb75c);
  text-align: center; overflow: hidden; }
#bar { position: fixed; left: 0; top: 0; bottom: 0; width: 80px; overflow-y: auto;
  background: #081739; border-right: 1px solid #38508a; padding: 8px 6px; z-index: 5; }
#bar button { display: block; width: 100%; min-height: 60px; margin-bottom: 4px; padding: 8px 0 6px;
  border: 0; border-radius: 12px; background: none; color: #d3dcf2; font: 600 13px -apple-system,
  "Segoe UI", Roboto, sans-serif; }
#bar svg { display: block; width: 24px; height: 24px; margin: 0 auto 4px; fill: none;
  stroke: currentColor; stroke-width: 2; stroke-linecap: round; stroke-linejoin: round; }
#bar button.on { background: linear-gradient(#ffa255, #e9688a); color: #2a0d2c; }
main { margin-left: 80px; }
.page { display: none; }
.page.on { display: block; }
.inside { max-width: 600px; margin: 0 auto; padding: 0 12px 28px; }
#score .inside { width: 100%; padding-top: 18px; padding-bottom: 0; }
.mini { background: linear-gradient(100deg, #33246f, #c2436f 65%, #ff8a45); padding: 12px;
  font-weight: 800; font-size: 19px; text-align: center; text-shadow: 0 1px 5px #33246f; }
.mini span { display: block; font-size: 14px; font-weight: 600; margin-top: 2px; }
.mini em { font-style: normal; color: #ffe08a; }
.scene { display: block; width: 100%; height: 230px; flex: 1 0 230px; margin: 10px 0 0; }
.banner { font: italic 800 42px/.95 "Avenir Next Condensed", "Arial Narrow", sans-serif;
  text-transform: uppercase; padding-bottom: 16px; text-shadow: 0 0 22px #ffb75c, 0 2px 8px #33246f;
  animation: pulse 2.4s ease-in-out infinite; }
.slogan { color: #ffe08a; font-size: 19px; font-weight: 800; font-style: italic; }
.place { margin-top: 5px; font-size: 15px; font-weight: 700; }
.teams { display: flex; justify-content: space-between; margin-top: 8px; }
.teams div { width: 48%; }
.teams b { display: block; font: 800 78px/1 "Avenir Next Condensed", "Arial Narrow", sans-serif;
  text-shadow: 0 3px 14px #4b173d; }
.teams .us b { color: #ffe08a; }
.teams span { display: block; font-weight: 700; text-shadow: 0 1px 6px #4b173d; }
.status { display: inline-block; margin-top: 14px; padding: 7px 16px; border-radius: 20px;
  background: #0b1f4b; font-weight: 800; }
.live { background: #b3132b; }
.message { margin-top: 8px; font-weight: 700; text-shadow: 0 1px 6px #4b173d; }
h2 { font-size: 19px; color: #ffd9a0; margin: 24px 2px 10px; }
.stars > * + * { margin-top: 8px; }
.star { border-radius: 16px; padding: 12px 14px; display: flex; align-items: center;
  color: #2a0d2c; background: linear-gradient(#ffa255, #e9688a); }
.star b { width: 62px; font: 800 46px/1 "Avenir Next Condensed", "Arial Narrow", sans-serif; }
.star span { font-size: 17px; font-weight: 700; }
.star small { display: block; font-size: 14px; font-weight: 600; }
.theirs .star { color: #fff; background: linear-gradient(#5a3f94, #2f3a80); }
.card { background: #173067; border-radius: 16px; }
table { width: 100%; border-collapse: separate; border-spacing: 0; }
th, td { padding: 12px 6px; text-align: right; white-space: nowrap;
  font-variant-numeric: tabular-nums; }
td { border-top: 1px solid #38508a; }
th { font-size: 13px; color: #ffd08a; }
th:first-child, td:first-child { text-align: left; padding-left: 12px; font-weight: 600; }
th:last-child, td:last-child { padding-right: 12px; }
.big { font-weight: 800; color: #ffd08a; }
.player { padding: 11px 12px 12px; margin-bottom: 8px; }
.player header { display: flex; justify-content: space-between; align-items: baseline; }
.player header b { font-size: 18px; }
.player header span { font-weight: 800; font-size: 22px; color: #ffd08a; white-space: nowrap; }
.player header small { font-size: 13px; font-weight: 600; }
.nums { overflow: hidden; margin-top: 4px; }
.nums div { float: left; width: 20%; text-align: center; padding-top: 6px; font-weight: 700;
  white-space: nowrap; }
.nums i { display: block; font-style: normal; font-weight: 500; font-size: 13px; color: #b9c9ee; }
.waiting b { color: #d3dcf2; }
.waiting p { color: #b9c5e3; font-size: 15px; margin-top: 2px; }
.note { color: #d3dcf2; font-size: 14px; margin: 0 2px 10px; }
.sitting { list-style: none; padding: 0; }
.sitting li { padding: 11px 14px; }
.sitting li + li { border-top: 1px solid #38508a; }
.sitting b, .sitting span { display: block; }
.sitting span { color: #d3dcf2; font-size: 15px; margin-top: 2px; }
.compare { padding: 6px 14px 14px; }
.line { padding-top: 10px; }
.words { display: flex; justify-content: space-between; font-weight: 700; }
.words i { font-style: normal; font-weight: 500; color: #d3dcf2; font-size: 15px; }
.bar { display: flex; gap: 3px; height: 9px; margin-top: 5px; }
.bar u { display: block; border-radius: 3px; background: #8f7fd0; }
.bar u:first-child { background: #ff9a4d; }
.key { font-size: 13px; color: #d3dcf2; padding-top: 12px; }
footer { font-size: 13px; color: #c3cde2; margin: 18px 2px 0; }
.confetti { position: fixed; left: 80px; right: 0; top: 0; bottom: 0; overflow: hidden;
  pointer-events: none; z-index: 4; }
.confetti i { position: absolute; top: -40px; animation: fall linear 6 both; }
.confetti u { display: block; animation: sway1 ease-in-out infinite alternate; }
.confetti .sway2 { animation-name: sway2; }
@keyframes fall { from { transform: translateY(0); } to { transform: translateY(110vh); } }
@keyframes sway1 { from { transform: translateX(-16px) rotate(-50deg) rotateX(0deg); }
  to { transform: translateX(16px) rotate(70deg) rotateX(200deg); } }
@keyframes sway2 { from { transform: translateX(18px) rotate(80deg) rotateY(0deg); }
  to { transform: translateX(-18px) rotate(-40deg) rotateY(190deg); } }
@media (min-width: 800px) {   /* laptops, desktops and TVs */
  body { font-size: 19px; }
  #bar { width: 124px; padding: 14px 10px; }
  #bar button { min-height: 80px; font-size: 16px; cursor: pointer; }
  #bar button:hover:not(.on) { background: #1b3266; }
  #bar svg { width: 30px; height: 30px; }
  main { margin-left: 124px; }
  .confetti { left: 124px; }
  .inside { max-width: 1500px; padding: 0 36px 36px; }
  .mini { font-size: 28px; padding: 16px; }
  .mini span { font-size: 18px; }
  .banner { font-size: clamp(44px, min(5.6vw, 11vh), 104px); padding-bottom: 8px; }
  .slogan { font-size: 30px; }
  .place { font-size: 22px; }
  .teams { max-width: 1000px; margin: 8px auto 0; }
  .teams b { font-size: clamp(100px, min(14vw, 21vh), 230px); }
  .teams span { font-size: 24px; }
  .status { font-size: 23px; padding: 9px 24px; }
  .message { font-size: 23px; }
  h2 { font-size: 28px; margin-top: 30px; }
  .half { float: left; width: 49%; }
  .half + .half { margin-left: 2%; }
  .inside footer { clear: both; padding-top: 22px; font-size: 16px; }
  .star { padding: 20px 26px; }
  .star b { width: 120px; font-size: 76px; }
  .star span { font-size: 26px; }
  .star small { font-size: 19px; }
  .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(350px, 1fr)); gap: 14px; }
  .player { padding: 16px 18px 18px; margin: 0; }
  .player header b, .waiting b { font-size: 22px; }
  .player header span { font-size: 30px; }
  .nums div { font-size: 20px; padding-top: 9px; }
  .nums i, .player header small { font-size: 15px; }
  .note, .waiting p { font-size: 18px; }
  .sitting li { padding: 17px 22px; }
  .sitting b { font-size: 22px; }
  .sitting span { font-size: 18px; }
  th, td { padding: 24px; font-size: 28px; }
  th { font-size: 20px; }
  .compare { padding: 12px 30px 28px; }
  .line { padding-top: 22px; }
  .words { font-size: 26px; }
  .words i { font-size: 21px; }
  .bar { height: 18px; margin-top: 9px; }
  .key { font-size: 17px; }
}
@media (min-width: 1200px) and (min-height: 600px) {
  .teams { max-width: min(1000px, calc(100vw - 664px)); }
  .flags { display: grid; grid-template-columns: 112px 112px; gap: 16px 14px;
    position: absolute; top: 15vh; }
  .flags.left { left: 28px; }
  .flags.right { right: 28px; }
  .flag { height: clamp(140px, 21vh, 200px); padding-top: 12px; text-align: center; color: #fff;
    background: #1d428a; border-top: 5px solid #ffc72c; transform-origin: top center;
    clip-path: polygon(0 0, 100% 0, 100% 100%, 50% 84%, 0 100%);
    animation: hang 4.5s ease-in-out infinite alternate; }
  .flag.gold { background: #ffc72c; color: #14306b; border-top-color: #1d428a; }
  .flag svg { display: block; width: 34px; height: 34px; margin: 0 auto 4px; fill: none;
    stroke: currentColor; stroke-width: 2.5; }
  .flag b { display: block; font: 800 36px/1.05 "Avenir Next Condensed", "Arial Narrow", sans-serif; }
  .flag span { font-size: 13px; font-weight: 800; }
}
@keyframes hang { from { transform: rotate(-1.6deg); } to { transform: rotate(1.6deg); } }
.glow { animation: glow 6s ease-in-out infinite alternate; }
.fog { animation: drift 16s ease-in-out infinite alternate; }
.slow { animation-duration: 24s; animation-direction: alternate-reverse; }
.ripple { animation: ripple 3.5s ease-in-out infinite alternate; }
.twinkle { animation: twinkle 4s ease-in-out infinite alternate; }
@keyframes pulse { 50% { transform: scale(1.03); } }
@keyframes glow { from { opacity: .5; } to { opacity: 1; } }
@keyframes drift { from { transform: translateX(-50px); } to { transform: translateX(50px); } }
@keyframes ripple { from { transform: translateX(-9px); opacity: .35; }
  to { transform: translateX(9px); opacity: .85; } }
@keyframes twinkle { from { opacity: 1; } to { opacity: .2; } }
@media (prefers-reduced-motion: reduce) { * { animation: none !important; } .confetti { display: none; } }
"""


def message(game):
    if game["state"] == "pre":
        return f"Tip-off is at {game['start']:%I:%M %p}".replace(" 0", " ")
    gap = whole(game["us"]["score"]) - whole(game["them"]["score"])
    if game["state"] == "post":
        return f"{NICKNAME} win by {gap}!" if gap > 0 else f"{NICKNAME} lose by {-gap}"
    if gap == 0:
        return "Tied up"
    return f"{NICKNAME} up by {gap}" if gap > 0 else f"{NICKNAME} down by {-gap}"


def banner(game):
    """Big sign when the Warriors are ahead or have won. Otherwise, nothing."""
    ahead = whole(game["us"]["score"]) > whole(game["them"]["score"])
    if ahead and game["state"] == "in":
        text = f"{NICKNAME} are winning!"
    elif ahead and game["state"] == "post":
        text = f"{NICKNAME} won!"
    else:
        return ""
    return f'<div class="banner">{text}</div>'


def confetti(game):
    """Confetti falls on the Score page, but only after a Warriors win."""
    won = (game["state"] == "post"
           and whole(game["us"]["score"]) > whole(game["them"]["score"]))
    if not won and not TEST_CONFETTI:
        return ""
    pieces = ""
    for _ in range(90):
        size = random.randint(7, 13)
        shape = random.choice([f"width:{size}px;height:{size * 1.6:.0f}px",         # strip
                               f"width:{size}px;height:{size}px;border-radius:50%",  # dot
                               f"width:{size * 0.5:.0f}px;height:{size * 2.4:.0f}px"])  # ribbon
        color = random.choice(["#ffc72c", "#ffc72c", "#2f6be0", "#2f6be0", "#ffffff", "#ffe59a"])
        pieces += (f'<i style="left:{random.uniform(0, 98):.1f}%;'
                   f'animation-duration:{random.uniform(3.2, 6):.2f}s;'
                   f'animation-delay:{random.uniform(0, 5):.2f}s">'
                   f'<u class="sway{random.randint(1, 2)}" style="{shape};background:{color};'
                   f'animation-duration:{random.uniform(0.9, 1.9):.2f}s"></u></i>')
    return f'<div class="confetti" aria-hidden="true">{pieces}</div>'


def scoreboard(game):
    def side(name):
        team = game[name]
        score = "-" if game["state"] == "pre" else team["score"]
        return f'<div class="{name}"><b>{score}</b><span>{html.escape(team["name"])}</span></div>'

    day = f"{game['start']:%b} {game['start'].day}"
    status = {"in": "LIVE: " + game["status"], "pre": "Up next",
              "post": f"{game['status']}, {day}"}[game["state"]]
    live = "live" if game["state"] == "in" else ""
    place = f'<div class="place">{html.escape(game["place"])}</div>' if game["place"] else ""
    return (f'{confetti(game)}{banner(game)}<div class="slogan">{SLOGAN}</div>{place}'
            f'<div class="teams">{side("us")}{side("them")}</div>'
            f'<div class="status {live}">{html.escape(status)}</div>'
            f'<div class="message">{message(game)}</div>')


def quarters(game):
    count = max(len(game["us"]["quarters"]), len(game["them"]["quarters"]))
    if not count:
        return ""
    names = ["Q1", "Q2", "Q3", "Q4"] + [f"OT{n}" for n in range(1, 9)]
    head = "".join(f"<th>{names[i]}</th>" for i in range(max(count, 4)))
    rows = ""
    for team in (game["us"], game["them"]):
        cells = "".join(f"<td>{html.escape(q)}</td>" for q in team["quarters"])
        cells += "<td></td>" * (max(count, 4) - len(team["quarters"]))
        rows += f'<tr><td>{team["code"]}</td>{cells}<td class="big">{team["score"]}</td></tr>'
    return (f'<h2>By quarter</h2><div class="card"><table><tr><th></th>{head}'
            f'<th>Total</th></tr>{rows}</table></div>')


def leaders(players, team_name, kind):
    played = [p for p in players if p["played"]]
    if not played:
        return ""
    cards = ""
    for label, word in [("PTS", "points"), ("REB", "rebounds"), ("AST", "assists")]:
        best = max(played, key=lambda p: whole(p.get(label)))
        cards += (f'<div class="star"><b>{whole(best.get(label))}</b>'
                  f'<span>{html.escape(best["name"])}<small>{word}</small></span></div>')
    return (f'<div class="half"><h2>{html.escape(team_name)} leaders</h2>'
            f'<div class="stars {kind}">{cards}</div></div>')


def comparison(game):
    lines = ""
    for title, names in COMPARE:
        values = []
        for side in ("us", "them"):
            stats = game["team_stats"].get(side, {})
            values.append(next((stats[n] for n in names if n in stats), None))
        try:
            ours, theirs = (float(v) for v in values)
        except (TypeError, ValueError):
            continue   # this stat is not available yet
        share = 50 if ours + theirs == 0 else ours / (ours + theirs) * 100
        lines += (f'<div class="line"><div class="words"><span>{ours:g}</span><i>{title}</i>'
                  f'<span>{theirs:g}</span></div><div class="bar">'
                  f'<u style="width:{share:.0f}%"></u><u style="width:{100 - share:.0f}%"></u>'
                  '</div></div>')
    if not lines:
        return ""
    return (f'<h2>Team stats</h2><div class="card compare">{lines}'
            f'<p class="key">Left, orange: {NICKNAME}. Right, purple: '
            f'{html.escape(game["them"]["name"])}.</p></div>')


def player_cards(game, side):
    players, team = game["players"][side], game[side]
    if not players:
        return (f'<h2>{html.escape(team["nickname"])} players</h2>'
                '<p class="note">ESPN has not posted the players yet.</p>')
    not_in = "Did not play" if game["state"] == "post" else "Has not played yet"
    cards = ""
    for p in players:
        name = html.escape(p["name"]) + (" *" if p["starter"] else "")
        if p["played"]:
            nums = "".join(f'<div><i>{stat}</i>{html.escape(str(p.get(stat, "-")))}</div>'
                           for stat in PLAYER_STATS)
            cards += (f'<div class="card player"><header><b>{name}</b><span>'
                      f'{html.escape(str(p.get("PTS", "-")))} <small>PTS</small></span></header>'
                      f'<div class="nums">{nums}</div></div>')
        else:
            reason = game["inactive"][side].get(p["name"])
            text = f"Out: {html.escape(reason)}" if reason else not_in
            cards += f'<div class="card player waiting"><b>{name}</b><p>{text}</p></div>'
    played = sum(p["played"] for p in players)
    late = ""
    if whole(team["score"]) - sum(whole(p.get("PTS")) for p in players) > 5:
        late = " ESPN's player stats are behind the score right now."
    return (f'<h2>{html.escape(team["nickname"])} players</h2><p class="note">{len(players)} '
            f'players, {played} have played. * = starter.{late}</p>'
            f'<div class="grid">{cards}</div>')


def inactive_lists(game):
    cards = ""
    for side, team_name in [("us", NICKNAME), ("them", game["them"]["name"])]:
        people = game["inactive"][side]
        rows = "".join(f'<li><b>{html.escape(name)}</b><span>{html.escape(reason)}</span></li>'
                       for name, reason in people.items())
        cards += (f'<div class="half"><h2>{html.escape(team_name)} inactive ({len(people)})</h2>'
                  f'<ul class="card sitting">{rows or "<li>Nobody listed</li>"}</ul></div>')
    return cards


ICONS = {   # simple line drawings for the left bar
    "score": '<circle cx="12" cy="12" r="9"/><path d="M12 3v18M3 12h18M6 5q5 7 0 14M18 5q-5 7 0 14"/>',
    "leaders": '<path d="M12 3l2.7 5.8 6.3.8-4.6 4.4 1.2 6.3L12 17.2l-5.6 3.1 1.2-6.3L3 9.6l6.3-.8z"/>',
    "quarters": '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 3"/>',
    "team": '<path d="M5 20V11M12 20V4M19 20v-6"/>',
    "players": '<circle cx="12" cy="8" r="4"/><path d="M4 21q1-7 8-7t8 7"/>',
    "out": '<circle cx="12" cy="12" r="9"/><path d="M12 7v10M7 12h10"/>',
}


def build_pages(game):
    """Every page as: name -> (label in the left bar, icon, contents)."""
    us, them = game["us"], game["them"]
    now = f"{dt.datetime.now():%I:%M:%S %p}".lstrip("0")
    end = (f'<footer>Updated {now}. ESPN game clock: {html.escape(game["status"])}. '
           f'Version {VERSION}.<br>Fan project. Not affiliated with the NBA, the Golden State '
           'Warriors, or ESPN.</footer>')
    score = (html.escape(game["status"]) if game["state"] == "pre" else
             f'<em>{us["code"]} {us["score"]}</em> - {them["score"]} {them["code"]}')
    mini = f'<div class="mini">{score}<span>{html.escape(game["status"])}</span></div>'

    def page(contents):
        contents = contents or '<h2>Not ready yet</h2><p class="note">This fills in after tip-off.</p>'
        return f'{mini}<div class="inside">{contents}{end}</div>'

    ours, theirs = game["players"]["us"], game["players"]["them"]
    return {
        "score": ("Score", "score", scoreboard(game)),
        "leaders": ("Leaders", "leaders", page(leaders(ours, us["nickname"], "ours")
                                               + leaders(theirs, them["nickname"], "theirs"))),
        "quarters": ("Quarters", "quarters", page(quarters(game))),
        "team": ("Team", "team", page(comparison(game))),
        "ours": (us["nickname"], "players", page(player_cards(game, "us"))),
        "theirs": (them["nickname"], "players", page(player_cards(game, "them"))),
        "out": ("Out", "out", page(inactive_lists(game))),
    }


SCRIPT = """
function show(name) {
  var all = document.querySelectorAll('.page, #bar button');
  for (var i = 0; i < all.length; i++) {
    var on = all[i].id === name || all[i].getAttribute('data-page') === name;
    all[i].className = all[i].className.replace(' on', '') + (on ? ' on' : '');
  }
  window.scrollTo(0, 0);
  try { location.hash = 'page-' + name; } catch (error) {}
  remember('page', name);
}
// Remember the page and how far you scrolled, so an update does not lose your place
function remember(key, value) { try { sessionStorage.setItem('dubs-' + key, value); } catch (error) {} }
function recall(key) { try { return sessionStorage.getItem('dubs-' + key); } catch (error) { return null; } }
var spot = Number(recall('scroll')) || 0;
var start = location.hash.replace('#page-', '') || recall('page') || 'score';
show(document.getElementById(start) ? start : 'score');
window.scrollTo(0, spot);
window.addEventListener('scroll', function () { remember('scroll', window.scrollY); });
"""


def build_page(game, reload=False):
    refresh = f'<meta http-equiv="refresh" content="{REFRESH_SECONDS}">' if reload else ""
    bar = pages = ""
    for name, (label, icon, contents) in build_pages(game).items():
        bar += (f'<button class="tab" data-page="{name}" onclick="show(\'{name}\')">'
                f'<svg viewBox="0 0 24 24" aria-hidden="true">{ICONS[icon]}</svg>'
                f'{html.escape(label)}</button>')
        if name == "score":   # the sunset stays put while the numbers above it change
            pages += (f'<section class="page" id="score"><div class="sky"><div class="inside" '
                      f'id="in-score">{contents}</div>{draw_banners(LEFT_BANNERS, "left")}'
                      f'{draw_banners(RIGHT_BANNERS, "right")}{draw_scene()}</div></section>')
        else:
            pages += f'<section class="page" id="{name}"><div id="in-{name}">{contents}</div></section>'
    return (f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">{refresh}'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<title>{NICKNAME} live</title><style>{STYLE}</style></head><body>'
            f'<nav id="bar">{bar}</nav><main>{pages}</main><script>{SCRIPT}</script></body></html>')


# ---------- PART 3: show it and keep it updated ----------

def run_in_pythonista(game_id, game):
    view = ui.WebView()
    view.name = f"{NICKNAME} live"
    view.load_html(build_page(game))
    view.present("fullscreen")
    time.sleep(2)
    while view.on_screen and game["state"] != "post":
        for _ in range(REFRESH_SECONDS):   # short naps so closing the page stops it fast
            time.sleep(1)
            if not view.on_screen:
                return
        try:
            game = get_game(game_id)
        except Exception as error:
            print("Missed one update, trying again:", error)
            continue
        # Swap in the new numbers without changing which page you are on
        for name, (_, _, contents) in build_pages(game).items():
            view.eval_js(f"document.getElementById('in-{name}').innerHTML = {json.dumps(contents)}")


def run_on_computer(game_id, game):
    file = Path("warriors_live.html").resolve()

    def save():
        file.write_text(build_page(game, game["state"] != "post"), encoding="utf-8")

    save()
    webbrowser.open(file.as_uri())
    print("Opened", file)
    while game["state"] != "post":
        time.sleep(REFRESH_SECONDS)
        try:
            game = get_game(game_id)
            save()
        except Exception as error:
            print("Missed one update, trying again:", error)


def main():
    try:
        game_id = find_game()
        game = get_game(game_id)
    except Exception as error:
        print("Could not get the game:", error)
        print("Check your internet and try again.")
        return
    try:
        (run_in_pythonista if ui else run_on_computer)(game_id, game)
    except KeyboardInterrupt:
        print("Stopped.")


if __name__ == "__main__":
    main()
