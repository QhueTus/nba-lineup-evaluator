import { DatePipe } from '@angular/common';
import { ChangeDetectorRef, Component, OnInit, inject } from '@angular/core';
import { NavigationEnd, Router, RouterLink, RouterOutlet } from '@angular/router';
import { MatTabsModule } from '@angular/material/tabs';
import { filter } from 'rxjs/operators';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';

import { DatasetService, DatasetSummary } from './_services/dataset.service';

enum Tab {
  FRONTEND,
  BACKEND,
}

@Component({
  selector: 'app-root',
  imports: [DatePipe, RouterOutlet, RouterLink, MatTabsModule],
  templateUrl: './app.html',
  styleUrl: './app.scss',
})
export class App implements OnInit {
  private readonly router = inject(Router);
  private readonly datasetService = inject(DatasetService);
  private readonly cdr = inject(ChangeDetectorRef);

  dataset: DatasetSummary | null = null;
  datasetFailed = false;

  readonly tab = Tab;
  currentTab: Tab = Tab.FRONTEND;

  constructor() {
    this.router.events
      .pipe(
        filter((event): event is NavigationEnd => event instanceof NavigationEnd),
        takeUntilDestroyed(),
      )
      .subscribe(() => this.setActiveTab());
  }

  ngOnInit(): void {
    this.setActiveTab();
    this.datasetService.summary$.subscribe({
      next: (dataset) => {
        this.dataset = dataset;
        this.cdr.markForCheck();
      },
      // Still show the credit, because NBA data may be on the page.
      error: () => {
        this.datasetFailed = true;
        this.cdr.markForCheck();
      },
    });
  }

  setActiveTab(): void {
    if (this.router.url.includes('lineups-summary-api')) {
      this.currentTab = Tab.BACKEND;
      return;
    }
    this.currentTab = Tab.FRONTEND;
  }
}
