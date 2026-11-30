import { HttpClient } from '@angular/common/http';
import { Injectable } from '@angular/core';
import { Observable } from 'rxjs';
import { map, shareReplay } from 'rxjs/operators';

import { BaseService } from './base.service';

export interface DatasetSummary {
  source: 'nba' | 'sample' | 'unknown';
  // Oldest first. Empty for the sample data, which has no season.
  seasons: string[];
  season_details: { season: string; games: number }[];
  games: number;
  first_date: string | null;
  last_date: string | null;
  teams: { id: string; name: string }[];
}

@Injectable({ providedIn: 'root' })
export class DatasetService extends BaseService {
  // Shared so the page header and dashboard make one request. A failed request
  // is not kept, so the next subscriber tries again.
  readonly summary$: Observable<DatasetSummary>;

  constructor(protected override http: HttpClient) {
    super(http);
    this.summary$ = this.get(`${this.baseUrl}/dataset`).pipe(
      map((data) => data as DatasetSummary),
      shareReplay(1),
    );
  }
}
