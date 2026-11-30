import { ChangeDetectionStrategy, ChangeDetectorRef, Component, OnDestroy, OnInit, inject } from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { Subscription } from 'rxjs';
import { DatasetService, DatasetSummary } from '../_services/dataset.service';
import {
  CounterStat,
  CounterType,
  LineupsService,
  LineupSummaryRecord,
  SuggestedCounterLineup,
} from '../_services/lineups.service';

export interface MetricDefinition {
  code: string;
  name: string;
  category: 'Efficiency' | 'Four Factors' | 'Shooting & Spacing' | 'Counter Matchups';
  formula: string;
  explanation: string;
  coachingContext: string;
}

@Component({
  selector: 'lineups-summary-component',
  standalone: true,
  imports: [CommonModule, FormsModule],
  templateUrl: './lineups-summary.component.html',
  styleUrl: './lineups-summary.component.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class LineupsSummaryComponent implements OnInit, OnDestroy {
  private readonly lineupsService = inject(LineupsService);
  private readonly datasetService = inject(DatasetService);
  private readonly cdr = inject(ChangeDetectorRef);

  // Keep both the raw aggregate set and the filtered view so sorting, searching,
  // and pagination remain fast without refetching the backend on every change.
  lineups: LineupSummaryRecord[] = [];
  filteredLineups: LineupSummaryRecord[] = [];
  isLoading = false;
  errorMessage = '';
  suggestedCounterError = '';

  // Highlights skip small samples. The table below them still shows every lineup.
  readonly highlightMinPossessions = 30;

  counterTypes: CounterType[] = [];
  selectedCounterType = 'rebounding';
  isCounterLoading = false;
  suggestedCounterLineup: SuggestedCounterLineup | null = null;
  // The team used for the result on screen, which can differ from selectedTeam
  // while a new request is loading.
  counterTeamName = '';
  private counterRequest?: Subscription;
  showGlossary = false;
  glossaryActiveCategory: string = 'All';

  lineupSize = 5;
  minPossessions = 0;
  selectedTeam = '';
  searchQuery = '';
  activeMetricTab: 'core' | 'four_factors' | 'shooting' = 'core';

  sortColumn: keyof LineupSummaryRecord = 'total_possessions';
  sortAsc = false;

  currentPage = 1;
  pageSize = 10;
  readonly pageSizeOptions = [10, 25, 50];

  // Stays null until it loads, or if it cannot be loaded.
  dataset: DatasetSummary | null = null;
  teams = [{ id: '', name: 'All Teams' }];

  readonly metricsGlossary: MetricDefinition[] = [
    {
      code: 'ORtg',
      name: 'Offensive Rating',
      category: 'Efficiency',
      formula: '(Points Scored / Offensive Possessions) * 100',
      explanation: 'Estimates points produced per 100 offensive possessions.',
      coachingContext: 'Neutralizes pace differences to reveal true scoring potency.'
    },
    {
      code: 'DRtg',
      name: 'Defensive Rating',
      category: 'Efficiency',
      formula: '(Points Allowed / Defensive Possessions) * 100',
      explanation: 'Estimates points conceded per 100 defensive possessions.',
      coachingContext: 'Lower indicates a stingier defensive unit.'
    },
    {
      code: 'NetRtg',
      name: 'Net Rating Differential',
      category: 'Efficiency',
      formula: 'ORtg - DRtg',
      explanation: 'Point differential per 100 possessions.',
      coachingContext: 'The definitive indicator of aggregate lineup dominance.'
    },
    {
      code: 'eFG%',
      name: 'Effective Field Goal %',
      category: 'Four Factors',
      formula: '(FGM + 0.5 * 3PM) / FGA',
      explanation: 'Adjusts shooting accuracy by weighting 3-pointers at 1.5x.',
      coachingContext: 'Dean Oliver Factor #1: Quantifies true live-ball shooting efficiency.'
    },
    {
      code: 'TOV%',
      name: 'Turnover Rate',
      category: 'Four Factors',
      formula: '(Turnovers / Possessions) * 100',
      explanation: 'Percentage of possessions terminating in a turnover.',
      coachingContext: 'Dean Oliver Factor #2: Valuing ball security and transition prevention.'
    },
    {
      code: 'OREB% / DREB%',
      name: 'Rebound Rates',
      category: 'Four Factors',
      formula: 'Rebounds Grabbed / Rebound Opportunities',
      explanation: 'Share of available missed shots secured on either end.',
      coachingContext: 'Dean Oliver Factor #3: Critical counter-metric against jumbo frontcourts.'
    },
    {
      code: 'FTR',
      name: 'Free Throw Rate',
      category: 'Four Factors',
      formula: 'FTA / FGA',
      explanation: 'Ratio of free throw attempts generated per field goal shot.',
      coachingContext: 'Dean Oliver Factor #4: Measures paint pressure and whistle generation.'
    },
    {
      code: 'TS%',
      name: 'True Shooting %',
      category: 'Shooting & Spacing',
      formula: 'Points / (2 * (FGA + 0.44 * FTA))',
      explanation: 'Comprehensive scoring efficiency accounting for 2s, 3s, and FTs.',
      coachingContext: 'The premier holistic benchmark for scoring productivity.'
    },
    {
      code: '3PAr',
      name: '3-Point Attempt Rate',
      category: 'Shooting & Spacing',
      formula: '3PA / FGA',
      explanation: 'Proportion of total field goals taken from beyond the arc.',
      coachingContext: 'Evaluates perimeter spacing and floor gravity.'
    },
    {
      code: '3P%',
      name: '3-Point Percentage (Own or Opponent)',
      category: 'Counter Matchups',
      formula: '3PM / 3PA',
      explanation: 'Share of 3-point attempts made. Opp stats cover the possessions a lineup defends, and Opp 3PAr is opponent 3PA / FGA.',
      coachingContext: 'Used to counter perimeter shooting teams. Can swing widely when a lineup has few attempts.'
    },
    {
      code: 'Opp 2P%',
      name: 'Opponent 2-Point Percentage',
      category: 'Counter Matchups',
      formula: 'Opponent 2PM / Opponent 2PA',
      explanation: 'Share of all opponent 2-point attempts made. The data has no shot locations, so it is not limited to the paint.',
      coachingContext: 'Used to counter inside scoring teams. Lower is better.'
    },
    {
      code: 'Blocks / Fouls per 100',
      name: 'Defensive Block and Foul Rates',
      category: 'Counter Matchups',
      formula: '(Blocks or Defensive Fouls / Defensive Possessions) * 100',
      explanation: 'Blocks or defensive fouls by the lineup per 100 possessions it defends.',
      coachingContext: 'Blocks help counter inside scoring teams. Fewer fouls help counter foul-drawing teams.'
    }
  ];

  readonly glossaryCategories = [
    'All',
    'Efficiency',
    'Four Factors',
    'Shooting & Spacing',
    'Counter Matchups',
  ];

  ngOnInit(): void {
    this.refreshData();
  }

  ngOnDestroy(): void {
    this.counterRequest?.unsubscribe();
  }

  refreshData(): void {
    this.fetchDataset();
    this.fetchLineups();
    this.fetchCounterTypes();
    this.fetchSuggestedCounter();
  }

  fetchDataset(): void {
    this.datasetService.summary$.subscribe({
      next: (dataset) => {
        this.dataset = dataset;
        this.teams = [{ id: '', name: 'All Teams' }, ...dataset.teams];
        this.cdr.markForCheck();
      },
      // Lineups still load, but only the All Teams option is available.
      error: () => {},
    });
  }

  fetchCounterTypes(): void {
    if (this.counterTypes.length) return;

    this.lineupsService.getCounterTypes().subscribe({
      next: (types) => {
        this.counterTypes = types;
        this.cdr.markForCheck();
      },
      // Without the list, the picker stays hidden and the default type is used.
      // Refresh Data tries again.
      error: () => this.cdr.markForCheck(),
    });
  }

  fetchLineups(): void {
    // Request the current lineup slice using the active filter state so the UI
    // stays aligned with the backend's aggregate dataset.
    this.isLoading = true;
    this.errorMessage = '';

    this.lineupsService
      .getLineupsLeagueSummary({
        lineup_size: this.lineupSize,
        min_possessions: this.minPossessions,
        team_id: this.selectedTeam,
      })
      .subscribe({
        next: (res) => {
          this.lineups = res.apiResponse || [];
          this.applyFiltersAndSort();
          this.isLoading = false;
          this.cdr.markForCheck();
        },
        error: (err) => {
          this.isLoading = false;
          this.errorMessage = err?.errorMessages?.[0] || 'Failed to retrieve lineup data.';
          this.cdr.markForCheck();
        },
      });
  }

  fetchSuggestedCounter(): void {
    // Cancel any earlier request so a slow response cannot replace a newer one.
    this.counterRequest?.unsubscribe();
    this.isCounterLoading = true;
    this.suggestedCounterError = '';
    const teamId = this.selectedTeam;

    this.counterRequest = this.lineupsService
      .getSuggestedCounterLineup({
        counterType: this.selectedCounterType,
        minPossessions: this.highlightMinPossessions,
        teamId,
      })
      .subscribe({
        next: (data) => {
          this.suggestedCounterLineup = data;
          this.counterTeamName = teamId
            ? this.teams.find((team) => team.id === teamId)?.name || 'the selected team'
            : '';
          this.isCounterLoading = false;
          this.cdr.markForCheck();
        },
        error: (err) => {
          this.suggestedCounterLineup = null;
          this.suggestedCounterError =
            err?.errorMessages?.[0] || 'Failed to retrieve the suggested counter lineup.';
          this.isCounterLoading = false;
          this.cdr.markForCheck();
        },
      });
  }

  onTeamChange(): void {
    this.onFilterChange();
    this.fetchSuggestedCounter();
  }

  hasLowerIsBetter(lineup: SuggestedCounterLineup): boolean {
    return lineup.counter.stats.some((stat) => stat.lower_is_better);
  }

  formatCounterStat(stat: CounterStat): string {
    if (stat.value === null) return 'N/A';
    switch (stat.unit) {
      case 'percent':
        return `${stat.value.toFixed(1)}%`;
      case 'signed':
        return `${stat.value > 0 ? '+' : ''}${stat.value.toFixed(1)}`;
      case 'ratio':
        return stat.value.toFixed(2);
      default:
        return stat.value.toFixed(1);
    }
  }

  onFilterChange(): void {
    this.currentPage = 1;
    this.fetchLineups();
  }

  onSearchChange(): void {
    this.currentPage = 1;
    this.applyFiltersAndSort();
  }

  applyFiltersAndSort(): void {
    // Search and sort operate on the source aggregate list, preserving the full
    // dataset for the KPI cards and other derived views.
    let result = [...this.lineups];

    if (this.searchQuery.trim()) {
      const q = this.searchQuery.toLowerCase().trim();
      result = result.filter((row) =>
        row.players.some((p) => p.name.toLowerCase().includes(q))
      );
    }

    result.sort((a, b) => {
      const valA = (a[this.sortColumn] as number) ?? 0;
      const valB = (b[this.sortColumn] as number) ?? 0;
      return this.sortAsc ? valA - valB : valB - valA;
    });

    this.filteredLineups = result;
    this.cdr.markForCheck();
  }

  setSort(col: keyof LineupSummaryRecord): void {
    if (this.sortColumn === col) {
      this.sortAsc = !this.sortAsc;
    } else {
      this.sortColumn = col;
      this.sortAsc = false;
    }
    this.applyFiltersAndSort();
  }

  get totalPages(): number {
    const size = Number(this.pageSize) || 10;
    return Math.max(1, Math.ceil(this.filteredLineups.length / size));
  }

  get paginatedLineups(): LineupSummaryRecord[] {
    const size = Number(this.pageSize) || 10;
    const startIndex = (this.currentPage - 1) * size;
    return this.filteredLineups.slice(startIndex, startIndex + size);
  }

  get visiblePageNumbers(): number[] {
    const total = this.totalPages;
    const current = this.currentPage;
    const pages: number[] = [];
    const maxVisible = 5;

    let start = Math.max(1, current - Math.floor(maxVisible / 2));
    let end = Math.min(total, start + maxVisible - 1);

    if (end - start + 1 < maxVisible) {
      start = Math.max(1, end - maxVisible + 1);
    }

    for (let i = start; i <= end; i++) {
      pages.push(i);
    }
    return pages;
  }

  setPage(page: number): void {
    if (page >= 1 && page <= this.totalPages) {
      this.currentPage = page;
      this.cdr.markForCheck();
    }
  }

  onPageSizeChange(newSize?: number | Event): void {
    if (newSize instanceof Event) {
      const target = newSize.target as HTMLSelectElement;
      this.pageSize = Number(target.value);
    } else if (newSize !== undefined) {
      this.pageSize = Number(newSize);
    } else {
      this.pageSize = Number(this.pageSize);
    }
    this.currentPage = 1;
    this.cdr.markForCheck();
  }

  get startIndex(): number {
    if (this.filteredLineups.length === 0) return 0;
    const size = Number(this.pageSize) || 10;
    return (this.currentPage - 1) * size + 1;
  }

  get endIndex(): number {
    const size = Number(this.pageSize) || 10;
    return Math.min(this.currentPage * size, this.filteredLineups.length);
  }

  exportToCSV(): void {
    // Export the currently visible scouting slice so staff can share the filtered
    // lineup view outside the app without losing the active context.
    if (!this.filteredLineups.length) return;

    const headers = ['Team', 'Personnel', 'Possessions', 'ORtg', 'DRtg', 'NetRtg', 'eFG%', 'DREB%', 'TS%'];
    const rows = this.filteredLineups.map((r) => [
      `"${r.team_name || ''}"`,
      `"${r.players.map((p) => p.name).join(', ')}"`,
      r.total_possessions,
      Number(r.offensive_rating ?? 0).toFixed(1),
      Number(r.defensive_rating ?? 0).toFixed(1),
      Number(r.net_rating ?? 0).toFixed(1),
      (Number(r.offensive_efg_pct ?? 0) * 100).toFixed(1) + '%',
      Number(r.defensive_dreb_pct ?? 0).toFixed(1) + '%',
      (Number(r.offensive_ts_pct ?? 0) * 100).toFixed(1) + '%'
    ]);

    // Keep the credit with exported NBA data, or if the source is unknown.
    if (this.dataset?.source !== 'sample') {
      const source = this.dataset ? 'Statistics from' : 'Statistics may be from';
      rows.push([
        `"${source} NBA.com (https://www.nba.com/), retrieved with nba_api (https://github.com/swar/nba_api). ` +
          'Lineup metrics are calculated by this project and are not official NBA statistics."',
      ]);
    }

    const csvContent = 'data:text/csv;charset=utf-8,' + [headers.join(','), ...rows.map(e => e.join(','))].join('\n');
    const encodedUri = encodeURI(csvContent);
    const link = document.createElement('a');
    link.setAttribute('href', encodedUri);
    link.setAttribute('download', `nba_lineup_scout_${this.lineupSize}man.csv`);
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
  }

  openGlossary(): void {
    this.showGlossary = true;
    this.cdr.markForCheck();
  }

  closeGlossary(): void {
    this.showGlossary = false;
    this.cdr.markForCheck();
  }

  get displayedGlossaryMetrics(): MetricDefinition[] {
    if (this.glossaryActiveCategory === 'All') {
      return this.metricsGlossary;
    }
    return this.metricsGlossary.filter(m => m.category === this.glossaryActiveCategory);
  }

  // Follows the table's filter when that is stricter than the highlight cutoff.
  get highlightCutoff(): number {
    return Math.max(this.highlightMinPossessions, Number(this.minPossessions) || 0);
  }

  get topNetRatingLineup(): LineupSummaryRecord | null {
    return this.topHighlightLineup('net_rating');
  }

  get topOffensiveLineup(): LineupSummaryRecord | null {
    return this.topHighlightLineup('offensive_rating');
  }

  get topReboundLineup(): LineupSummaryRecord | null {
    return this.topHighlightLineup('defensive_dreb_pct');
  }

  private topHighlightLineup(
    metric: 'net_rating' | 'offensive_rating' | 'defensive_dreb_pct',
  ): LineupSummaryRecord | null {
    const eligible = this.lineups.filter(
      (lineup) => lineup.total_possessions >= this.highlightCutoff,
    );
    return eligible.sort((a, b) => b[metric] - a[metric])[0] ?? null;
  }
}