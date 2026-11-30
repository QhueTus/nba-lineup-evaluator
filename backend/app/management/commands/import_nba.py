"""Import NBA games from NBA.com. Run this from your computer, not the deployed API."""

from __future__ import annotations

import re
import uuid
from contextlib import nullcontext
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from app.helpers.totals import (
    TotalsOutOfSyncError,
    add_game,
    lock_totals,
    rebuild_totals,
    remove_game,
)
from app.models import Game, LineupTotal, Player, Possession, Team
from app.nba.client import NBAClient, NBADataError
from app.nba.possessions import BuiltPossession, build_possessions

SOURCE = "nba"
BATCH_SIZE = 1000

# Built totals that must match NBA.com's game list before a game is saved
OFFENSE_CHECKS = {
    "points": "PTS",
    "fg_made": "FGM",
    "fg_attempted": "FGA",
    "fg3_made": "FG3M",
    "fg3_attempted": "FG3A",
    "ft_made": "FTM",
    "ft_attempted": "FTA",
    "assists": "AST",
}
DEFENSE_CHECKS = {"steals": "STL", "blocks": "BLK"}


def nba_uuid(kind: str, nba_id: int | str) -> uuid.UUID:
    """Return the same UUID for an NBA ID every time, so imports can be rerun."""
    return uuid.uuid5(uuid.NAMESPACE_URL, f"https://www.nba.com/{kind}/{nba_id}")


def find_mismatches(
    possessions: list[BuiltPossession], team_rows: list[dict[str, Any]]
) -> list[str]:
    mismatches = []
    for row in team_rows:
        offense = [p for p in possessions if p.offense == row["TEAM_ID"]]
        defense = [p for p in possessions if p.defense == row["TEAM_ID"]]
        for checks, group in ((OFFENSE_CHECKS, offense), (DEFENSE_CHECKS, defense)):
            for stat, column in checks.items():
                built = sum(p.stats[stat] for p in group)
                if built != row[column]:
                    mismatches.append(
                        f"{row['TEAM_ABBREVIATION']} {column}: built {built}, "
                        f"NBA.com has {row[column]}"
                    )
    return mismatches


@dataclass
class ScheduledGame:
    nba_id: str
    date: str
    rows: list[dict[str, Any]]

    @property
    def label(self) -> str:
        teams = " vs. ".join(sorted(row["TEAM_ABBREVIATION"] for row in self.rows))
        return f"{self.date} {teams} ({self.nba_id})"


class Command(BaseCommand):
    help = "Import NBA regular season possessions and lineups from NBA.com."

    def add_arguments(self, parser):
        scope = parser.add_mutually_exclusive_group(required=True)
        scope.add_argument("--team", help="Team abbreviation, such as BOS")
        scope.add_argument(
            "--all-teams",
            action="store_true",
            help="Include every team",
        )
        parser.add_argument("--season", default="2025-26", help="Such as 2025-26")
        parser.add_argument(
            "--limit", type=int, help="Use only the first N games of the season"
        )
        parser.add_argument(
            "--replace-existing",
            action="store_true",
            help="Delete ALL games, teams, players and possessions before importing",
        )
        parser.add_argument(
            "--refresh",
            action="store_true",
            help="Download and import selected games again, even if already saved",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Download and check games without using the database",
        )
        parser.add_argument(
            "--delay", type=float, default=1.5, help="Seconds between NBA.com requests"
        )
        parser.add_argument(
            "--cache-dir", type=Path, default=Path(settings.BASE_DIR) / "nba_cache"
        )

    def handle(self, *args, **options):
        if not re.fullmatch(r"\d{4}-\d{2}", options["season"]):
            raise CommandError("--season must look like 2025-26")
        if options["limit"] is not None and options["limit"] < 1:
            raise CommandError("--limit must be at least 1")
        if options["delay"] < 0:
            raise CommandError("--delay cannot be negative")

        replace, dry_run = options["replace_existing"], options["dry_run"]
        if not dry_run:
            # Check this before starting what could be a long download.
            database = settings.DATABASES["default"]
            self.stdout.write(f"Database: {database['NAME']} on {database['HOST']}")
            self.check_existing_data(replace)

        client = NBAClient(
            options["cache_dir"], delay=options["delay"], refresh=options["refresh"]
        )
        try:
            games = self.select_games(client, options)
        except ImportError as exc:
            raise CommandError(
                "nba_api is not installed. Run: pip install -r requirements-import.txt"
            ) from exc
        except NBADataError as exc:
            raise CommandError(str(exc)) from exc

        selected = len(games)
        if not (dry_run or replace or options["refresh"]):
            saved = set(Game.objects.filter(source=SOURCE).values_list("id", flat=True))
            games = [g for g in games if nba_uuid("game", g.nba_id) not in saved]
        self.stdout.write(
            f"Selected {selected} games; {selected - len(games)} already imported"
        )

        # Download and check every game before changing the database.
        ready, failed = [], []
        for number, game in enumerate(games, 1):
            try:
                count = len(self.build(client, game)[0])
            except (NBADataError, ValueError, KeyError) as exc:
                failed.append(game)
                self.stderr.write(f"[{number}/{len(games)}] SKIPPED {game.label}: {exc}")
            else:
                ready.append(game)
                self.stdout.write(
                    f"[{number}/{len(games)}] {game.label}: {count} possessions"
                )

        if replace and failed and not dry_run:
            raise CommandError(
                f"{len(failed)} games failed, so nothing was replaced. Run the "
                "command again to retry them; finished downloads are saved."
            )
        if dry_run:
            self.stdout.write(f"Dry run: {len(ready)} games passed. Nothing was saved.")
        elif ready:
            try:
                self.save_games(client, ready, options["season"], replace)
            except TotalsOutOfSyncError as exc:
                raise CommandError(str(exc)) from exc
            self.stdout.write(self.style.SUCCESS(f"Imported {len(ready)} games"))
        if failed:
            raise CommandError(
                f"{len(failed)} games failed. Run the command again to retry them."
            )

    def check_existing_data(self, replace: bool) -> None:
        if replace:
            return
        has_other_games = Game.objects.exclude(source=SOURCE).exists()
        has_only_teams = Team.objects.exists() and not Game.objects.exists()
        if has_other_games or has_only_teams:
            raise CommandError(
                "This database has data that is not from the NBA, such as the "
                "fictional sample. To delete ALL existing games, teams, players and "
                "possessions and use NBA data instead, add --replace-existing."
            )

    def select_games(
        self, client: NBAClient, options: dict[str, Any]
    ) -> list[ScheduledGame]:
        games: dict[str, ScheduledGame] = {}
        for row in client.schedule(options["season"]):
            game = games.setdefault(
                row["GAME_ID"], ScheduledGame(row["GAME_ID"], row["GAME_DATE"], [])
            )
            game.rows.append(row)

        # Skip games in progress, which have no result yet.
        selected = [
            game
            for game in games.values()
            if len(game.rows) == 2 and all(row["WL"] for row in game.rows)
        ]
        if options["team"]:
            team = options["team"].upper()
            selected = [
                game
                for game in selected
                if any(row["TEAM_ABBREVIATION"] == team for row in game.rows)
            ]
        if not selected:
            raise CommandError(
                f"No finished {options['season']} games found. Check the season "
                "and team abbreviation."
            )
        selected.sort(key=lambda game: (game.date, game.nba_id))
        return selected[: options["limit"]]

    def build(self, client: NBAClient, game: ScheduledGame):
        rotations, names = client.rotation(game.nba_id)
        possessions = build_possessions(client.play_by_play(game.nba_id), rotations)
        mismatches = find_mismatches(possessions, game.rows)
        if mismatches:
            raise ValueError("; ".join(mismatches))
        return possessions, names

    def save_games(
        self, client: NBAClient, games: list[ScheduledGame], season: str, replace: bool
    ) -> None:
        # A replacement succeeds or fails as a whole. Otherwise, each game is saved
        # separately so a stopped import can continue where it left off.
        with transaction.atomic() if replace else nullcontext():
            if replace:
                lock_totals()
                LineupTotal.objects.all().delete()
                Possession.objects.all().delete()
                Player.objects.all().delete()
                Game.objects.all().delete()
                Team.objects.all().delete()
            for game in games:
                # Rebuild from saved files so a full season is not kept in memory.
                possessions, names = self.build(client, game)
                with transaction.atomic():
                    self.save_game(
                        game, possessions, names, season, update_totals=not replace
                    )
            if replace:
                # Updating the same totals for every game in one long transaction
                # would leave many old row versions, so build them once at the end.
                rebuild_totals()

    def save_game(
        self,
        game: ScheduledGame,
        possessions: list[BuiltPossession],
        names: dict[int, dict[int, str]],
        season: str,
        update_totals: bool = True,
    ) -> None:
        game_uuid = nba_uuid("game", game.nba_id)
        if update_totals:
            # Do this before anything else changes, while the game still has its
            # old possessions and season.
            lock_totals()
            remove_game(game_uuid)
        Team.objects.bulk_create(
            [
                Team(id=nba_uuid("team", row["TEAM_ID"]), name=row["TEAM_NAME"])
                for row in game.rows
            ],
            update_conflicts=True,
            unique_fields=["id"],
            update_fields=["name"],
        )
        # A player's team is the one from the last game saved. Lineups use each
        # possession's team, so they stay correct for traded players.
        Player.objects.bulk_create(
            [
                Player(
                    id=nba_uuid("player", player_id),
                    team_id=nba_uuid("team", team_id),
                    name=name,
                )
                for team_id, players in names.items()
                for player_id, name in players.items()
            ],
            update_conflicts=True,
            unique_fields=["id"],
            update_fields=["name", "team"],
        )
        Game.objects.update_or_create(
            id=game_uuid,
            defaults={"date": game.date, "season": season, "source": SOURCE},
        )
        Possession.objects.filter(game_id=game_uuid).delete()
        Possession.objects.bulk_create(
            [
                Possession(
                    id=nba_uuid("possession", f"{game.nba_id}/{number}"),
                    game_id=game_uuid,
                    offensive_team_id=nba_uuid("team", p.offense),
                    defensive_team_id=nba_uuid("team", p.defense),
                    offensive_player_ids=[
                        nba_uuid("player", x) for x in p.offensive_players
                    ],
                    defensive_player_ids=[
                        nba_uuid("player", x) for x in p.defensive_players
                    ],
                    period=p.period,
                    seconds=p.seconds,
                    **p.stats,
                )
                for number, p in enumerate(possessions, 1)
            ],
            batch_size=BATCH_SIZE,
        )
        if update_totals:
            add_game(game_uuid)
