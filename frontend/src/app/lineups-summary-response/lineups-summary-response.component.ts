import { ChangeDetectorRef, Component, OnDestroy, OnInit, inject } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatSelectModule } from '@angular/material/select';
import { Subscription } from 'rxjs';

import { DatasetService } from '../_services/dataset.service';
import { LineupsService } from '../_services/lineups.service';

interface LineupSizeOption {
  value: number;
  label: string;
}

@Component({
  selector: 'lineups-summary-response-component',
  imports: [FormsModule, MatButtonModule, MatFormFieldModule, MatSelectModule],
  templateUrl: './lineups-summary-response.component.html',
  styleUrl: './lineups-summary-response.component.scss',
})
export class LineupsSummaryResponseComponent implements OnInit, OnDestroy {
  private readonly lineupsService = inject(LineupsService);
  private readonly datasetService = inject(DatasetService);
  private readonly cdr = inject(ChangeDetectorRef);

  readonly lineupSizes: LineupSizeOption[] = [
    { value: 5, label: '5 players' },
    { value: 4, label: '4 players' },
    { value: 3, label: '3 players' },
    { value: 2, label: '2 players' },
    { value: 1, label: '1 player' },
  ];

  leagueLineupSize = 5;
  leagueEndpoint = '';
  leagueApiResponse = '';

  seasons: string[] = [];
  // Blank uses the newest season.
  selectedSeason = '';
  page = 1;
  totalPages = 1;
  private request?: Subscription;

  ngOnInit(): void {
    this.datasetService.summary$.subscribe({
      next: (dataset) => {
        this.seasons = dataset.seasons;
        this.selectedSeason ||= dataset.seasons.at(-1) ?? '';
        this.cdr.markForCheck();
      },
      // The response still loads, using the newest season.
      error: () => {},
    });
    this.fetchLeagueApiResponse();
  }

  ngOnDestroy(): void {
    this.request?.unsubscribe();
  }

  changeFilters(): void {
    this.setPage(1);
  }

  setPage(page: number): void {
    this.page = page;
    this.fetchLeagueApiResponse();
  }

  private fetchLeagueApiResponse(): void {
    // Cancel any earlier request so a slow response cannot replace a newer one.
    this.request?.unsubscribe();
    const options = {
      lineup_size: this.leagueLineupSize,
      season: this.selectedSeason,
      page: this.page,
    };
    this.request = this.lineupsService.getLineupsLeagueSummary(options).subscribe({
      next: (data) => {
        this.page = data.apiResponse.page;
        this.totalPages = data.apiResponse.total_pages;
        this.leagueEndpoint = data.endpoint;
        this.leagueApiResponse = JSON.stringify(data.apiResponse, null, 2);
        this.cdr.detectChanges();
      },
      error: (err) => {
        this.leagueEndpoint = 'error';
        this.leagueApiResponse = JSON.stringify(err, null, 2);
        this.cdr.detectChanges();
      },
    });
  }
}
