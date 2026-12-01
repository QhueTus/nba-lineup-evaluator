import { ChangeDetectionStrategy, ChangeDetectorRef, Component, OnDestroy, OnInit, inject } from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { Subscription } from 'rxjs';
import { DatasetService, DatasetSummary } from '../_services/dataset.service';
import {
  CounterStat,
  CounterType,
  LineupFilterParams,
  LineupHighlights,
  LineupsService,
  LineupSummaryRecord,
  LineupTableParams,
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
  // The small-screen styles must come second to override the desktop ones.
  styleUrls: [
    './lineups-summary.component.scss',
    './lineups-summary.component.small-screens.scss',
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class LineupsSummaryComponent implements OnInit, OnDestroy {
  private readonly lineupsService = inject(LineupsService);
  private readonly datasetService = inject(DatasetService);
  private readonly cdr = inject(ChangeDetectorRef);

  // Only the current page. The API filters, searches, sorts and pages the lineups.
  lineups: LineupSummaryRecord[] = [];
  totalLineups = 0;
  totalPages = 1;
  isLoading = false;
  private lineupsRequest?: Subscription;

  // The API chooses these from every matching lineup, not just this page.
  highlights: LineupHighlights | null = null;
  highlightsError = '';
  private highlightsRequest?: Subscription;

  isExporting = false;
  exportError = '';
  private exportRequest?: Subscription;

  errorMessage = '';
  suggestedCounterError = '';

  // Used for the suggested counter. The API uses the same minimum for highlights.
  readonly counterMinPossessions = 30;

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
  // Blank until the API reports its newest season. It stays blank for sample data.
  selectedSeason = '';
  searchQuery = '';
  private searchTimer?: ReturnType<typeof setTimeout>;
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
    clearTimeout(this.searchTimer);
    this.lineupsRequest?.unsubscribe();
    this.highlightsRequest?.unsubscribe();
    this.exportRequest?.unsubscribe();
    this.counterRequest?.unsubscribe();
  }

  refreshData(): void {
    this.fetchDataset();
    this.fetchLineups();
    this.fetchHighlights();
    this.fetchCounterTypes();
    this.fetchSuggestedCounter();
  }

  fetchDataset(): void {
    this.datasetService.summary$.subscribe({
      next: (dataset) => {
        this.dataset = dataset;
        this.teams = [{ id: '', name: 'All Teams' }, ...dataset.teams];
        // The API also uses the newest season when none is selected.
        this.selectedSeason ||= dataset.seasons.at(-1) ?? '';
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
    // Cancel any earlier request so a slow response cannot replace a newer one.
    // This request includes the current search, so a waiting one is not needed.
    clearTimeout(this.searchTimer);
    this.lineupsRequest?.unsubscribe();
    this.isLoading = true;
    this.errorMessage = '';

    this.lineupsRequest = this.lineupsService
      .getLineupsLeagueSummary({
        ...this.tableParams,
        page: this.currentPage,
        page_size: Number(this.pageSize),
      })
      .subscribe({
        next: ({ apiResponse }) => {
          this.lineups = apiResponse.results;
          this.totalLineups = apiResponse.count;
          this.totalPages = apiResponse.total_pages;
          // The API returns the last page if this one no longer exists.
          this.currentPage = apiResponse.page;
          this.selectedSeason ||= apiResponse.season;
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

  // The table, highlights and CSV export all use these filters.
  private get filterParams(): LineupFilterParams {
    return {
      season: this.selectedSeason,
      lineup_size: this.lineupSize,
      min_possessions: this.minPossessions,
      team_id: this.selectedTeam,
    };
  }

  private get tableParams(): LineupTableParams {
    return {
      ...this.filterParams,
      search: this.searchQuery.trim(),
      sort_by: this.sortColumn,
      sort_dir: this.sortAsc ? 'asc' : 'desc',
    };
  }

  // Search, sorting and paging do not change the highlights.
  fetchHighlights(): void {
    this.highlightsRequest?.unsubscribe();
    this.highlightsError = '';
    this.highlightsRequest = this.lineupsService.getHighlights(this.filterParams).subscribe({
      next: (highlights) => {
        this.highlights = highlights;
        this.cdr.markForCheck();
      },
      error: (err) => {
        // Do not leave up highlights from different filters.
        this.highlights = null;
        this.highlightsError = err?.errorMessages?.[0] || 'Failed to retrieve highlights.';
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
        minPossessions: this.counterMinPossessions,
        teamId,
        season: this.selectedSeason,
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

  // Team and season also change the suggested counter.
  onTeamOrSeasonChange(): void {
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
    this.fetchHighlights();
  }

  onSearchChange(): void {
    // Wait for a pause in typing instead of sending a request for every letter.
    clearTimeout(this.searchTimer);
    this.searchTimer = setTimeout(() => {
      this.currentPage = 1;
      this.fetchLineups();
    }, 300);
  }

  setSort(col: keyof LineupSummaryRecord): void {
    if (this.sortColumn === col) {
      this.sortAsc = !this.sortAsc;
    } else {
      this.sortColumn = col;
      this.sortAsc = false;
    }
    this.currentPage = 1;
    this.fetchLineups();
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
      this.fetchLineups();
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
    this.fetchLineups();
  }

  get startIndex(): number {
    if (this.totalLineups === 0) return 0;
    const size = Number(this.pageSize) || 10;
    return (this.currentPage - 1) * size + 1;
  }

  get endIndex(): number {
    const size = Number(this.pageSize) || 10;
    return Math.min(this.currentPage * size, this.totalLineups);
  }

  exportToCSV(): void {
    // The API builds the file so it has every matching lineup, not just this page.
    // It also adds the data credit, so keep the file as it is.
    if (!this.totalLineups || this.isExporting) return;

    this.isExporting = true;
    this.exportError = '';
    const params = this.tableParams;
    const season = params.season ? `${params.season}_` : '';

    this.exportRequest = this.lineupsService.exportLineups(params).subscribe({
      next: (file) => {
        const url = URL.createObjectURL(file);
        const link = document.createElement('a');
        link.href = url;
        link.download = `nba_lineup_scout_${season}${params.lineup_size}man.csv`;
        document.body.appendChild(link);
        link.click();
        document.body.removeChild(link);
        // Give the browser time to start the download.
        setTimeout(() => URL.revokeObjectURL(url), 10_000);
        this.isExporting = false;
        this.cdr.markForCheck();
      },
      error: (err) => {
        this.exportError = err?.errorMessages?.[0] || 'Failed to export the lineups.';
        this.isExporting = false;
        this.cdr.markForCheck();
      },
    });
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

  get topNetRatingLineup(): LineupSummaryRecord | null {
    return this.highlights?.net_rating ?? null;
  }

  get topOffensiveLineup(): LineupSummaryRecord | null {
    return this.highlights?.offensive_rating ?? null;
  }

  get topReboundLineup(): LineupSummaryRecord | null {
    return this.highlights?.defensive_dreb_pct ?? null;
  }
}
