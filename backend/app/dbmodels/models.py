# -*- coding: utf-8 -*-
"""Contains models related to stats"""
from django.contrib.postgres.fields import ArrayField
from django.db import models


class Game(models.Model):
    class Meta:
        db_table = 'game'

    id = models.UUIDField(primary_key=True)
    date = models.DateField(null=False, db_index=True)
    # Such as 2025-26. Blank for the sample data.
    season = models.CharField(max_length=7, blank=True, default='', db_default='')
    # 'nba' or 'sample'. The dashboard uses this to credit NBA.com.
    source = models.CharField(max_length=20, default='sample', db_default='sample')


class Team(models.Model):
    class Meta:
        db_table = 'team'

    id = models.UUIDField(primary_key=True)
    name = models.TextField(null=False)


class Player(models.Model):
    class Meta:
        db_table = 'player'

    id = models.UUIDField(primary_key=True)
    team = models.ForeignKey(Team, null=False, on_delete=models.PROTECT)
    name = models.TextField(null=False)


class Possession(models.Model):
    class Meta:
        db_table = 'possession'

    id = models.UUIDField(primary_key=True)
    game = models.ForeignKey(Game, on_delete=models.CASCADE, db_index=True, null=False)
    offensive_team = models.ForeignKey(
        Team, on_delete=models.PROTECT, db_index=True, null=False, related_name='offensive_possessions',
    )
    defensive_team = models.ForeignKey(
        Team, on_delete=models.PROTECT, db_index=True, null=False, related_name='defensive_possessions',
    )
    offensive_player_ids = ArrayField(models.UUIDField(), size=5)
    defensive_player_ids = ArrayField(models.UUIDField(), size=5)
    period = models.SmallIntegerField(null=False)
    seconds = models.FloatField(null=False)
    fg2_made = models.IntegerField(null=False)
    fg2_attempted = models.IntegerField(null=False)
    fg3_made = models.IntegerField(null=False)
    fg3_attempted = models.IntegerField(null=False)
    fg_made = models.IntegerField(null=False)
    fg_attempted = models.IntegerField(null=False)
    ft_made = models.IntegerField(null=False)
    ft_attempted = models.IntegerField(null=False)
    rebounds_offense = models.IntegerField(null=False)
    rebounds_defense = models.IntegerField(null=False)
    rebound_opportunities = models.IntegerField(null=False)
    assists = models.IntegerField(null=False)
    steals = models.IntegerField(null=False)
    turnovers = models.IntegerField(null=False)
    blocks = models.IntegerField(null=False)
    offensive_fouls = models.IntegerField(null=False)
    defensive_fouls = models.IntegerField(null=False)
    shooting_fouls = models.IntegerField(null=False)
    points = models.IntegerField(null=False)
    shot_attempts = models.IntegerField(null=False)
    shot_attempt_points = models.IntegerField(null=False)
    ft_potential_points = models.IntegerField(null=False)
    transition_take_fouls = models.IntegerField(null=False)


class LineupTotal(models.Model):
    """One season's totals for a group of 1 to 5 teammates.

    app.helpers.totals keeps these matched to the saved possessions. ``off_``
    fields cover possessions the group played on offense. ``def_`` fields cover
    the ones it defended, so their shots and points are the opponent's.
    """

    class Meta:
        db_table = 'lineup_total'
        constraints = [
            # Also the index for reading one season, lineup size and team.
            models.UniqueConstraint(
                fields=['season', 'lineup_size', 'team', 'player_ids'],
                name='lineup_total_unique_lineup',
            ),
        ]

    season = models.CharField(max_length=7, blank=True)
    lineup_size = models.SmallIntegerField()
    # The unique constraint covers reads, so a separate index would only add size.
    team = models.ForeignKey(Team, on_delete=models.PROTECT, db_index=False)
    # Sorted, so a lineup always has the same key
    player_ids = ArrayField(models.UUIDField(), size=5)
    off_possessions = models.PositiveIntegerField()
    off_points = models.IntegerField()
    off_shot_attempts = models.IntegerField()
    off_fg2_made = models.IntegerField()
    off_fg2_attempted = models.IntegerField()
    off_fg3_made = models.IntegerField()
    off_fg3_attempted = models.IntegerField()
    off_fg_made = models.IntegerField()
    off_fg_attempted = models.IntegerField()
    off_ft_made = models.IntegerField()
    off_ft_attempted = models.IntegerField()
    off_rebounds_offense = models.IntegerField()
    off_rebounds_defense = models.IntegerField()
    off_rebound_opportunities = models.IntegerField()
    off_assists = models.IntegerField()
    off_steals = models.IntegerField()
    off_turnovers = models.IntegerField()
    off_blocks = models.IntegerField()
    off_offensive_fouls = models.IntegerField()
    off_defensive_fouls = models.IntegerField()
    off_shooting_fouls = models.IntegerField()
    off_shot_attempt_points = models.IntegerField()
    off_ft_potential_points = models.IntegerField()
    off_transition_take_fouls = models.IntegerField()
    def_possessions = models.PositiveIntegerField()
    def_points = models.IntegerField()
    def_shot_attempts = models.IntegerField()
    def_fg2_made = models.IntegerField()
    def_fg2_attempted = models.IntegerField()
    def_fg3_made = models.IntegerField()
    def_fg3_attempted = models.IntegerField()
    def_fg_made = models.IntegerField()
    def_fg_attempted = models.IntegerField()
    def_ft_made = models.IntegerField()
    def_ft_attempted = models.IntegerField()
    def_rebounds_offense = models.IntegerField()
    def_rebounds_defense = models.IntegerField()
    def_rebound_opportunities = models.IntegerField()
    def_assists = models.IntegerField()
    def_steals = models.IntegerField()
    def_turnovers = models.IntegerField()
    def_blocks = models.IntegerField()
    def_offensive_fouls = models.IntegerField()
    def_defensive_fouls = models.IntegerField()
    def_shooting_fouls = models.IntegerField()
    def_shot_attempt_points = models.IntegerField()
    def_ft_potential_points = models.IntegerField()
    def_transition_take_fouls = models.IntegerField()
