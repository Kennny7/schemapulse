import { CommonModule } from '@angular/common';
import { Component, OnInit, inject } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ApiService, UserProfile } from './api.service';

type NavSection =
  | 'overview'
  | 'catalog'
  | 'context'
  | 'sandbox'
  | 'tenants'
  | 'health'
  | 'migrations'
  | 'llm'
  | 'logs'
  | 'auth';

type SandboxTab = 'rows' | 'rewritten' | 'explain';

@Component({
  selector: 'app-root',
  standalone: true,
  imports: [CommonModule, FormsModule],
  templateUrl: './app.component.html',
  styleUrl: './app.component.css',
})
export class AppComponent implements OnInit {
  private readonly api = inject(ApiService);

  section: NavSection = 'overview';
  sandboxTab: SandboxTab = 'rows';
  statusBanner = '';
  errorBanner = '';
  loading = false;

  // Auth state
  user: UserProfile | null = null;
  loginEmail = 'admin@schemapulse.local';
  loginPassword = '';
  showPassword = false;
  loginError = '';

  // Telemetry & data
  ready: any = null;
  presets: any = null;
  catalogEntries: any[] = [];
  crypticOnly = false;
  discoveryResult: any = null;

  contextQuestion = 'How many pending coastal clearance requests are bound for ports in high income countries?';
  contextTenant = 'acme_maritime';
  schemaContext: any = null;

  sandboxSql =
    "SELECT p.req_id, p.vessel_nm, m.prt_nm, c.ctry_nm, p.req_status_cd FROM portal_coastal_request p JOIN lrit_ddp_regular_mst m ON p.dest_mst_cd = m.mst_cd LEFT JOIN ref_ctry_iso_lkup c ON m.iso_ctry_id = c.iso2_cd WHERE p.req_status_cd = 'PENDING'";
  sandboxTenant = 'acme_maritime';
  sandboxLimit = 100;
  sandboxResult: any = null;
  sandboxAuditLogs: any[] = [];

  tenants: any[] = [];
  newTenantId = 'pacific_shipping';
  newTenantName = 'Pacific Shipping Group';
  newTenantMode = 'rls';
  verifyTenantA = 'acme_maritime';
  verifyTenantB = 'globex_logistics';
  isolationResult: any = null;

  indexHealth: any = null;
  tuneEfSearch = 80;
  tuneProbes = 12;

  migTitle = 'Add reviewer note to AI traces';
  migTable = 'ai_chat_traces';
  migDdl = 'ALTER TABLE ai_chat_traces ADD COLUMN reviewer_note TEXT';
  migAssessment: any = null;
  migResult: any = null;
  migHistory: any[] = [];

  llmStatus: any = null;
  llmTokenMode = 'unlimited';
  llmBaseUrl = '';
  llmModel = '';

  logs: any[] = [];
  logPrefix = '';

  // Accessible screen-reader live announcement for form validation
  validationAnnouncement = '';

  ngOnInit(): void {
    this.loadOverview();
    if (this.api.getToken()) {
      this.api.me().subscribe({
        next: (res) => (this.user = res.user),
        error: () => this.api.setToken(''),
      });
    }
  }

  navigate(target: NavSection): void {
    this.section = target;
    this.clearBanners();
    if (target === 'catalog') this.loadCatalog();
    if (target === 'tenants') this.loadTenants();
    if (target === 'health') this.loadHealth();
    if (target === 'migrations') this.loadMigrations();
    if (target === 'llm') this.loadLlm();
    if (target === 'logs') this.loadLogs();
    if (target === 'sandbox') this.loadSandboxLogs();
  }

  selectSandboxTab(tab: SandboxTab): void {
    this.sandboxTab = tab;
  }

  clearBanners(): void {
    this.statusBanner = '';
    this.errorBanner = '';
  }

  loadOverview(): void {
    this.api.getReady().subscribe({
      next: (res) => (this.ready = res),
      error: (err) => (this.errorBanner = `API unreachable: ${err.message}`),
    });
    this.api.getPresets().subscribe({
      next: (res) => (this.presets = res),
    });
  }

  // Auth handlers
  onFieldBlur(event: Event): void {
    const input = event.target as HTMLInputElement;
    if (!input) return;
    const isInvalid = !input.validity.valid;
    input.setAttribute('aria-invalid', isInvalid ? 'true' : 'false');
    input.classList.toggle('user-invalid-fallback', isInvalid);
    const errId = input.dataset['error'];
    if (errId) {
      input.setAttribute('aria-describedby', isInvalid ? `${input.dataset['hint'] || ''} ${errId}`.trim() : input.dataset['hint'] || '');
      if (isInvalid) {
        const msg = document.getElementById(errId)?.textContent?.trim() || 'Invalid input.';
        this.validationAnnouncement = msg;
      } else {
        this.validationAnnouncement = '';
      }
    }
  }

  onLogin(): void {
    this.loginError = '';
    this.api.login(this.loginEmail, this.loginPassword).subscribe({
      next: (res) => {
        this.api.setToken(res.access_token);
        this.user = res.user;
        this.loginPassword = '';
        this.statusBanner = `Signed in as ${res.user.email} (${res.user.role}).`;
      },
      error: (err) => {
        this.loginError = err.error?.detail || 'Sign in failed. Check email and password.';
      },
    });
  }

  signOut(): void {
    this.api.setToken('');
    this.user = null;
    this.statusBanner = 'Signed out.';
  }

  // Catalog & /schema/context
  loadCatalog(): void {
    this.api.getCatalog(this.crypticOnly).subscribe({
      next: (res) => (this.catalogEntries = res.entries || []),
      error: (err) => (this.errorBanner = err.error?.detail || err.message),
    });
  }

  runDiscovery(): void {
    this.clearBanners();
    this.loading = true;
    this.api.runDiscovery(true).subscribe({
      next: (res) => {
        this.discoveryResult = res;
        this.loading = false;
        this.statusBanner = `Discovery complete: ${res.tables_cataloged} tables, ${res.cryptic_objects_detected} cryptic objects indexed.`;
        this.loadCatalog();
      },
      error: (err) => {
        this.loading = false;
        this.errorBanner = err.error?.detail || 'Sign in as admin to run discovery.';
      },
    });
  }

  runContextQuery(preset?: string): void {
    if (preset) this.contextQuestion = preset;
    this.clearBanners();
    this.api.getSchemaContext(this.contextQuestion, this.contextTenant, 4).subscribe({
      next: (res) => {
        this.schemaContext = res;
        this.statusBanner = `Exported contract with ${res.tables?.length || 0} verified tables (cache hit: ${res.cache_hit}).`;
      },
      error: (err) => (this.errorBanner = err.error?.detail || err.message),
    });
  }

  // Sandbox
  applySandboxPreset(preset: any): void {
    this.sandboxSql = preset.sql;
    this.sandboxResult = null;
  }

  runSandbox(explainOnly = false): void {
    this.clearBanners();
    this.api.runSandbox(this.sandboxSql, this.sandboxTenant, this.sandboxLimit, explainOnly).subscribe({
      next: (res) => {
        this.sandboxResult = res;
        this.sandboxTab = res.allowed && !explainOnly ? 'rows' : 'rewritten';
        if (res.allowed) {
          this.statusBanner = `Sandbox decision: ${res.decision} (${res.row_count} rows, ${res.latency_ms} ms).`;
        } else {
          this.errorBanner = `Blocked (${res.decision}): ${res.reason}`;
        }
        this.loadSandboxLogs();
      },
      error: (err) => (this.errorBanner = err.error?.detail || err.message),
    });
  }

  loadSandboxLogs(): void {
    this.api.getSandboxAuditLogs().subscribe({
      next: (res) => (this.sandboxAuditLogs = res.audit_logs || []),
    });
  }

  // Tenants
  loadTenants(): void {
    this.api.getTenants().subscribe({
      next: (res) => (this.tenants = res.tenants || []),
    });
  }

  applyTenantPolicy(): void {
    this.clearBanners();
    this.api.applyTenantPolicy(this.newTenantId, this.newTenantName, this.newTenantMode).subscribe({
      next: (res) => {
        this.statusBanner = `Policy applied for ${res.tenant_id}: mode=${res.isolation_mode}.`;
        this.loadTenants();
      },
      error: (err) => (this.errorBanner = err.error?.detail || 'Admin sign-in required.'),
    });
  }

  verifyIsolation(): void {
    this.clearBanners();
    this.api.verifyIsolation(this.verifyTenantA, this.verifyTenantB).subscribe({
      next: (res) => {
        this.isolationResult = res;
        this.statusBanner = `Isolation check ${res.verdict}: ${res.rows_visible_to_tenant_a} cross-tenant rows visible.`;
      },
      error: (err) => (this.errorBanner = err.error?.detail || err.message),
    });
  }

  // Health & Tuning
  loadHealth(): void {
    this.api.getIndexHealth().subscribe({
      next: (res) => {
        this.indexHealth = res;
        this.tuneEfSearch = res.current_tuning?.hnsw_ef_search ?? 64;
        this.tuneProbes = res.current_tuning?.ivfflat_probes ?? 10;
      },
    });
  }

  tuneIndexes(): void {
    this.clearBanners();
    this.api.tuneIndexes(this.tuneEfSearch, this.tuneProbes).subscribe({
      next: () => {
        this.statusBanner = `Updated tuning: hnsw.ef_search=${this.tuneEfSearch}, ivfflat.probes=${this.tuneProbes}.`;
        this.loadHealth();
      },
      error: (err) => (this.errorBanner = err.error?.detail || 'Admin sign-in required.'),
    });
  }

  // Zero-Downtime Migrations
  loadMigrations(): void {
    this.api.getMigrationHistory().subscribe({
      next: (res) => (this.migHistory = res.migrations || []),
    });
  }

  applyMigPreset(preset: any): void {
    this.migTitle = preset.label;
    this.migTable = preset.target_table;
    this.migDdl = preset.ddl_sql;
    this.migAssessment = null;
    this.migResult = null;
  }

  assessMigration(): void {
    this.clearBanners();
    this.api.assessMigration(this.migTitle, this.migTable, this.migDdl).subscribe({
      next: (res) => {
        this.migAssessment = res;
        this.statusBanner = `Lock risk assessment: ${res.risk_level}.`;
      },
      error: (err) => (this.errorBanner = err.error?.detail || err.message),
    });
  }

  executeMigration(dryRun: boolean): void {
    this.clearBanners();
    this.api.executeMigration(this.migTitle, this.migTable, this.migDdl, dryRun).subscribe({
      next: (res) => {
        this.migResult = res;
        this.migAssessment = res.assessment;
        this.statusBanner = `Migration status: ${res.status}.`;
        this.loadMigrations();
      },
      error: (err) => (this.errorBanner = err.error?.detail || 'Admin sign-in required.'),
    });
  }

  // Dynamic LLM Adapter
  loadLlm(): void {
    this.api.getLlmStatus().subscribe({
      next: (res) => {
        this.llmStatus = res;
        this.llmTokenMode = res.token_mode || 'unlimited';
        this.llmBaseUrl = res.active_base_url || '';
        this.llmModel = res.active_model || '';
      },
    });
  }

  reprobeLlm(): void {
    this.clearBanners();
    this.api.probeLlm().subscribe({
      next: (res) => {
        this.llmStatus = res;
        this.statusBanner = `LLM probed: status=${res.status}, model=${res.active_model}.`;
      },
      error: (err) => (this.errorBanner = err.error?.detail || 'Admin sign-in required.'),
    });
  }

  saveLlmMode(): void {
    this.clearBanners();
    this.api.configureLlm({ token_mode: this.llmTokenMode }).subscribe({
      next: (res) => {
        this.llmStatus = res;
        this.statusBanner = `LLM token mode updated to ${res.token_mode} (max_tokens=${res.effective_max_tokens_label}).`;
      },
      error: (err) => (this.errorBanner = err.error?.detail || 'Admin sign-in required.'),
    });
  }

  // Structured Logs
  loadLogs(): void {
    this.api.getLogs(this.logPrefix).subscribe({
      next: (res) => (this.logs = res.logs || []),
    });
  }
}
