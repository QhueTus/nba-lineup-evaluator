"""Download NBA.com data with nba_api, saving each game's responses locally.

nba_api is imported only when needed because the deployed API does not install it.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Callable

from app.nba.possessions import Action, Stint


class NBADataError(RuntimeError):
    """NBA.com did not return usable data."""


def result_set_rows(result_set: dict[str, Any]) -> list[dict[str, Any]]:
    return [dict(zip(result_set["headers"], row)) for row in result_set["rowSet"]]


class NBAClient:
    def __init__(
        self,
        cache_dir: Path,
        delay: float = 1.5,
        timeout: int = 45,
        attempts: int = 3,
        refresh: bool = False,
    ):
        self.cache_dir = cache_dir
        self.delay = delay
        self.timeout = timeout
        self.attempts = attempts
        self.refresh = refresh
        self._refreshed: set[Path] = set()

    def _request(self, label: str, make_request: Callable[[], Any]) -> dict[str, Any]:
        error: Exception | None = None
        for attempt in range(1, self.attempts + 1):
            try:
                data = make_request().get_dict()
                # Pause between requests because NBA.com limits rapid ones.
                time.sleep(self.delay)
                return data
            except Exception as exc:  # nba_api can raise network, JSON and key errors
                error = exc
                if attempt < self.attempts:
                    time.sleep(self.delay + 5 * attempt)
        raise NBADataError(
            f"Could not download {label} after {self.attempts} attempts "
            f"({type(error).__name__}: {error})"
        ) from error

    def _game_data(
        self,
        game_id: str,
        name: str,
        make_request: Callable[[], Any],
        is_valid: Callable[[dict[str, Any]], bool],
    ) -> dict[str, Any]:
        path = self.cache_dir / f"{game_id}_{name}.json"
        use_saved = not self.refresh or path in self._refreshed
        if use_saved and path.exists():
            return json.loads(path.read_text(encoding="utf-8"))

        data = self._request(f"{name} for game {game_id}", make_request)
        # Do not save an empty response, or every later run would reuse it.
        if not is_valid(data):
            raise NBADataError(f"NBA.com returned no {name} for game {game_id}")
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        # Rename a finished file into place so a stopped import cannot leave a
        # partial one.
        partial = path.with_suffix(".partial")
        partial.write_text(json.dumps(data), encoding="utf-8")
        partial.replace(path)
        self._refreshed.add(path)
        return data

    def schedule(self, season: str) -> list[dict[str, Any]]:
        """Return one row per team for each regular season game played."""
        from nba_api.stats.endpoints import LeagueGameLog

        data = self._request(
            f"the {season} game list",
            lambda: LeagueGameLog(
                season=season,
                season_type_all_star="Regular Season",
                timeout=self.timeout,
            ),
        )
        return result_set_rows(data["resultSets"][0])

    def play_by_play(self, game_id: str) -> list[Action]:
        from nba_api.stats.endpoints import PlayByPlayV3

        data = self._game_data(
            game_id,
            "play_by_play",
            lambda: PlayByPlayV3(game_id=game_id, timeout=self.timeout),
            lambda d: bool((d.get("game") or {}).get("actions")),
        )
        return data["game"]["actions"]

    def rotation(
        self, game_id: str
    ) -> tuple[dict[int, list[Stint]], dict[int, dict[int, str]]]:
        """Return each team's stints and player names, keyed by team ID."""
        from nba_api.stats.endpoints import GameRotation

        data = self._game_data(
            game_id,
            "rotation",
            lambda: GameRotation(game_id=game_id, timeout=self.timeout),
            lambda d: len(d.get("resultSets") or []) == 2
            and all(s["rowSet"] for s in d["resultSets"]),
        )
        stints: dict[int, list[Stint]] = {}
        names: dict[int, dict[int, str]] = {}
        for result_set in data["resultSets"]:
            for row in result_set_rows(result_set):
                team_id, player_id = row["TEAM_ID"], row["PERSON_ID"]
                stints.setdefault(team_id, []).append(
                    (player_id, row["IN_TIME_REAL"], row["OUT_TIME_REAL"])
                )
                name = f"{row['PLAYER_FIRST'] or ''} {row['PLAYER_LAST'] or ''}".strip()
                names.setdefault(team_id, {})[player_id] = name
        return stints, names
